"""Pure logic of the speed scorer (#1109): verdict keys, reference building and verdict parity.

Nothing here reads a data file, the network or a subprocess, so every rule is unit-tested on inline data. The one
import from outside the package is ``scripts/check_verdict_change.py``, loaded by path on first use.
``benchmarks/score.py`` is the command-line shell around it.

Gremlins are keyed by (path relative to the project, line, operator, description), plus an occurrence number when
several share all four. The pytest-gremlins report carries no column, so two gremlins that differ only in column
cannot be told apart by anything but report order. A follow-up issue should add the column to the report.
"""

from __future__ import annotations

from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
import importlib.util
from pathlib import Path
import re
import statistics
import sys
from types import ModuleType

from benchmarks.score_files import (
    SCENARIOS,
    ReferenceEnvironment,
    ReferenceVerdicts,
    RunRecord,
    ScoreFile,
)

MAX_UNSTABLE_FRACTION = 0.02
_VERDICT_CHANGE_SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'check_verdict_change.py'


def _load_verdict_change() -> ModuleType:
    name = 'check_verdict_change'
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, _VERDICT_CHANGE_SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f'cannot load {_VERDICT_CHANGE_SCRIPT}')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


def verdicts_from_report(
    report: Mapping[str, object],
    project_root: Path,
) -> dict[str, str]:
    """Map each gremlin in a pytest-gremlins JSON report to its verdict, keyed by location rather than raw id.

    Reuses ``scripts/check_verdict_change.py`` so the scorer and the verdict-change gate name gremlins alike.
    """
    return dict(_load_verdict_change().verdicts_from_report(report, project_root))


class ReferenceRejectedError(Exception):
    """A project has too many unstable gremlins to serve as a corpus project."""


def build_reference(
    runs: Sequence[Mapping[str, str]], max_unstable_fraction: float = MAX_UNSTABLE_FRACTION
) -> ReferenceVerdicts:
    """Reduce repeated conservative runs to one reference, marking gremlins that do not agree as unstable.

    A gremlin is unstable when its verdict differs between runs or when some runs lack it.

    Raises:
        ValueError: When no run is given.
        ReferenceRejectedError: When the runs found no gremlins, or more than ``max_unstable_fraction`` of the
            gremlins are unstable.
    """
    if not runs:
        raise ValueError('a reference needs at least one run')
    every_gremlin = sorted(set().union(*(run.keys() for run in runs)))
    if not every_gremlin:
        raise ReferenceRejectedError(f'the {len(runs)} runs found no gremlins, so there is nothing to compare against')
    stable: dict[str, str] = {}
    unstable: list[str] = []
    for gremlin in every_gremlin:
        verdicts = {run.get(gremlin, '') for run in runs}
        if len(verdicts) == 1 and '' not in verdicts:
            stable[gremlin] = verdicts.pop()
        else:
            unstable.append(gremlin)
    if len(unstable) > max_unstable_fraction * len(every_gremlin):
        raise ReferenceRejectedError(
            f'{len(unstable)} of {len(every_gremlin)} gremlins are unstable across {len(runs)} runs '
            f'(limit {max_unstable_fraction:.0%}): {", ".join(unstable[:10])}'
        )
    return ReferenceVerdicts(verdicts=stable, unstable=tuple(unstable))


@dataclass(frozen=True)
class ParityResult:
    """How a run's verdicts differ from the reference; unstable gremlins are excluded and listed."""

    changed: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()
    unstable_excluded: tuple[str, ...] = ()
    empty: bool = False

    @property
    def passed(self) -> bool:
        """Whether the run found gremlins, every reference gremlin is present with its verdict and none is extra."""
        return not (self.empty or self.changed or self.missing or self.extra)

    def problems(self) -> list[str]:
        """One line per mismatch, prefixed with its kind."""
        return [
            *(['empty: the run found no gremlins'] if self.empty else []),
            *(f'changed: {change}' for change in self.changed),
            *(f'missing: {gremlin}' for gremlin in self.missing),
            *(f'extra: {gremlin}' for gremlin in self.extra),
        ]


