#!/usr/bin/env python3
"""Release verdict-parity gate: refuse a release whose verdicts drift or whose cache reuse is not trustworthy (#1213).

Downstream projects keep ``.gremlins_cache/`` between CI runs and gate merges on the score. This gate runs
pytest-gremlins on the fixed sample project (``tests/fixtures/verdict_sample/``) four ways, always in the same
directory so the cache keys match:

1. the previous release, cold cache (the newest ``v*`` tag reachable from ``HEAD``, not counting the release)
2. the candidate (the installed code), cold cache
3. the candidate, warm cache written by run 2
4. the candidate, with the cache the previous release wrote in run 1 put in place first

It fails when

* runs 2 and 3 differ for any gremlin, or run 3 did not read every gremlin from the cache (a warm run that
  re-executes everything would match trivially);
* run 4 differs from run 2 for any gremlin, or it neither reused nor discarded the old cache as the markers say:
  with ``CACHE_VERSION`` and ``RUNNER_FIDELITY_VERSION`` unchanged since the previous release every gremlin must come
  from the old cache, and with either raised none may (a partial reuse mixes in verdicts of the old release);
* runs 1 and 2 differ for any gremlin, unless the release's ``CHANGELOG.md`` entry has a line
  ``(verdicts changed: <reason>)`` in its prose before the first ``###`` heading, with a non-empty reason. The line
  follows the same placement and parsing rules as ``(cache kept: <reason>)`` (``check_cache_kept.py``).

The cache evidence is the ``Cache: N hits, M misses`` line pytest-gremlins prints when ``--gremlin-cache`` is on.
A run that prints none cannot prove anything, so the gate exits 2. Run 1 must prove it is the previous release (the
interpreter reports the tag's version) and that it started cold (every gremlin a miss) and left a cache behind, or
the gate exits 2 as well.

The cold and warm wall times go to stdout and, when ``GITHUB_STEP_SUMMARY`` names a file, to the job summary. In
GitHub Actions each problem is also an ``::error`` annotation.

The gate needs network access: unless ``--previous-python`` is given it builds the previous release from its tag with
``uv``, which fetches that release's build backend and dependencies from PyPI. Nothing skips this check. The
``--previous-python``, ``--sample`` and ``--workdir`` options exist for tests and local runs, and the workflows pass
none of them.

Usage: ``check_verdict_parity.py VERSION`` or ``check_verdict_parity.py --newest`` (the topmost changelog entry).
``--previous-python`` names an interpreter that already has the previous release installed; without it the gate
builds one with ``uv`` from the previous release's tag, with the candidate's dependencies.

Exit codes: 0 when the release passes, 1 when it fails (each problem is printed on stdout with a ``PROBLEM:`` prefix,
naming the gremlins), 2 when the check could not run (no previous release tag, a run wrote no report or no cache
summary, unreadable markers or entry; the reason is printed on stderr). Exit 2 is never a pass.
"""

from __future__ import annotations

import argparse
from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import traceback

from check_cache_kept import (
    changelog_preamble,
    head_markers,
    is_tagged,
    previous_release_tag,
    prose_only,
    read_changelog,
)
from check_release_docs import (
    DEFAULT_CHANGELOG,
    CannotCheckError,
    newest_version,
)
from check_verdict_change import (
    GIT,
    INCREMENTAL_PATH,
    REPO_ROOT,
    REPORT_PATH,
    SAMPLE_DIR,
    VERSIONS_PATH,
    Markers,
    change_lines,
    compare_verdicts,
    released_markers,
    verdicts_from_report,
)

PROBLEM_PREFIX = 'PROBLEM: '
VERDICTS_CHANGED = re.compile(r'\(verdicts changed:([^)]*)\)')
VERDICTS_CHANGED_ANY_CASE = re.compile(r'\(verdicts changed:', re.IGNORECASE)
VERDICTS_CHANGED_LINE_FORMAT = '(verdicts changed: <reason>)'
CACHE_SUMMARY = re.compile(r'^Cache: (\d+) hits, (\d+) misses \(\d+% hit rate\)$', re.MULTILINE)
UV = shutil.which('uv') or 'uv'
RUN_TIMEOUT_SECONDS = 900
TAIL_LINES = 40
ENVIRONMENT_VARIABLES_THAT_CHANGE_PLUGINS = ('PYTHONPATH', 'PYTEST_ADDOPTS', 'PYTEST_PLUGINS')
OWN_DISTRIBUTION = 'pytest-gremlins'

