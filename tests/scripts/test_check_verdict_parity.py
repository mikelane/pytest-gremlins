"""Tests for scripts/check_verdict_parity.py -- the release gate on verdict drift and stale cache reuse (#1213)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import shlex
import subprocess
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
        cache_counts=parity.CacheCounts(hits=hits, misses=misses),
        seconds=seconds,
    )


def _parity_problems(
    previous: object | None = None,
    cold: object | None = None,
    warm: object | None = None,
    seeded: object | None = None,
    *,
    are_markers_unchanged: bool = True,
    preamble: str = '',
) -> list[str]:
    problems = parity.check_parity(
        previous or _run(),
        cold or _run(),
        warm or _run(hits=2, misses=0, seconds=0.5),
        seeded or _run(hits=2, misses=0, seconds=0.5),
        are_markers_unchanged=are_markers_unchanged,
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
        assert _parity_problems() == []

    def it_fails_naming_the_gremlin_when_the_warm_run_changes_a_verdict(self) -> None:
        warm = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'}, hits=2, misses=0)

        problems = _parity_problems(warm=warm)

        assert any('sample.py:3 comparison: >= to >: zapped -> survived' in problem for problem in problems)
        assert any('warm' in problem for problem in problems)

    def it_fails_when_the_warm_run_reran_instead_of_reading_the_cache(self) -> None:
        problems = _parity_problems(warm=_run(hits=1, misses=1))

        assert any('1 of 2 gremlins' in problem and 'cache' in problem for problem in problems)

    def it_counts_only_the_gremlins_the_cold_run_looked_up_in_the_cache(self) -> None:
        cold = _run(hits=0, misses=1)

        assert _parity_problems(cold=cold, warm=_run(hits=1, misses=0), seeded=_run(hits=1, misses=0)) == []

    def it_fails_when_the_cold_run_already_had_cache_hits(self) -> None:
        problems = _parity_problems(cold=_run(hits=1, misses=1))

        assert any('cold' in problem and 'cache' in problem for problem in problems)

    def it_fails_when_the_seeded_run_changes_a_verdict_relative_to_the_cold_run(self) -> None:
        seeded = _run({**VERDICTS, 'sample.py:7 boolean: and to or': 'zapped'}, hits=2, misses=0)

        problems = _parity_problems(seeded=seeded)

        assert any('sample.py:7 boolean: and to or: survived -> zapped' in problem for problem in problems)
        assert any('previous release' in problem for problem in problems)

    def it_fails_when_equal_markers_did_not_reuse_the_old_cache(self) -> None:
        problems = _parity_problems(seeded=_run(hits=0, misses=2), are_markers_unchanged=True)

        assert any('markers are equal' in problem and 'reused' in problem for problem in problems)

    def it_fails_when_a_raised_marker_did_not_discard_the_old_cache(self) -> None:
        problems = _parity_problems(seeded=_run(hits=2, misses=0), are_markers_unchanged=False)

        assert any('marker' in problem and 'discard' in problem for problem in problems)

    def it_passes_when_a_raised_marker_discarded_the_old_cache(self) -> None:
        assert _parity_problems(seeded=_run(hits=0, misses=2), are_markers_unchanged=False) == []

    def it_fails_when_a_raised_marker_kept_only_part_of_the_old_cache(self) -> None:
        problems = _parity_problems(seeded=_run(hits=1, misses=1), are_markers_unchanged=False)

        assert any('1 of 2' in problem for problem in problems)

    def it_fails_when_the_previous_release_differs_and_the_changelog_says_nothing(self) -> None:
        previous = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})

        problems = _parity_problems(previous=previous)

        assert any('sample.py:3 comparison: >= to >: survived -> zapped' in problem for problem in problems)
        assert any('(verdicts changed: <reason>)' in problem for problem in problems)

    def it_passes_when_the_previous_release_differs_and_the_changelog_gives_a_reason(self) -> None:
        previous = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})

        assert _parity_problems(previous=previous, preamble=f'Intro.\n\n{REASON_LINE}\n') == []

    def it_fails_when_the_reason_is_empty(self) -> None:
        previous = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})

        problems = _parity_problems(previous=previous, preamble='(verdicts changed:  )\n')

        assert any('empty reason' in problem for problem in problems)

    def it_fails_when_the_verdicts_changed_line_is_spelled_in_another_case(self) -> None:
        previous = _run({**VERDICTS, 'sample.py:3 comparison: >= to >': 'survived'})

        problems = _parity_problems(previous=previous, preamble='(Verdicts changed: the rerun path changed)\n')

        assert any('lowercase' in problem for problem in problems)

    def it_reports_a_gremlin_only_one_release_produced(self) -> None:
        previous = _run({'sample.py:3 comparison: >= to >': 'zapped'})

        problems = _parity_problems(previous=previous)

        assert any('added: sample.py:7 boolean: and to or' in problem for problem in problems)

    def it_ignores_a_reason_line_when_nothing_changed_between_the_releases(self) -> None:
        assert _parity_problems(preamble=REASON_LINE) == []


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
        blind = parity.Run(verdicts=dict(VERDICTS), cache_counts=None, seconds=1.0)

        assert parity.runs_without_cache_evidence(previous=blind, cold=_run(), warm=blind, seeded=blind) == [
            'the previous release run',
            'the warm run',
            'the seeded run',
        ]

    def it_returns_nothing_when_every_run_printed_one(self) -> None:
        assert parity.runs_without_cache_evidence(previous=_run(), cold=_run(), warm=_run(), seeded=_run()) == []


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
    four_way_calls: list[bool] = []

    def four_runs(*_: object) -> tuple[object, ...]:
        four_way_calls.append(True)
        return runs or (_run(), _run(), _run(hits=2, misses=0, seconds=0.5), _run(hits=2, misses=0, seconds=0.5))

    monkeypatch.setattr(parity, 'previous_release_tag', lambda *_: tag)
    monkeypatch.setattr(parity, 'released_markers', lambda *_: previous_markers)
    monkeypatch.setattr(parity, 'head_markers', lambda: MARKERS)
    monkeypatch.setattr(parity, 'is_tagged', lambda *_: tagged)
    monkeypatch.setattr(parity, '_four_runs', four_runs)
    monkeypatch.setattr(parity, '_installed_version', lambda *_: (tag or '').removeprefix('v'))
    return four_way_calls


def _main(*args: str) -> int:
    return int(parity.main([*args, '--previous-python', 'unused']))


@pytest.mark.medium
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
        blind = parity.Run(verdicts=dict(VERDICTS), cache_counts=None, seconds=1.0)
        _stub_environment(monkeypatch, (_run(), _run(), blind, _run(hits=2, misses=0)))

        assert _main('1.17.0') == 2
        assert 'the warm run printed no "Cache: N hits, M misses" line' in capsys.readouterr().err

    def it_exits_two_when_no_earlier_release_tag_is_reachable(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        four_way_calls = _stub_environment(monkeypatch, tag=None)

        assert _main('1.17.0') == 2
        assert 'no earlier release tag' in capsys.readouterr().err
        assert four_way_calls == []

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
        four_way_calls = _stub_environment(monkeypatch, tagged=True)
        changelog = tmp_path / 'CHANGELOG.md'
        changelog.write_text(CHANGELOG_WITH_REASON, encoding='utf-8')

        assert _main('--newest', '--changelog', str(changelog)) == 0
        assert four_way_calls == []


def _completed(returncode: int = 0, stdout: str = '', stderr: str = '') -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(args=[], returncode=returncode, stdout=stdout, stderr=stderr)


def _report(workdir: Path, *gremlins: dict[str, object]) -> None:
    report = workdir / parity.REPORT_PATH
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps({'results': list(gremlins)}), encoding='utf-8')


def _gremlin(workdir: Path) -> dict[str, object]:
    return {
        'file_path': str(workdir / 'sample.py'),
        'line_number': 3,
        'operator': 'comparison',
        'description': '>= to >',
        'status': 'zapped',
    }


@pytest.mark.small
class DescribeTail:
    def it_keeps_the_last_lines(self) -> None:
        assert parity._tail('a\nb\nc\nd', lines=2) == 'c\nd'

    def it_keeps_short_text_whole(self) -> None:
        assert parity._tail('a\nb', lines=40) == 'a\nb'


@pytest.mark.medium
class DescribeRunChecked:
    def it_returns_stdout_when_the_command_succeeds(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr(parity.subprocess, 'run', lambda *_, **__: _completed(stdout='frozen\n'))

        assert parity._run_checked(['uv', 'pip', 'freeze'], tmp_path) == 'frozen\n'

    def it_names_the_command_the_directory_the_exit_code_and_the_stderr_tail_when_it_fails(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        stderr = '\n'.join(f'line {number}' for number in range(100))
        monkeypatch.setattr(parity.subprocess, 'run', lambda *_, **__: _completed(3, 'ignored', stderr))

        with pytest.raises(parity.CannotCheckError) as raised:
            parity._run_checked(['uv', 'pip', 'install', 'a b'], tmp_path)

        message = str(raised.value)
        assert shlex.join(['uv', 'pip', 'install', 'a b']) in message
        assert str(tmp_path) in message
        assert 'exited 3' in message
        assert 'line 99' in message
        assert 'line 10\n' not in message

    def it_falls_back_to_stdout_when_stderr_is_empty(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr(parity.subprocess, 'run', lambda *_, **__: _completed(1, 'only stdout', ''))

        with pytest.raises(parity.CannotCheckError, match='only stdout'):
            parity._run_checked(['uv'], tmp_path)

    def it_turns_a_timeout_into_a_cannot_check_error(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        def hang(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd='uv', timeout=1)

        monkeypatch.setattr(parity.subprocess, 'run', hang)

        with pytest.raises(parity.CannotCheckError, match='timed out'):
            parity._run_checked(['uv'], tmp_path)

    def it_passes_the_timeout_to_the_command(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        seen: dict[str, object] = {}

        def record(*_: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            seen.update(kwargs)
            return _completed()

        monkeypatch.setattr(parity.subprocess, 'run', record)

        parity._run_checked(['uv'], tmp_path)

        assert seen['timeout'] == parity.RUN_TIMEOUT_SECONDS


@pytest.mark.medium
class DescribeRunSample:
    LABEL = 'run 2, candidate, cold'

    def it_reads_the_verdicts_from_the_report(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        def run(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
            _report(tmp_path, _gremlin(tmp_path))
            return _completed(1, 'Cache: 0 hits, 1 misses (0% hit rate)\n')

        monkeypatch.setattr(parity.subprocess, 'run', run)

        result = parity._run_sample('python', tmp_path, self.LABEL)

        assert result.verdicts == {'sample.py:3 comparison: >= to >': 'zapped'}
        assert result.cache_counts == parity.CacheCounts(hits=0, misses=1)

    def it_names_the_run_the_command_the_exit_code_and_the_output_when_no_report_was_written(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        monkeypatch.setattr(parity.subprocess, 'run', lambda *_, **__: _completed(4, 'the out', 'the err'))

        with pytest.raises(parity.CannotCheckError) as raised:
            parity._run_sample('python', tmp_path, self.LABEL)

        message = str(raised.value)
        assert self.LABEL in message
        assert 'python -m pytest --gremlins --gremlin-cache' in message
        assert 'exited 4' in message
        assert 'the out' in message
        assert 'the err' in message

    def it_does_not_trust_a_stale_report_the_run_did_not_write(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _report(tmp_path, _gremlin(tmp_path))
        monkeypatch.setattr(parity.subprocess, 'run', lambda *_, **__: _completed(1))

        with pytest.raises(parity.CannotCheckError, match='wrote no report'):
            parity._run_sample('python', tmp_path, self.LABEL)

    def it_raises_when_the_report_has_no_gremlin(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        def run(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
            _report(tmp_path)
            return _completed(0, 'the out', 'the err')

        monkeypatch.setattr(parity.subprocess, 'run', run)

        with pytest.raises(parity.CannotCheckError) as raised:
            parity._run_sample('python', tmp_path, self.LABEL)

        assert self.LABEL in str(raised.value)
        assert 'no gremlin' in str(raised.value)
        assert 'the out' in str(raised.value)

    def it_raises_naming_the_run_when_the_report_is_not_json(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        def run(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
            report = tmp_path / parity.REPORT_PATH
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text('{not json', encoding='utf-8')
            return _completed()

        monkeypatch.setattr(parity.subprocess, 'run', run)

        with pytest.raises(parity.CannotCheckError, match=f'{self.LABEL}: cannot read'):
            parity._run_sample('python', tmp_path, self.LABEL)

    def it_raises_naming_the_run_when_the_report_lacks_the_expected_keys(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        def run(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
            report = tmp_path / parity.REPORT_PATH
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text('{"nothing": []}', encoding='utf-8')
            return _completed()

        monkeypatch.setattr(parity.subprocess, 'run', run)

        with pytest.raises(parity.CannotCheckError, match=f'{self.LABEL}: cannot read'):
            parity._run_sample('python', tmp_path, self.LABEL)

    def it_runs_pytest_without_the_variables_that_change_which_plugins_load(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        for name in ('PYTHONPATH', 'PYTEST_ADDOPTS', 'PYTEST_PLUGINS'):
            monkeypatch.setenv(name, 'leaked')
        seen: dict[str, object] = {}

        def run(*_: object, **kwargs: object) -> subprocess.CompletedProcess[str]:
            seen.update(kwargs)
            _report(tmp_path, _gremlin(tmp_path))
            return _completed()

        monkeypatch.setattr(parity.subprocess, 'run', run)

        parity._run_sample('python', tmp_path, self.LABEL)

        environment = seen['env']
        assert isinstance(environment, dict)
        assert {'PYTHONPATH', 'PYTEST_ADDOPTS', 'PYTEST_PLUGINS'}.isdisjoint(environment)
        assert seen['timeout'] == parity.RUN_TIMEOUT_SECONDS

    def it_turns_a_timeout_into_a_cannot_check_error_naming_the_run(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        def hang(*_: object, **__: object) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(cmd='pytest', timeout=1)

        monkeypatch.setattr(parity.subprocess, 'run', hang)

        with pytest.raises(parity.CannotCheckError, match=f'{self.LABEL}.*timed out'):
            parity._run_sample('python', tmp_path, self.LABEL)


@pytest.mark.medium
class DescribeFourRunsCache:
    def it_raises_naming_run_one_and_the_tag_when_the_previous_release_wrote_no_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        sample = tmp_path / 'sample'
        sample.mkdir()
        (sample / 'sample.py').write_text('x = 1\n', encoding='utf-8')
        monkeypatch.setattr(parity, '_run_sample', lambda _python, _workdir, _label: _run())

        with pytest.raises(parity.CannotCheckError) as raised:
            parity._four_runs('prev', tmp_path / 'work', sample, 'v1.16.1')

        assert 'run 1' in str(raised.value)
        assert 'v1.16.1' in str(raised.value)
        assert '--gremlin-cache' in str(raised.value)

    def it_raises_when_the_cache_directory_the_previous_release_wrote_is_empty(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        sample = tmp_path / 'sample'
        sample.mkdir()
        (sample / 'sample.py').write_text('x = 1\n', encoding='utf-8')

        def run(_python: str, workdir: Path, _label: str) -> object:
            (workdir / '.gremlins_cache').mkdir(exist_ok=True)
            return _run()

        monkeypatch.setattr(parity, '_run_sample', run)

        with pytest.raises(parity.CannotCheckError, match='run 1'):
            parity._four_runs('prev', tmp_path / 'work', sample, 'v1.16.1')


@pytest.mark.medium
class DescribeMainExitCodes:
    def it_exits_two_and_prints_the_traceback_for_an_unexpected_error(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _stub_environment(monkeypatch)

        def boom(*_: object) -> tuple[object, ...]:
            raise RuntimeError('boom')

        monkeypatch.setattr(parity, '_four_runs', boom)

        assert _main('1.17.0') == 2
        error = capsys.readouterr().err
        assert 'unexpected RuntimeError: boom' in error
        assert 'Traceback' in error

    def it_exits_two_for_an_empty_version(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _stub_environment(monkeypatch)

        assert _main('v') == 2
        assert 'the version is empty' in capsys.readouterr().err

    def it_exits_two_when_the_previous_release_markers_cannot_be_read(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _stub_environment(monkeypatch, previous_markers=None)

        assert _main('1.17.0') == 2
        error = capsys.readouterr().err
        assert 'cannot read the cache markers at v1.16.1' in error
        assert 'fetch-depth: 0' in error
        assert parity.VERSIONS_PATH in error
        assert parity.INCREMENTAL_PATH in error

    def it_exits_two_when_the_changelog_cannot_be_read(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _stub_environment(monkeypatch)

        assert _main('1.17.0', '--changelog', str(tmp_path / 'missing.md')) == 2
        assert 'cannot read' in capsys.readouterr().err

    def it_exits_two_when_the_topmost_changelog_entry_is_not_a_version(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _stub_environment(monkeypatch)
        changelog = tmp_path / 'CHANGELOG.md'
        changelog.write_text('# Changelog\n\n## Unreleased\n\nSoon.\n\n## v1.0.0 (2026-01-01)\n', encoding='utf-8')

        assert _main('--newest', '--changelog', str(changelog)) == 2

    @pytest.mark.parametrize('argv', [[], ['1.17.0', '--newest']], ids=['neither', 'both'])
    def it_rejects_arguments_that_do_not_name_exactly_one_of_version_and_newest(self, argv: list[str]) -> None:
        with pytest.raises(SystemExit) as raised:
            parity.main(argv)

        assert raised.value.code == 2

    def it_names_the_candidate_marker_files_when_a_marker_assignment_is_missing(self, tmp_path: Path) -> None:
        for relative in (parity.VERSIONS_PATH, parity.INCREMENTAL_PATH):
            marker_file = tmp_path / relative
            marker_file.parent.mkdir(parents=True, exist_ok=True)
            marker_file.write_text('x = 1\n', encoding='utf-8')

        with pytest.raises(parity.CannotCheckError, match='assignment not found'):
            parity.head_markers(tmp_path)

    def it_still_exits_zero_when_the_job_summary_cannot_be_written(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _stub_environment(monkeypatch)
        monkeypatch.setenv('GITHUB_STEP_SUMMARY', str(tmp_path))

        assert _main('1.17.0') == 0
        captured = capsys.readouterr()
        assert 'could not write GITHUB_STEP_SUMMARY' in captured.err
        assert '| Run | Wall time | Cache |' in captured.out

    def it_prints_the_timings_and_a_hint_when_a_candidate_run_printed_no_cache_summary(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        blind = parity.Run(verdicts=dict(VERDICTS), cache_counts=None, seconds=1.0)
        _stub_environment(monkeypatch, (_run(), _run(), blind, _run(hits=2, misses=0)))

        assert _main('1.17.0') == 2
        captured = capsys.readouterr()
        assert '| Run | Wall time | Cache |' in captured.out
        assert 'still prints the cache summary with --gremlin-cache' in captured.err


@pytest.mark.medium
class DescribeFourRunsOrdering:
    def it_runs_the_previous_release_then_the_candidate_cold_warm_and_on_the_previous_cache(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        sample = tmp_path / 'sample'
        sample.mkdir()
        (sample / 'sample.py').write_text('x = 1\n', encoding='utf-8')
        calls: list[tuple[str, object]] = []

        def run(python: str, workdir: Path, _label: str) -> object:
            cache_dir = workdir / '.gremlins_cache'
            calls.append(
                (python, sorted(path.name for path in cache_dir.iterdir()) if cache_dir.is_dir() else 'absent')
            )
            cache_dir.mkdir(exist_ok=True)
            (cache_dir / str(len(calls) - 1)).write_text('x', encoding='utf-8')
            return _run()

        monkeypatch.setattr(parity, '_run_sample', run)

        parity._four_runs('prev', tmp_path / 'work', sample, 'v1.16.1')

        assert calls == [
            ('prev', 'absent'),
            (sys.executable, 'absent'),
            (sys.executable, ['1']),
            (sys.executable, ['0']),
        ]


@pytest.mark.small
class DescribeInstalledVersion:
    def it_returns_the_version_the_interpreter_reports(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(parity, '_run_checked', lambda *_, **__: '1.16.1\n')

        assert parity._installed_version('python') == '1.16.1'


@pytest.mark.medium
class DescribeInstallPreviousRelease:
    def it_pins_the_old_source_to_the_candidates_dependencies(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        commands: list[list[str]] = []

        def record(command: list[str], _cwd: Path) -> str:
            commands.append(command)
            return 'pytest==8.0\nattrs==24.1\n'

        monkeypatch.setattr(parity, '_run_checked', record)

        parity._install_previous_release('v1.16.1', tmp_path, 'candidate-python')

        freeze = next(command for command in commands if command[1:3] == ['pip', 'freeze'])
        assert '--exclude-editable' in freeze
        assert freeze[freeze.index('--exclude') + 1] == 'pytest-gremlins'
        source_install = commands[-1]
        assert source_install[source_install.index('-c') + 1] == str(tmp_path / 'requirements.txt')
        assert (tmp_path / 'requirements.txt').read_text(encoding='utf-8') == 'pytest==8.0\nattrs==24.1\n'

    def it_refuses_to_run_outside_a_virtual_environment(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setattr(parity.sys, 'prefix', parity.sys.base_prefix)

        with pytest.raises(parity.CannotCheckError, match='virtual environment'):
            parity._install_previous_release('v1.16.1', tmp_path, 'candidate-python')


@pytest.mark.medium
class DescribeMainProvesWhatItCompares:
    def it_exits_two_when_the_previous_release_run_had_a_partial_cache_miss(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _stub_environment(monkeypatch, (_run(hits=1, misses=1), _run(), _run(hits=2, misses=0), _run(hits=2, misses=0)))

        assert _main('1.17.0') == 2
        assert 'run 1' in capsys.readouterr().err

    def it_exits_two_when_the_previous_release_run_printed_no_cache_summary(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        blind = parity.Run(verdicts=dict(VERDICTS), cache_counts=None, seconds=1.0)
        _stub_environment(monkeypatch, (blind, _run(), _run(hits=2, misses=0), _run(hits=2, misses=0)))

        assert _main('1.17.0') == 2
        assert 'the previous release run printed no "Cache: N hits, M misses" line' in capsys.readouterr().err

    def it_exits_two_when_the_interpreter_is_not_the_previous_release(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        four_way_calls = _stub_environment(monkeypatch)
        monkeypatch.setattr(parity, '_installed_version', lambda *_: '1.15.0')

        assert _main('1.17.0') == 2
        error = capsys.readouterr().err
        assert 'v1.16.1' in error
        assert '1.15.0' in error
        assert four_way_calls == []

    def it_exits_two_without_touching_an_explicit_workdir_that_is_not_empty(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        four_way_calls = _stub_environment(monkeypatch)
        (tmp_path / 'precious.txt').write_text('keep', encoding='utf-8')

        assert _main('1.17.0', '--workdir', str(tmp_path)) == 2
        assert 'is not empty' in capsys.readouterr().err
        assert four_way_calls == []
        assert (tmp_path / 'precious.txt').read_text(encoding='utf-8') == 'keep'

    def it_runs_in_a_fresh_temporary_directory_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: list[Path] = []
        _stub_environment(monkeypatch)

        def four_runs(_python: str, workdir: Path, _sample: Path, _tag: str) -> tuple[object, ...]:
            seen.append(workdir)
            return _run(), _run(), _run(hits=2, misses=0), _run(hits=2, misses=0)

        monkeypatch.setattr(parity, '_four_runs', four_runs)

        assert _main('1.17.0') == 0
        assert [path.name for path in seen] == ['sample']