def check_parity(reference: ReferenceVerdicts, run: Mapping[str, str]) -> ParityResult:
    """Compare a run with the reference; any changed, missing or extra gremlin fails parity."""
    unstable = set(reference.unstable)
    expected = reference.verdicts
    seen = {gremlin: verdict for gremlin, verdict in run.items() if gremlin not in unstable}
    return ParityResult(
        changed=tuple(
            f'{gremlin}: {expected[gremlin]} -> {seen[gremlin]}'
            for gremlin in sorted(expected.keys() & seen.keys())
            if expected[gremlin] != seen[gremlin]
        ),
        missing=tuple(sorted(expected.keys() - seen.keys())),
        extra=tuple(sorted(seen.keys() - expected.keys())),
        unstable_excluded=tuple(sorted(unstable)),
        empty=not run,
    )


FASTER = 'significantly faster'
SLOWER = 'significantly slower'
UNCHANGED = 'no significant change'
PARITY_FAILED = 'parity failed'
NO_VERDICT = 'no significance verdict'
MIN_REPEATS_FOR_VERDICT = 3


@dataclass(frozen=True)
class Timing:
    """Median and spread of repeated wall times; spread is the range, which is what the noise margin uses."""

    median: float
    low: float
    high: float
    count: int

    @property
    def spread(self) -> float:
        """Highest minus lowest wall time."""
        return self.high - self.low


def summarize(seconds: Sequence[float]) -> Timing:
    """Reduce repeated wall times to a median and a range."""
    if not seconds:
        raise ValueError('a timing needs at least one measurement')
    return Timing(median=statistics.median(seconds), low=min(seconds), high=max(seconds), count=len(seconds))


def classify(baseline: Timing, candidate: Timing) -> str:
    """Call the candidate faster or slower only when the medians differ by more than the noisier run's spread.

    Fewer than ``MIN_REPEATS_FOR_VERDICT`` repeats on either side give no verdict: a spread of one or two samples
    says nothing about the noise.
    """
    if min(baseline.count, candidate.count) < MIN_REPEATS_FOR_VERDICT:
        return NO_VERDICT
    noise = max(baseline.spread, candidate.spread)
    difference = candidate.median - baseline.median
    if difference < -noise:
        return FASTER
    if difference > noise:
        return SLOWER
    return UNCHANGED


@dataclass(frozen=True)
class ComparisonRow:
    """One project and scenario of a comparison."""

    project: str
    scenario: str
    baseline: Timing
    candidate: Timing
    change: str
    speedup: float | None
    parity_problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class Comparison:
    """The outcome of comparing two score files."""

    rows: tuple[ComparisonRow, ...] = ()
    problems: tuple[str, ...] = ()
    non_parity_problems: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    refusal: str | None = None

    @property
    def ok(self) -> bool:
        """Whether the comparison ran, parity held everywhere and every edit loop did real work."""
        return self.refusal is None and not self.problems


_PACKAGE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*')


def _package_versions(packages: Sequence[str]) -> dict[str, str]:
    """Map each ``uv pip freeze`` entry to its name and the rest of the entry (``==8.4.0``).

    An entry that does not start with a package name (``-e /path``) is its own key, so two never overwrite each other.
    """
    versions: dict[str, str] = {}
    for entry in packages:
        named = _PACKAGE_NAME.match(entry)
        name = named.group() if named else entry
        versions[name] = entry[len(name) :] or 'present'
    return versions


def environment_drift(reference: ReferenceEnvironment | None, python: str, packages: Sequence[str]) -> list[str]:
    """How the current environment differs from the one the reference was made in, one line per difference.

    A verdict that changed because pytest or coverage released a new version looks like a pytest-gremlins regression
    until this is printed beside it.
    """
    if reference is None:
        return ['the reference records no environment, so none can be compared']
    drift = [] if reference.python == python else [f'python: {reference.python} in the reference, {python} now']
    before, now = _package_versions(reference.packages), _package_versions(packages)
    changed = [name for name in sorted(before.keys() | now.keys()) if before.get(name) != now.get(name)]
    drift.extend(
        f'{name}: {before.get(name, "absent")} in the reference, {now.get(name, "absent")} now' for name in changed
    )
    return drift