__all__ = [
    'CacheCounts',
    'Markers',
    'Run',
    'check_parity',
    'main',
    'parse_cache_counts',
    'runs_without_cache_evidence',
    'verdicts_changed_reasons',
]


@dataclass(frozen=True)
class CacheCounts:
    """The cache hits and misses a run reported."""

    hits: int
    misses: int

    @property
    def total(self) -> int:
        """Every gremlin the run looked up."""
        return self.hits + self.misses


@dataclass(frozen=True)
class Run:
    """One run of the sample: its verdicts, its cache evidence (None when it printed none) and its wall time."""

    verdicts: Mapping[str, str]
    cache_counts: CacheCounts | None
    seconds: float


def parse_cache_counts(output: str) -> CacheCounts | None:
    """Read the ``Cache: N hits, M misses (P% hit rate)`` line pytest-gremlins prints, or None when there is none.

    Args:
        output: The stdout of a ``pytest --gremlins --gremlin-cache`` run.

    Returns:
        The counts, or None when no line stands alone at the start of a line.
    """
    match = CACHE_SUMMARY.search(output)
    return CacheCounts(hits=int(match.group(1)), misses=int(match.group(2))) if match else None


def verdicts_changed_reasons(preamble: str) -> list[str]:
    """Return the stripped reason of every ``(verdicts changed: ...)`` line in ``preamble``.

    Code spans and indented code blocks do not count.

    Args:
        preamble: The changelog entry's prose before its first ``###`` heading.

    Returns:
        One reason per line, in order; a line with no reason gives an empty string.
    """
    return [match.group(1).strip() for match in VERDICTS_CHANGED.finditer(prose_only(preamble))]


def runs_without_cache_evidence(*, previous: Run, cold: Run, warm: Run, seeded: Run) -> list[str]:
    """Name each run that printed no cache summary, so it cannot prove what the cache did."""
    named = {
        'the previous release run': previous,
        'the cold run': cold,
        'the warm run': warm,
        'the seeded run': seeded,
    }
    return [name for name, run in named.items() if run.cache_counts is None]


def _drift_problems(label: str, reference: str, expected: Mapping[str, str], actual: Mapping[str, str]) -> list[str]:
    diff = compare_verdicts(expected, actual)
    if diff.is_empty:
        return []
    return [f'{label} differs from {reference}:', *change_lines(diff)]


def _lookups(cold: Run) -> int:
    """The gremlins the cold run looked up in the cache; pardoned or unrunnable ones are never looked up."""
    return len(cold.verdicts) if cold.cache_counts is None else cold.cache_counts.total


def _reused_everything(cache: CacheCounts, lookups: int) -> bool:
    return cache.hits == lookups and cache.misses == 0


def _warm_problems(cold: Run, warm: Run) -> list[str]:
    problems = _drift_problems('the warm run (run 3)', 'the cold run (run 2)', cold.verdicts, warm.verdicts)
    cache = warm.cache_counts
    lookups = _lookups(cold)
    if cache is not None and not _reused_everything(cache, lookups):
        problems.append(
            f'the warm run (run 3) read {cache.hits} of {lookups} gremlins from the cache it just wrote '
            f'({cache.misses} misses), so it did not prove the cache returns the verdicts it stored'
        )
    return problems


def _seeded_problems(cold: Run, seeded: Run, *, are_markers_unchanged: bool) -> list[str]:
    problems = _drift_problems(
        "the run on the previous release's cache (run 4)", 'the cold run (run 2)', cold.verdicts, seeded.verdicts
    )
    cache = seeded.cache_counts
    if cache is None:
        return problems
    gremlin_count = _lookups(cold)
    if are_markers_unchanged and not _reused_everything(cache, gremlin_count):
        problems.append(
            f'the cache markers are equal to the previous release, so the run on its cache (run 4) must have reused '
            f'every cached verdict, but it read {cache.hits} of {gremlin_count} gremlins from it'
        )
    if not are_markers_unchanged and cache.hits != 0:
        problems.append(
            f'a cache marker was raised since the previous release, so the run on its cache (run 4) must discard it, '
            f'but it read {cache.hits} of {gremlin_count} gremlins from it: verdicts of the old release were mixed in'
        )
    return problems


