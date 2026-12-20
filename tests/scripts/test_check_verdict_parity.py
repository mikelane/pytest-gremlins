"""Tests for scripts/check_verdict_parity.py -- the release gate on verdict drift and stale cache reuse (#1213)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import (
    TYPE_CHECKING,
)

import pytest

if TYPE_CHECKING:
    from types import ModuleType

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'


def _load_isolated(name: str) -> ModuleType:
    """Load a script with its sibling imports, then put ``sys.modules`` back as it was.

    Sibling scripts import each other by bare name, and other test files compare exception classes by identity, so
    this file must not leave its own copies of ``check_release_docs`` and friends behind.
    """
    before = dict(sys.modules)
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f'{name}.py')
        assert spec is not None
        assert spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(SCRIPTS))
        for loaded in set(sys.modules) - set(before):
            del sys.modules[loaded]
    return module


parity = _load_isolated('check_verdict_parity')

VERDICTS = {'sample.py:3 comparison: >= to >': 'zapped', 'sample.py:7 boolean: and to or': 'survived'}
REASON_LINE = '(verdicts changed: the rerun path now counts a flaky pass as a survivor)'


def _run(
    verdicts: dict[str, str] | None = None,
    hits: int = 0,
    misses: int = 2,
    seconds: float = 10.0,
) -> object:
    return parity.Run(
        verdicts=dict(VERDICTS if verdicts is None else verdicts),
        cache=parity.CacheCounts(hits=hits, misses=misses),
        seconds=seconds,
    )


def _check(
    previous: object | None = None,
    cold: object | None = None,
    warm: object | None = None,
    seeded: object | None = None,
    *,
    markers_equal: bool = True,
    preamble: str = '',
) -> list[str]:
    problems = parity.check_parity(
        previous or _run(),
        cold or _run(),
        warm or _run(hits=2, misses=0, seconds=0.5),
        seeded or _run(hits=2, misses=0, seconds=0.5),
        markers_equal=markers_equal,
        preamble=preamble,
    )
    return [str(problem) for problem in problems]


@pytest.mark.small
class DescribeParseCacheCounts:
    def it_reads_the_hits_and_misses_from_the_summary_line(self) -> None:
        output = 'Zapped: 19 gremlins (73%)\n\nCache: 26 hits, 3 misses (90% hit rate)\n'

        assert parity.parse_cache_counts(output) == parity.CacheCounts(hits=26, misses=3)

    def it_returns_none_when_the_run_printed_no_cache_summary(self) -> None:
        assert parity.parse_cache_counts('Zapped: 19 gremlins (73%)\n') is None

    def it_ignores_a_line_that_only_mentions_the_cache_in_passing(self) -> None:
        assert parity.parse_cache_counts('note: Cache: 5 hits, 1 misses (83% hit rate) is what we print\n') is None


@pytest.mark.small
class DescribeCheckParity:
    def it_passes_when_every_run_agrees_and_the_warm_runs_read_the_cache(self) -> None:
        assert _check() == []

    def it_fails_naming_the_gremlin_when_the_warm_run_changes_a_verdict(self) -> None:
        warm = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'}, hits=2, misses=0)

        problems = _check(warm=warm)

        assert any('sample.py:3 comparison: >= to >: zapped -> survived' in problem for problem in problems)
        assert any('warm' in problem for problem in problems)

    def it_fails_when_the_warm_run_reran_instead_of_reading_the_cache(self) -> None:
        problems = _check(warm=_run(hits=1, misses=1))

        assert any('1 of 2 gremlins' in problem and 'cache' in problem for problem in problems)

    def it_fails_when_the_cold_run_already_had_cache_hits(self) -> None:
        problems = _check(cold=_run(hits=1, misses=1))

        assert any('cold' in problem and 'cache' in problem for problem in problems)

    def it_fails_when_the_seeded_run_changes_a_verdict_relative_to_the_cold_run(self) -> None:
        seeded = _run({**VERDICTS, 'sample.py:7 boolean: and to or': 'zapped'}, hits=2, misses=0)

        problems = _check(seeded=seeded)

        assert any('sample.py:7 boolean: and to or: survived -> zapped' in problem for problem in problems)
        assert any('previous release' in problem for problem in problems)

    def it_fails_when_equal_markers_did_not_reuse_the_old_cache(self) -> None:
        problems = _check(seeded=_run(hits=0, misses=2), markers_equal=True)

        assert any('markers are equal' in problem and 'reused' in problem for problem in problems)

    def it_fails_when_a_raised_marker_did_not_discard_the_old_cache(self) -> None:
        problems = _check(seeded=_run(hits=2, misses=0), markers_equal=False)

        assert any('marker' in problem and 'discard' in problem for problem in problems)

    def it_passes_when_a_raised_marker_discarded_the_old_cache(self) -> None:
        assert _check(seeded=_run(hits=0, misses=2), markers_equal=False) == []

    def it_fails_when_a_raised_marker_kept_only_part_of_the_old_cache(self) -> None:
        problems = _check(seeded=_run(hits=1, misses=1), markers_equal=False)

        assert any('1 of 2' in problem for problem in problems)

    def it_fails_when_the_previous_release_differs_and_the_changelog_says_nothing(self) -> None:
        previous = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})

        problems = _check(previous=previous)

        assert any('sample.py:3 comparison: >= to >: survived -> zapped' in problem for problem in problems)
        assert any('(verdicts changed: <reason>)' in problem for problem in problems)

    def it_passes_when_the_previous_release_differs_and_the_changelog_gives_a_reason(self) -> None:
        previous = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})

        assert _check(previous=previous, preamble=f'Intro.\n\n{REASON_LINE}\n') == []

    def it_fails_when_the_reason_is_empty(self) -> None:
        previous = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})

        problems = _check(previous=previous, preamble='(verdicts changed:  )\n')

        assert any('empty reason' in problem for problem in problems)

    def it_fails_when_the_line_is_spelled_in_another_case(self) -> None:
        previous = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})

        problems = _check(previous=previous, preamble='(Verdicts changed: the rerun path changed)\n')

        assert any('lowercase' in problem for problem in problems)

    def it_reports_a_gremlin_only_one_release_produced(self) -> None:
        previous = _run({'sample.py:3 comparison: >= to >': 'zapped'})

        problems = _check(previous=previous)

        assert any('added: sample.py:7 boolean: and to or' in problem for problem in problems)

    def it_ignores_a_reason_line_when_nothing_changed_between_the_releases(self) -> None:
        assert _check(preamble=REASON_LINE) == []


@pytest.mark.small
class DescribeVerdictsChangedReasons:
    def it_returns_the_stripped_reason_of_each_line(self) -> None:
        assert parity.verdicts_changed_reasons(f'Intro.\n{REASON_LINE}\n') == [
            'the rerun path now counts a flaky pass as a survivor'
        ]

    def it_ignores_a_line_inside_a_code_span(self) -> None:
        assert parity.verdicts_changed_reasons('Write `(verdicts changed: why)` in the entry.\n') == []

    def it_ignores_a_line_inside_an_indented_code_block(self) -> None:
        assert parity.verdicts_changed_reasons('Intro.\n\n    (verdicts changed: why)\n') == []


@pytest.mark.small
class DescribeRunsWithoutCacheEvidence:
    def it_names_each_run_that_printed_no_cache_summary(self) -> None:
        blind = parity.Run(verdicts=dict(VERDICTS), cache=None, seconds=1.0)

        assert parity.runs_without_cache_evidence(cold=_run(), warm=blind, seeded=blind) == [
            'the warm run',
            'the seeded run',
        ]

    def it_returns_nothing_when_every_run_printed_one(self) -> None:
        assert parity.runs_without_cache_evidence(cold=_run(), warm=_run(), seeded=_run()) == []


MARKERS = parity.Markers(cache_version='1', runner_fidelity_version='rf22')
CHANGELOG_WITH_REASON = (
    f'# Changelog\n\n## v1.17.0 (2026-12-20)\n\n{REASON_LINE}\n\n### Fix\n\n- **A fix.** (no docs: test)\n'
)


def _stub_environment(
    monkeypatch: pytest.MonkeyPatch,
    runs: tuple[object, object, object, object] | None = None,
    *,
    tag: str | None = 'v1.16.1',
    tagged: bool = False,
    previous_markers: object = MARKERS,
) -> list[bool]:
    """Replace everything that touches git, uv or a child pytest; return a list that records each four-way run."""
    ran: list[bool] = []

    def four_runs(*_: object) -> tuple[object, ...]:
        ran.append(True)
        return runs or (_run(), _run(), _run(hits=2, misses=0, seconds=0.5), _run(hits=2, misses=0, seconds=0.5))

    monkeypatch.setattr(parity, 'previous_release_tag', lambda *_: tag)
    monkeypatch.setattr(parity, 'released_markers', lambda *_: previous_markers)
    monkeypatch.setattr(parity, '_candidate_markers', lambda: MARKERS)
    monkeypatch.setattr(parity, '_is_tagged', lambda *_: tagged)
    monkeypatch.setattr(parity, '_four_runs', four_runs)
    return ran


def _main(*args: str) -> int:
    return int(parity.main([*args, '--previous-python', 'unused']))


@pytest.mark.small
class DescribeMain:
    def it_exits_zero_and_prints_the_timings_when_every_run_agrees(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _stub_environment(monkeypatch)
        monkeypatch.delenv('GITHUB_STEP_SUMMARY', raising=False)

        assert _main('1.17.0') == 0
        output = capsys.readouterr().out
        assert '| 2 candidate, cold | 10.0s | 0 hits, 2 misses |' in output
        assert '| 3 candidate, warm (own cache) | 0.5s | 2 hits, 0 misses |' in output
        assert 'Warm cache speedup (run 2 over run 3): 20.0x' in output

    def it_exits_one_naming_the_gremlin_when_the_warm_run_drifts(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        drifted = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'}, hits=2, misses=0)
        _stub_environment(monkeypatch, (_run(), _run(), drifted, _run(hits=2, misses=0)))

        assert _main('1.17.0') == 1
        assert 'PROBLEM: changed: sample.py:3 comparison: >= to >: zapped -> survived' in capsys.readouterr().out

    def it_exits_two_when_a_candidate_run_printed_no_cache_summary(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        blind = parity.Run(verdicts=dict(VERDICTS), cache=None, seconds=1.0)
        _stub_environment(monkeypatch, (_run(), _run(), blind, _run(hits=2, misses=0)))

        assert _main('1.17.0') == 2
        assert 'the warm run printed no "Cache: N hits, M misses" line' in capsys.readouterr().err

    def it_exits_two_when_no_earlier_release_tag_is_reachable(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        ran = _stub_environment(monkeypatch, tag=None)

        assert _main('1.17.0') == 2
        assert 'no earlier release tag' in capsys.readouterr().err
        assert ran == []

    def it_treats_markers_that_differ_from_the_previous_release_as_raised(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _stub_environment(monkeypatch, previous_markers=parity.Markers('0', 'rf21'))

        assert _main('1.17.0') == 1
        assert 'a cache marker was raised' in capsys.readouterr().out


@pytest.mark.medium
class DescribeMainReadingFiles:
    def it_writes_the_timings_to_the_job_summary_when_github_names_one(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _stub_environment(monkeypatch)
        summary = tmp_path / 'summary.md'
        monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(summary))

        _main('1.17.0')

        assert '| 2 candidate, cold | 10.0s |' in summary.read_text(encoding='utf-8')

    def it_exits_two_when_verdicts_changed_and_the_changelog_has_no_entry(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        changed = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})
        _stub_environment(monkeypatch, (changed, _run(), _run(hits=2, misses=0), _run(hits=2, misses=0)))
        changelog = tmp_path / 'CHANGELOG.md'
        changelog.write_text('# Changelog\n\n## v1.0.0 (2026-01-01)\n\nOld.\n', encoding='utf-8')

        assert _main('1.17.0', '--changelog', str(changelog)) == 2
        assert 'no "## v1.17.0" entry' in capsys.readouterr().err

    def it_exits_zero_when_verdicts_changed_and_the_changelog_says_why(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        changed = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})
        _stub_environment(monkeypatch, (changed, _run(), _run(hits=2, misses=0), _run(hits=2, misses=0)))
        changelog = tmp_path / 'CHANGELOG.md'
        changelog.write_text(CHANGELOG_WITH_REASON, encoding='utf-8')

        assert _main('1.17.0', '--changelog', str(changelog)) == 0

    def it_skips_the_runs_for_a_newest_entry_that_is_already_released(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        ran = _stub_environment(monkeypatch, tagged=True)
        changelog = tmp_path / 'CHANGELOG.md'
        changelog.write_text(CHANGELOG_WITH_REASON, encoding='utf-8')

        assert _main('--newest', '--changelog', str(changelog)) == 0
        assert ran == []