def _environment_differences(baseline: ScoreFile, candidate: ScoreFile) -> list[tuple[str, str, str]]:
    """The ways the two files' environments differ, as (what, baseline value, candidate value)."""
    return [
        (label, base, cand)
        for label, base, cand in (
            ('machine', baseline.node, candidate.node),
            ('Python version', baseline.python, candidate.python),
        )
        if base != cand
    ]


def _environment_refusal(baseline: ScoreFile, candidate: ScoreFile) -> str | None:
    for label, base, cand in _environment_differences(baseline, candidate)[:1]:
        return (
            f'refusing to compare: the baseline ran on {label} {base!r} and the candidate on '
            f'{cand!r}; pass --allow-different-environment to override'
        )
    return None


def _arguments_refusal(baseline: ScoreFile, candidate: ScoreFile) -> str | None:
    if baseline.gremlins_args == candidate.gremlins_args:
        return None
    return (
        f'refusing to compare: gremlins arguments differ ({" ".join(baseline.gremlins_args)!r} in the baseline, '
        f'{" ".join(candidate.gremlins_args)!r} in the candidate), so the speedup may come from the arguments; '
        f'pass --allow-different-args to compare anyway'
    )


def _unpinned_refusal(baseline: ScoreFile, candidate: ScoreFile) -> str | None:
    for project in sorted(baseline.projects.keys() & candidate.projects.keys()):
        for label, score in (('baseline', baseline), ('candidate', candidate)):
            if project not in score.corpus:
                return (
                    f'refusing to compare: the {label} has no pin for {project}, so its commit, edit and packages '
                    f'cannot be checked'
                )
    return None


def _pin_refusal(baseline: ScoreFile, candidate: ScoreFile) -> str | None:
    unpinned = _unpinned_refusal(baseline, candidate)
    if unpinned is not None:
        return unpinned
    for project in sorted(baseline.corpus.keys() & candidate.corpus.keys()):
        base, cand = baseline.corpus[project], candidate.corpus[project]
        if base.commit != cand.commit:
            return (
                f'refusing to compare: {project} was scored from commit {base.commit} in the baseline '
                f'and {cand.commit} in the candidate'
            )
        if base.edit != cand.edit:
            return f'refusing to compare: {project} was scored with a different edit in each file'
        if base.packages != cand.packages:
            return (
                f'refusing to compare: {project} ran on different installed packages; '
                f'only in the baseline: {", ".join(sorted(set(base.packages) - set(cand.packages)))}; '
                f'only in the candidate: {", ".join(sorted(set(cand.packages) - set(base.packages)))}'
            )
    return None


def _parity_problems(reference: ReferenceVerdicts, runs: Sequence[RunRecord]) -> list[str]:
    problems: list[str] = []
    for run in runs:
        for problem in check_parity(reference, run.verdicts).problems():
            if problem not in problems:
                problems.append(problem)
    return problems


def _coverage_findings(baseline: ScoreFile, candidate: ScoreFile) -> tuple[list[str], list[str]]:
    findings = [
        f'{project} is in the baseline but the candidate has no results for it'
        for project in sorted(baseline.projects.keys() - candidate.projects.keys())
    ]
    if not baseline.projects.keys() & candidate.projects.keys():
        findings.append('no project is in both files, so nothing was compared')
    notes = [
        f'{project} is only in the candidate: not compared'
        for project in sorted(candidate.projects.keys() - baseline.projects.keys())
    ]
    return findings, notes


def _work_findings(score: ScoreFile, project: str, label: str) -> list[str]:
    not_cold = [
        f'{label}: {project} cold run read {run.cache_hits} results from a cache, so it was not cold'
        for run in score.projects[project]['cold']
        if run.cache_hits > 0
    ]
    return not_cold + [
        f'{label}: {project} edit_loop did no work: it re-tested 0 gremlins, so its timing measured nothing'
        for run in score.projects[project]['edit_loop']
        if run.gremlins_tested == 0
    ]