def _cold_problems(cold: Run) -> list[str]:
    cache = cold.cache_counts
    if cache is None or cache.hits == 0:
        return []
    return [
        f'the cold run (run 2) read {cache.hits} gremlins from a cache, so it is not cold and proves nothing; '
        'the working directory was not clean'
    ]


def _release_problems(previous: Run, cold: Run, preamble: str) -> list[str]:
    diff = compare_verdicts(previous.verdicts, cold.verdicts)
    if diff.is_empty:
        return []
    reasons = verdicts_changed_reasons(preamble)
    if any(reasons):
        return []
    drift = [
        'verdicts changed between the previous release (run 1) and the candidate (run 2):',
        *change_lines(diff),
    ]
    if reasons:
        return [
            *drift,
            f'the {VERDICTS_CHANGED_LINE_FORMAT} line has an empty reason; say why these verdicts changed',
        ]
    if VERDICTS_CHANGED_ANY_CASE.search(prose_only(preamble)):
        return [
            *drift,
            f'the {VERDICTS_CHANGED_LINE_FORMAT} line must be spelled in lowercase, exactly as shown, to be recognized',
        ]
    return [
        *drift,
        f'Say why with a line {VERDICTS_CHANGED_LINE_FORMAT} in the changelog entry, before its first "###" heading.',
    ]


def check_parity(
    previous: Run,
    cold: Run,
    warm: Run,
    seeded: Run,
    *,
    are_markers_unchanged: bool,
    preamble: str,
) -> list[str]:
    """Return why the release fails, one entry per problem line; empty when it passes.

    Args:
        previous: Run 1, the previous release with a cold cache.
        cold: Run 2, the candidate with a cold cache.
        warm: Run 3, the candidate on the cache run 2 wrote.
        seeded: Run 4, the candidate on the cache run 1 wrote.
        are_markers_unchanged: Whether both cache markers equal their values at the previous release.
        preamble: The changelog entry's prose before its first ``###`` heading.

    Returns:
        The problems, or an empty list when the release passes.
    """
    return [
        *_cold_problems(cold),
        *_warm_problems(cold, warm),
        *_seeded_problems(cold, seeded, are_markers_unchanged=are_markers_unchanged),
        *_release_problems(previous, cold, preamble),
    ]


def _fresh_workdir(sample: Path, workdir: Path) -> None:
    shutil.rmtree(workdir, ignore_errors=True)
    shutil.copytree(sample, workdir)


def _tail(text: str, lines: int = TAIL_LINES) -> str:
    """Return the last ``lines`` lines of ``text``, where a failing command says why."""
    return '\n'.join(text.splitlines()[-lines:])