def _reuse_notes(candidate: ScoreFile, project: str) -> list[str]:
    cold_tested = max(run.gremlins_tested for run in candidate.projects[project]['cold'])
    full = sorted(
        {run.gremlins_tested for run in candidate.projects[project]['edit_loop'] if run.gremlins_tested >= cold_tested}
    )
    return [f'{project} edit_loop: re-tested {tested} of {cold_tested} (nothing reused)' for tested in full]


def compare_results(
    baseline: ScoreFile,
    candidate: ScoreFile,
    references: Mapping[str, Mapping[str, ReferenceVerdicts]],
    *,
    allow_different_environment: bool = False,
    allow_different_args: bool = False,
    check_baseline_work: bool = True,
) -> Comparison:
    """Compare two score files per project and scenario.

    Parity is recomputed from the verdicts stored in each file, never read from a stored flag. A row whose
    candidate or baseline fails parity reports no speedup. Files from different machines or Pythons are refused
    unless ``allow_different_environment``, and files run with different gremlins arguments unless
    ``allow_different_args``. Each file's own work is checked (a cold run that read a cache, an edit loop that
    re-tested nothing) and a finding names its file; ``check_baseline_work=False`` skips the baseline, for scoring
    one file against itself.
    """
    refusal = _pin_refusal(baseline, candidate)
    if refusal is None and not allow_different_environment:
        refusal = _environment_refusal(baseline, candidate)
    if refusal is None and not allow_different_args:
        refusal = _arguments_refusal(baseline, candidate)
    if refusal is not None:
        return Comparison(refusal=refusal)
    rows: list[ComparisonRow] = []
    problems: list[str] = []
    findings, notes = _coverage_findings(baseline, candidate)
    if allow_different_environment:
        notes.extend(
            f'compared across {label}s: the baseline ran on {base!r}, the candidate on {cand!r}'
            for label, base, cand in _environment_differences(baseline, candidate)
        )
    if baseline.gremlins_args != candidate.gremlins_args:
        notes.append(f'gremlins arguments differ: {baseline.gremlins_args} vs {candidate.gremlins_args}')
    for project in sorted(baseline.projects.keys() & candidate.projects.keys()):
        if check_baseline_work:
            findings.extend(_work_findings(baseline, project, 'baseline'))
        findings.extend(_work_findings(candidate, project, 'candidate'))
        notes.extend(_reuse_notes(candidate, project))
        for scenario in SCENARIOS:
            base_runs, cand_runs = baseline.projects[project][scenario], candidate.projects[project][scenario]
            reference = references[project][scenario]
            parity = [
                *(f'baseline {problem}' for problem in _parity_problems(reference, base_runs)),
                *_parity_problems(reference, cand_runs),
            ]
            base_timing = summarize([run.seconds for run in base_runs])
            cand_timing = summarize([run.seconds for run in cand_runs])
            if parity:
                problems.extend(f'{project} {scenario} {problem}' for problem in parity)
                rows.append(
                    ComparisonRow(project, scenario, base_timing, cand_timing, PARITY_FAILED, None, tuple(parity))
                )
                continue
            change = classify(base_timing, cand_timing)
            if change == NO_VERDICT:
                notes.append(
                    f'{project} {scenario}: {NO_VERDICT}, fewer than {MIN_REPEATS_FOR_VERDICT} repeats '
                    f'(baseline {base_timing.count}, candidate {cand_timing.count})'
                )
            speedup = base_timing.median / cand_timing.median
            rows.append(ComparisonRow(project, scenario, base_timing, cand_timing, change, speedup))
    return Comparison(
        rows=tuple(rows), problems=(*findings, *problems), non_parity_problems=tuple(findings), notes=tuple(notes)
    )


class EditError(Exception):
    """A manifest edit does not apply to the pinned source exactly once."""


def apply_edit(source: str, old: str, new: str) -> str:
    """Replace ``old`` with ``new`` in ``source``; ``old`` must occur exactly once and the edit must change it."""
    if old == new:
        raise EditError('the edit is identical before and after')
    occurrences = source.count(old)
    if occurrences != 1:
        raise EditError(
            f'the edit text was not found exactly once: {occurrences} times'
            if occurrences
            else 'the edit text was not found'
        )
    return source.replace(old, new)