def _run_checked(command: Sequence[str], cwd: Path) -> str:
    """Run ``command`` in ``cwd`` and return its stdout; raise ``CannotCheckError`` naming it when it fails."""
    try:
        completed = subprocess.run(
            command, cwd=cwd, capture_output=True, text=True, check=False, timeout=RUN_TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired as error:
        raise CannotCheckError(
            f'`{shlex.join(command)}` in {cwd} timed out after {RUN_TIMEOUT_SECONDS} seconds'
        ) from error
    if completed.returncode != 0:
        raise CannotCheckError(
            f'`{shlex.join(command)}` in {cwd} exited {completed.returncode}:\n'
            f'{_tail(completed.stderr or completed.stdout)}'
        )
    return completed.stdout


def _sample_environment() -> dict[str, str]:
    """Return the environment for a sample run, without the variables that change which plugins and code load."""
    return {name: value for name, value in os.environ.items() if name not in ENVIRONMENT_VARIABLES_THAT_CHANGE_PLUGINS}


def _read_verdicts(report_file: Path, workdir: Path, label: str) -> dict[str, str]:
    try:
        return verdicts_from_report(json.loads(report_file.read_text(encoding='utf-8')), workdir)
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise CannotCheckError(f'{label}: cannot read {report_file}: {type(error).__name__}: {error}') from error


def _run_sample(python: str, workdir: Path, label: str) -> Run:
    """Run pytest-gremlins with the cache on in ``workdir`` using ``python`` and read what it reports.

    The exit code is not checked: the sample has survivors, so pytest exits non-zero on a healthy run. The report is
    the evidence, and a stale one is deleted first so it cannot pass for this run's.
    """
    shutil.rmtree(workdir / REPORT_PATH.parent, ignore_errors=True)
    command = [python, '-m', 'pytest', '--gremlins', '--gremlin-cache']
    started = time.perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=workdir,
            capture_output=True,
            text=True,
            check=False,
            env=_sample_environment(),
            timeout=RUN_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired as error:
        raise CannotCheckError(
            f'{label}: `{shlex.join(command)}` timed out after {RUN_TIMEOUT_SECONDS} seconds'
        ) from error
    seconds = time.perf_counter() - started
    output = f'stdout:\n{_tail(completed.stdout)}\nstderr:\n{_tail(completed.stderr)}'
    report_file = workdir / REPORT_PATH
    if not report_file.is_file():
        raise CannotCheckError(
            f'{label}: `{shlex.join(command)}` exited {completed.returncode} and wrote no report at {report_file}\n'
            f'{output}'
        )
    verdicts = _read_verdicts(report_file, workdir, label)
    if not verdicts:
        raise CannotCheckError(
            f'{label}: `{shlex.join(command)}` exited {completed.returncode} and produced no gremlin on the sample '
            f'at {workdir}\n{output}'
        )
    return Run(verdicts=verdicts, cache_counts=parse_cache_counts(completed.stdout), seconds=seconds)


def _install_previous_release(tag: str, scratch: Path, candidate_python: str) -> str:
    """Build a venv with the candidate's dependencies and the package from ``tag``; return its interpreter."""
    if sys.prefix == sys.base_prefix:
        raise CannotCheckError(
            "the gate must run inside a virtual environment (uv run ...), so that the candidate's dependencies "
            'can be frozen and reused for the previous release'
        )
    source = scratch / 'previous-source'
    venv = scratch / 'previous-venv'
    _run_checked([GIT, 'worktree', 'add', '--detach', str(source), tag], REPO_ROOT)
    _run_checked([UV, 'venv', '--quiet', '--python', candidate_python, str(venv)], scratch)
    frozen = _run_checked(
        [
            UV,
            'pip',
            'freeze',
            '--color',
            'never',
            '--python',
            candidate_python,
            '--exclude-editable',
            '--exclude',
            OWN_DISTRIBUTION,
        ],
        scratch,
    )
    requirements = scratch / 'requirements.txt'
    requirements.write_text(frozen, encoding='utf-8')
    python = str(venv / ('Scripts' if os.name == 'nt' else 'bin') / 'python')
    _run_checked([UV, 'pip', 'install', '--quiet', '--python', python, '-r', str(requirements)], scratch)
    _run_checked([UV, 'pip', 'install', '--quiet', '--python', python, '-c', str(requirements), str(source)], scratch)
    return python


def _four_runs(previous_python: str, workdir: Path, sample: Path, tag: str) -> tuple[Run, Run, Run, Run]:
    """Run the sample the four ways in ``workdir``; the cache is part of the keys, so the path never changes."""
    cache_dir = workdir / '.gremlins_cache'
    with tempfile.TemporaryDirectory() as stash_dir:
        previous_cache = Path(stash_dir) / 'previous-cache'
        _fresh_workdir(sample, workdir)
        previous = _run_sample(previous_python, workdir, 'run 1, previous release, cold')
        if not cache_dir.is_dir() or not any(path.is_file() for path in cache_dir.rglob('*')):
            raise CannotCheckError(
                f'run 1 ({tag}) wrote no files under {cache_dir}, so run 4 has no previous release cache to read; '
                'the previous release must support --gremlin-cache'
            )
        shutil.copytree(cache_dir, previous_cache)

        _fresh_workdir(sample, workdir)
        cold = _run_sample(sys.executable, workdir, 'run 2, candidate, cold')
        warm = _run_sample(sys.executable, workdir, 'run 3, candidate, warm')

        shutil.rmtree(cache_dir, ignore_errors=True)
        shutil.copytree(previous_cache, cache_dir)
        seeded = _run_sample(sys.executable, workdir, "run 4, candidate on run 1's cache")
    return previous, cold, warm, seeded


def _format_wall_time(run: Run) -> str:
    return f'{run.seconds:.1f}s'


def _timing_lines(previous: Run, cold: Run, warm: Run, seeded: Run) -> list[str]:
    def cache_column(run: Run) -> str:
        return (
            'no cache summary'
            if run.cache_counts is None
            else f'{run.cache_counts.hits} hits, {run.cache_counts.misses} misses'
        )

    rows = [
        ('1 previous release, cold', previous),
        ('2 candidate, cold', cold),
        ('3 candidate, warm (own cache)', warm),
        ('4 candidate, previous release cache', seeded),
    ]
    speedup = f'{cold.seconds / warm.seconds:.1f}x' if warm.seconds > 0 else 'n/a'
    return [
        '| Run | Wall time | Cache |',
        '| --- | --- | --- |',
        *(f'| {name} | {_format_wall_time(run)} | {cache_column(run)} |' for name, run in rows),
        '',
        f'Warm cache speedup (run 2 over run 3): {speedup}',
    ]


def _append_to_job_summary(text: str) -> None:
    summary = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary is None or summary == '':
        return
    try:
        with Path(summary).open('a', encoding='utf-8') as handle:
            handle.write(text)
    except OSError as error:
        print(f'could not write GITHUB_STEP_SUMMARY ({summary}): {error}', file=sys.stderr)


def _publish_timings(lines: Sequence[str]) -> None:
    print('\n'.join(lines))
    _append_to_job_summary('### Verdict parity on the sample project\n\n' + '\n'.join(lines) + '\n')


def _annotation(problem: str) -> str:
    escaped = problem.replace('%', '%25').replace('\r', '%0D').replace('\n', '%0A')
    return f'::error title=Verdict parity::{escaped}'


def _publish_failure(version: str, problems: Sequence[str]) -> None:
    headline = f'{version} cannot be released with its verdicts as they are:'
    print(headline)
    for problem in problems:
        print(f'{PROBLEM_PREFIX}{problem}')
    if os.environ.get('GITHUB_ACTIONS') not in {None, ''}:
        for problem in problems:
            print(_annotation(problem))
    _append_to_job_summary('\n'.join(['', headline, *(f'- {problem}' for problem in problems), '']))


def _installed_version(python: str) -> str:
    """Return the ``pytest_gremlins.__version__`` that ``python`` imports."""
    code = 'import pytest_gremlins; print(pytest_gremlins.__version__)'
    return _run_checked([python, '-c', code], Path(tempfile.gettempdir())).strip()


def _require_the_previous_release(python: str, tag: str) -> None:
    installed = _installed_version(python)
    if installed != tag.removeprefix('v'):
        raise CannotCheckError(
            f'run 1 would use pytest-gremlins {installed} ({python}), not {tag}; '
            'the previous release run must use the previous release'
        )


def _require_unused(workdir: Path) -> None:
    if workdir.exists() and (not workdir.is_dir() or any(workdir.iterdir())):
        raise CannotCheckError(f'--workdir {workdir} is not empty; the gate deletes it, so give a new directory')


def _four_runs_in_workdir(python: str, args: argparse.Namespace, tag: str) -> tuple[Run, Run, Run, Run]:
    if args.workdir is not None:
        _require_unused(args.workdir)
        return _four_runs(python, args.workdir, args.sample, tag)
    with tempfile.TemporaryDirectory() as workdir_parent:
        return _four_runs(python, Path(workdir_parent) / 'sample', args.sample, tag)


def _remove_worktree(source: Path) -> None:
    command = [GIT, 'worktree', 'remove', '--force', str(source)]
    try:
        completed = subprocess.run(
            command, cwd=REPO_ROOT, capture_output=True, text=True, check=False, timeout=RUN_TIMEOUT_SECONDS
        )
    except subprocess.TimeoutExpired:
        print(f'could not remove the worktree {source}: `{shlex.join(command)}` timed out', file=sys.stderr)
        return
    if completed.returncode != 0:
        print(f'could not remove the worktree {source}: {_tail(completed.stderr, 3)}', file=sys.stderr)


def _run_four_ways_against(args: argparse.Namespace, tag: str) -> tuple[Run, Run, Run, Run]:
    """Run the four ways, building the previous release's environment from ``tag`` unless one was given."""
    if args.previous_python:
        _require_the_previous_release(args.previous_python, tag)
        return _four_runs_in_workdir(args.previous_python, args, tag)
    with tempfile.TemporaryDirectory() as scratch_name:
        scratch = Path(scratch_name)
        try:
            python = _install_previous_release(tag, scratch, sys.executable)
            _require_the_previous_release(python, tag)
            return _four_runs_in_workdir(python, args, tag)
        finally:
            _remove_worktree(scratch / 'previous-source')


def _require_a_cold_previous_run(previous: Run, tag: str) -> None:
    cache = previous.cache_counts
    if cache is None or cache.misses == 0 or cache.misses != _lookups(previous):
        raise CannotCheckError(
            f'run 1 ({tag}) must look up every gremlin in an empty cache, but it reports {cache}; '
            'its cache was not cold, so the cache it left behind proves nothing about the previous release'
        )


def _evaluate_release(args: argparse.Namespace) -> tuple[str, list[str], list[str]]:
    """Run the gate; return the version checked, its problems, and the lines to print."""
    changelog = read_changelog(args.changelog)
    version = newest_version(changelog) if args.newest else str(args.version)
    version = version.removeprefix('v')
    if not version:
        raise CannotCheckError('the version is empty')
    if args.newest and is_tagged(version):
        return version, [], [f'v{version} is already released; changes since then are checked with the next entry.']
    tag = previous_release_tag(None if args.newest else version)
    if tag is None:
        raise CannotCheckError('no earlier release tag is reachable from HEAD; fetch tags (fetch-depth: 0)')
    previous_markers = released_markers(tag)
    if previous_markers is None:
        raise CannotCheckError(
            f'cannot read the cache markers at {tag} ({VERSIONS_PATH}, {INCREMENTAL_PATH}); '
            'the tag may be missing: fetch tags (fetch-depth: 0)'
        )
    are_markers_unchanged = previous_markers == head_markers()

    runs = _run_four_ways_against(args, tag)
    previous, cold, warm, seeded = runs
    lines = _timing_lines(*runs)
    runs_without_evidence = runs_without_cache_evidence(previous=previous, cold=cold, warm=warm, seeded=seeded)
    if runs_without_evidence:
        _publish_timings(lines)
        raise CannotCheckError(
            f'{" and ".join(runs_without_evidence)} printed no "Cache: N hits, M misses" line, so it proves nothing; '
            'check that the candidate still prints the cache summary with --gremlin-cache'
        )
    _require_a_cold_previous_run(previous, tag)
    needs_reason = not compare_verdicts(previous.verdicts, cold.verdicts).is_empty
    preamble = changelog_preamble(changelog, version) if needs_reason else ''
    problems = check_parity(
        previous, cold, warm, seeded, are_markers_unchanged=are_markers_unchanged, preamble=preamble
    )
    return version, problems, [f'Compared {tag} with the {version} release on {len(cold.verdicts)} gremlins.', *lines]


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('version', nargs='?', help='version being released, with or without the leading v')
    parser.add_argument('--newest', action='store_true', help='check the topmost entry of the changelog instead')
    parser.add_argument('--changelog', type=Path, default=DEFAULT_CHANGELOG, help='path to CHANGELOG.md')
    parser.add_argument('--previous-python', help='an interpreter that has the previous release installed')
    parser.add_argument('--sample', type=Path, default=SAMPLE_DIR, help='the sample project to copy')
    parser.add_argument(
        '--workdir',
        type=Path,
        default=None,
        help='an empty or missing directory to copy the sample into (default: a temporary one); all four runs use '
        'it, because the cache keys include the path',
    )
    args = parser.parse_args(argv)
    if args.newest == (args.version is not None):
        parser.error('give exactly one of the version and --newest')
    return args


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; returns 0 when the release passes, 1 when it fails, 2 when the check could not run."""
    args = _parse_args(argv)
    try:
        version, problems, lines = _evaluate_release(args)
    except CannotCheckError as error:
        print(f'could not check verdict parity: {error}', file=sys.stderr)
        return 2
    except Exception as error:  # exit 2 must never be confused with a failed check (exit 1) or a pass
        print(f'could not check verdict parity: unexpected {type(error).__name__}: {error}', file=sys.stderr)
        traceback.print_exc(file=sys.stderr)
        return 2
    _publish_timings(lines)
    if problems:
        _publish_failure(version, problems)
        return 1
    closing_line = f'The {version} release keeps every verdict on the sample, warm or cold, or says why they changed.'
    print(closing_line)
    _append_to_job_summary(f'\n{closing_line}\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
