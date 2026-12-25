"""CLI-level tests of benchmarks/score.py (#1109): argument handling and exit codes, on fixture files.

The slow parts (cloning, venvs, real pytest-gremlins runs) are replaced by a fake that returns canned verdicts.
"""

from __future__ import annotations

from collections.abc import Callable
import contextlib
import dataclasses
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest

_REPO = str(Path(__file__).parents[2])
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from benchmarks import score  # noqa: E402
from benchmarks.score_core import EditError  # noqa: E402
from benchmarks.score_files import (  # noqa: E402
    Edit,
    Project,
    RunRecord,
    ScorerError,
)

posix_only = pytest.mark.skipif(
    sys.platform == 'win32', reason='the scorer needs POSIX: flock, venv/bin/python and process groups'
)

VERDICTS = {'a.py:1 comparison: < to <=': 'zapped', 'a.py:2 return: return value to None': 'survived'}
EDIT = {'file': 'a.py', 'old': 'x', 'new': 'y', 'description': 'fixture edit'}


@pytest.fixture(autouse=True)
def _scorer_cache_in_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('PYTEST_GREMLINS_SCORER_CACHE', str(tmp_path / 'scorer-cache'))


def _project(env: dict[str, str] | None = None) -> Project:
    return Project(
        url='u',
        tag='v1',
        commit='c',
        requirements=(),
        gremlin_targets='t',
        pytest_args=(),
        timeout_seconds=1,
        env=env or {},
        edit=Edit('a.py', 'x', 'y', 'fixture edit'),
        holdout=False,
    )


def _corpus(tmp_path: Path, tag: str = 'v1') -> Path:
    path = tmp_path / 'corpus.toml'
    path.write_text(
        'schema = 1\n'
        '[projects.proj]\n'
        f'url = "u"\ntag = "{tag}"\ncommit = "c"\ngremlin_targets = "t"\ntimeout_seconds = 1\n'
        '[projects.proj.edit]\n'
        'file = "a.py"\nold = "x"\nnew = "y"\ndescription = "fixture edit"\n',
        encoding='utf-8',
    )
    return path


def _reference_dir(
    tmp_path: Path,
    tag: str = 'v1',
    verdicts: dict[str, str] | None = None,
    environment: dict[str, object] | None = None,
) -> Path:
    directory = tmp_path / 'reference'
    directory.mkdir()
    scenario = {'verdicts': verdicts or VERDICTS, 'unstable': []}
    document = {
        'schema': 1,
        'project': 'proj',
        'tag': tag,
        'edit': EDIT,
        'scenarios': {'cold': scenario, 'edit_loop': scenario},
    }
    if environment is not None:
        document['environment'] = environment
    (directory / 'proj.json').write_text(json.dumps(document), encoding='utf-8')
    return directory


def _result(
    path: Path,
    *,
    seconds: float = 10.0,
    verdicts: dict[str, str] | None = None,
    node: str = 'box',
    args: tuple[str, ...] = ('--gremlin-cache',),
) -> Path:
    def runs(tested: int) -> dict[str, object]:
        run = {
            'seconds': seconds,
            'gremlins_tested': tested,
            'cache_hits': 0,
            'load_avg': 0.5,
            'verdicts': verdicts or VERDICTS,
        }
        return {'runs': [run, run, run]}

    document = {
        'schema': 3,
        'ref': 'main',
        'ref_sha': 'f' * 40,
        'node': node,
        'system': 'mac',
        'python': '3.13.0',
        'started_at': 'now',
        'repeats': 3,
        'gremlins_args': list(args),
        'corpus': {'proj': {'url': 'u', 'tag': 'v1', 'commit': 'c', 'edit': EDIT, 'packages': ['pytest==8.0.0']}},
        'projects': {'proj': {'scenarios': {'cold': runs(2), 'edit_loop': runs(1)}}},
    }
    path.write_text(json.dumps(document), encoding='utf-8')
    return path


@pytest.mark.medium
class DescribeCompareCommand:
    def _compare_with_different_args(self, tmp_path: Path, *extra: str) -> int:
        baseline = _result(tmp_path / 'a.json')
        candidate = _result(tmp_path / 'b.json', args=('--gremlin-cache', '--gremlin-workers=64'))
        return score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
                *extra,
            ]
        )

    def it_exits_two_when_the_gremlins_arguments_differ(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert self._compare_with_different_args(tmp_path) == score.EXIT_CANNOT_RUN
        assert '--allow-different-args' in capsys.readouterr().err

    def it_compares_different_gremlins_arguments_with_the_flag_and_keeps_the_note(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert self._compare_with_different_args(tmp_path, '--allow-different-args') == 0
        assert 'note: gremlins arguments differ' in capsys.readouterr().out

    @pytest.mark.parametrize('seconds', [0.0, -5.0])
    def it_exits_two_for_a_score_file_with_an_impossible_time(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str], seconds: float
    ) -> None:
        baseline, candidate = _result(tmp_path / 'a.json'), _result(tmp_path / 'b.json', seconds=seconds)

        code = score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert 'expected a positive, finite number of seconds' in capsys.readouterr().err

    def it_reports_no_significant_change_for_two_identical_results(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline, candidate = _result(tmp_path / 'a.json'), _result(tmp_path / 'b.json')

        code = score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == 0
        output = capsys.readouterr().out
        assert output.count('no significant change') == 2
        assert 'baseline 10.0s spread 0.0s, candidate 10.0s spread 0.0s' in output

    def it_fails_a_faster_candidate_with_one_flipped_verdict_and_names_it(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        flipped = {**VERDICTS, 'a.py:2 return: return value to None': 'zapped'}
        baseline = _result(tmp_path / 'a.json')
        candidate = _result(tmp_path / 'b.json', seconds=1.0, verdicts=flipped)

        code = score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        output = capsys.readouterr().out
        assert code == 1
        assert 'a.py:2 return: return value to None: survived -> zapped' in output
        assert 'no speedup reported' in output

    def it_refuses_results_from_two_machines_with_exit_two(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline, candidate = _result(tmp_path / 'a.json', node='ci'), _result(tmp_path / 'b.json')

        code = score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert "the baseline ran on machine 'ci'" in capsys.readouterr().err

    def it_fails_loudly_when_the_reference_was_made_for_another_tag(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline, candidate = _result(tmp_path / 'a.json'), _result(tmp_path / 'b.json')

        code = score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path, tag='v2')),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert 'regenerate' in capsys.readouterr().err


@pytest.mark.medium
class DescribeCompareCoverage:
    def it_exits_one_when_the_candidate_scored_no_project(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline = _result(tmp_path / 'a.json')
        candidate = _result(tmp_path / 'b.json')
        document = json.loads(candidate.read_text(encoding='utf-8'))
        document['projects'] = {}
        candidate.write_text(json.dumps(document), encoding='utf-8')

        code = score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == score.EXIT_FAILED
        assert 'proj is in the baseline but the candidate has no results for it' in capsys.readouterr().out


class _FakeRuns:
    """Stands in for the clone, venv and pytest-gremlins runs.

    Every run returns ``verdicts``. A run with gremlins arguments on an edited tree reports one gremlin re-tested
    instead of two, as a warm cache would.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, verdicts: dict[str, str]) -> None:
        self.edited = False
        self.verdicts = verdicts
        self.calls = 0
        interpreter = tmp_path / 'python'
        monkeypatch.setattr(score, 'resolve_ref', lambda _ref: 'f' * 40)
        monkeypatch.setattr(score, 'describe_commit', lambda _sha: 'v1.0.0-2-gffffffffffff')
        monkeypatch.setattr(score, 'ensure_environment', lambda *_a, **_k: (interpreter, tmp_path / 'work'))
        monkeypatch.setattr(score, 'ensure_checkout', lambda *_a, **_k: tmp_path / 'checkout')
        monkeypatch.setattr(score, 'interpreter_version', lambda _: '3.13.0')
        monkeypatch.setattr(score, 'installed_packages', lambda _interpreter: ('pytest==8.0.0',))
        monkeypatch.setattr(score, 'materialize', self._materialize)
        monkeypatch.setattr(score, 'apply_manifest_edit', self._edit)
        monkeypatch.setattr(score, 'run_gremlins', self._run)

    def _materialize(self, _checkout: Path, _work: Path) -> None:
        self.edited = False

    def _edit(self, _work: Path, _project: Project) -> None:
        self.edited = True

    def _run(self, _interpreter: Path, _work: Path, _project: Project, args: list[str]) -> RunRecord:
        self.calls += 1
        tested = 1 if self.edited and args else 2
        return RunRecord(1.0, tested, 0, 0.5, self.verdicts)


@posix_only
@pytest.mark.medium
class DescribeRunCommand:
    def it_writes_a_result_with_both_scenarios_and_exits_zero_when_parity_holds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        out = tmp_path / 'result.json'

        code = score.main(
            [
                'run',
                '--ref',
                'HEAD',
                '--repeats',
                '2',
                '--out',
                str(out),
                '--gremlins-arg=--gremlin-cache',
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        result = json.loads(out.read_text(encoding='utf-8'))
        scenarios = result['projects']['proj']['scenarios']
        assert code == 0
        assert [len(scenarios[name]['runs']) for name in ('cold', 'edit_loop')] == [2, 2]
        assert result['python'] == '3.13.0'
        assert score.load_score_file(out).projects['proj']['cold'][0].verdicts == VERDICTS
        assert 'parity PASS' in capsys.readouterr().out

    def it_exits_one_when_a_run_drops_a_gremlin(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, {'a.py:1 comparison: < to <=': 'zapped'})

        code = score.main(
            [
                'run',
                '--ref',
                'HEAD',
                '--repeats',
                '1',
                '--out',
                str(tmp_path / 'r.json'),
                '--gremlins-arg=--gremlin-cache',
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == 1
        assert 'missing: a.py:2 return: return value to None' in capsys.readouterr().out

    def it_exits_one_when_a_cold_run_read_a_cache(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        monkeypatch.setattr(score, 'run_gremlins', lambda *_a: RunRecord(1.0, 1, 5, 0.5, VERDICTS))

        code = score.main(
            [
                'run',
                '--ref',
                'HEAD',
                '--repeats',
                '1',
                '--out',
                str(tmp_path / 'r.json'),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == score.EXIT_FAILED
        assert 'proj cold run read 5 results from a cache' in capsys.readouterr().out

    def it_exits_two_and_names_a_project_the_manifest_lacks(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = score.main(['run', '--ref', 'HEAD', '--project', 'nope', '--corpus', str(_corpus(tmp_path))])

        assert code == score.EXIT_CANNOT_RUN
        assert 'unknown project: nope' in capsys.readouterr().err


@posix_only
@pytest.mark.medium
class DescribeRegenerateCommand:
    def it_refuses_to_overwrite_without_force_and_prints_the_per_gremlin_diff(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, {**VERDICTS, 'a.py:1 comparison: < to <=': 'survived'})
        reference_dir = _reference_dir(tmp_path)
        before = (reference_dir / 'proj.json').read_text(encoding='utf-8')

        code = score.main(['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)])

        assert code == score.EXIT_FAILED
        assert 'cold: changed: a.py:1 comparison: < to <=: zapped -> survived' in capsys.readouterr().out
        assert (reference_dir / 'proj.json').read_text(encoding='utf-8') == before

    def it_overwrites_with_force(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        changed = {**VERDICTS, 'a.py:1 comparison: < to <=': 'survived'}
        _FakeRuns(monkeypatch, tmp_path, changed)
        reference_dir = _reference_dir(tmp_path)

        code = score.main(
            ['regenerate', '--force', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)]
        )

        written = json.loads((reference_dir / 'proj.json').read_text(encoding='utf-8'))
        assert code == 0
        assert written['scenarios']['cold']['verdicts'] == changed
        assert written['tag'] == 'v1'
        assert 'commit' not in written

    def it_replaces_a_reference_made_for_another_tag_with_force_and_says_the_pin_changed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        reference_dir = _reference_dir(tmp_path, tag='v0')

        code = score.main(
            ['regenerate', '--force', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)]
        )

        written = json.loads((reference_dir / 'proj.json').read_text(encoding='utf-8'))
        assert code == 0
        assert written['tag'] == 'v1'
        assert 'the proj reference was made for v0; the manifest pins v1' in capsys.readouterr().out

    def it_still_refuses_a_stale_reference_without_force(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        reference_dir = _reference_dir(tmp_path, tag='v0')

        code = score.main(['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)])

        assert code == score.EXIT_FAILED
        assert 'the manifest pins v1' in capsys.readouterr().out

    def it_records_the_resolved_commit_the_reference_was_generated_from(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        reference_dir = tmp_path / 'fresh'

        score.main(['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)])

        written = json.loads((reference_dir / 'proj.json').read_text(encoding='utf-8'))
        assert written['generated_from'] == 'v1.0.0-2-gffffffffffff'

    def it_leaves_no_reference_when_git_cannot_describe_the_commit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)

        def refuse(_sha: str) -> str:
            raise ScorerError('git describe failed')

        monkeypatch.setattr(score, 'describe_commit', refuse)
        reference_dir = tmp_path / 'fresh'

        code = score.main(['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)])

        assert code == score.EXIT_CANNOT_RUN
        assert not (reference_dir / 'proj.json').exists()

    def it_writes_a_new_reference_without_force_when_none_exists(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        reference_dir = tmp_path / 'fresh'

        code = score.main(['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)])

        assert code == 0
        assert (reference_dir / 'proj.json').is_file()


OLD_ENVIRONMENT: dict[str, object] = {'python': '3.12.0', 'packages': ['pytest==7.0.0'], 'backfilled': False}


@posix_only
@pytest.mark.medium
class DescribeReferenceEnvironment:
    def it_is_recorded_when_a_reference_is_generated(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        reference_dir = tmp_path / 'fresh'

        score.main(['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)])

        written = json.loads((reference_dir / 'proj.json').read_text(encoding='utf-8'))
        assert written['environment'] == {'python': '3.13.0', 'packages': ['pytest==8.0.0'], 'backfilled': False}

    def it_is_listed_beside_a_parity_failure_of_a_run(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, {'a.py:1 comparison: < to <=': 'zapped'})

        score.main(
            [
                *('run', '--ref', 'HEAD', '--repeats', '1', '--out', str(tmp_path / 'r.json')),
                *('--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=OLD_ENVIRONMENT))),
            ]
        )

        output = capsys.readouterr().out
        assert 'python: 3.12.0 in the reference, 3.13.0 now' in output
        assert 'pytest: ==7.0.0 in the reference, ==8.0.0 now' in output

    def it_says_the_environment_is_unchanged_when_a_parity_failure_has_no_drift(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, {'a.py:1 comparison: < to <=': 'zapped'})
        same: dict[str, object] = {'python': '3.13.0', 'packages': ['pytest==8.0.0'], 'backfilled': False}

        score.main(
            [
                *('run', '--ref', 'HEAD', '--repeats', '1', '--out', str(tmp_path / 'r.json')),
                *('--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=same))),
            ]
        )

        output = capsys.readouterr().out
        assert '  environment: same as the reference' in output
        assert '\n\n' not in output

    def it_is_listed_once_when_only_the_cold_runs_fail_parity(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        references = _reference_dir(tmp_path, environment=OLD_ENVIRONMENT)
        document = json.loads((references / 'proj.json').read_text(encoding='utf-8'))
        document['scenarios']['cold']['verdicts'] = {**VERDICTS, 'a.py:2 return: return value to None': 'zapped'}
        (references / 'proj.json').write_text(json.dumps(document), encoding='utf-8')

        score.main(
            [
                *('run', '--ref', 'HEAD', '--repeats', '1', '--out', str(tmp_path / 'r.json')),
                *('--corpus', str(_corpus(tmp_path)), '--reference-dir', str(references)),
            ]
        )

        assert capsys.readouterr().out.count('python: 3.12.0 in the reference, 3.13.0 now') == 1

    def it_says_when_the_reference_environment_was_backfilled(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, {'a.py:1 comparison: < to <=': 'zapped'})
        backfilled = {**OLD_ENVIRONMENT, 'backfilled': True}

        score.main(
            [
                *('run', '--ref', 'HEAD', '--repeats', '1', '--out', str(tmp_path / 'r.json')),
                *('--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=backfilled))),
            ]
        )

        assert 'read from the venv after the reference was made' in capsys.readouterr().out

    def it_prints_the_drift_once_per_project_in_a_comparison_that_fails_two_scenarios(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline = _result(tmp_path / 'a.json')
        candidate = _result(tmp_path / 'b.json', verdicts={'a.py:1 comparison: < to <=': 'zapped'})

        score.main(
            [
                *('compare', str(baseline), str(candidate), '--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=OLD_ENVIRONMENT))),
            ]
        )

        assert capsys.readouterr().out.count('pytest: ==7.0.0 in the reference') == 1

    def it_lists_the_environment_differences_when_regenerate_lists_the_verdict_differences(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, {**VERDICTS, 'a.py:1 comparison: < to <=': 'survived'})
        reference_dir = _reference_dir(tmp_path, environment=OLD_ENVIRONMENT)

        score.main(['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(reference_dir)])

        output = capsys.readouterr().out
        assert 'python: 3.12.0 in the reference, 3.13.0 now' in output
        assert 'pytest: ==7.0.0 in the reference, ==8.0.0 now' in output

    def it_is_not_listed_when_parity_holds(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)

        score.main(
            [
                *('run', '--ref', 'HEAD', '--repeats', '1', '--out', str(tmp_path / 'r.json')),
                *('--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=OLD_ENVIRONMENT))),
            ]
        )

        assert 'in the reference' not in capsys.readouterr().out

    def it_is_listed_beside_a_parity_failure_of_a_comparison(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline = _result(tmp_path / 'a.json')
        candidate = _result(tmp_path / 'b.json', verdicts={'a.py:1 comparison: < to <=': 'zapped'})

        score.main(
            [
                *('compare', str(baseline), str(candidate), '--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=OLD_ENVIRONMENT))),
            ]
        )

        assert 'pytest: ==7.0.0 in the reference, ==8.0.0 now' in capsys.readouterr().out

    def it_describes_the_environment_of_the_baseline_when_only_the_baseline_fails_parity(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline = _result(tmp_path / 'a.json', verdicts={'a.py:1 comparison: < to <=': 'zapped'})
        document = json.loads(baseline.read_text(encoding='utf-8'))
        baseline.write_text(json.dumps({**document, 'python': '3.14.0'}), encoding='utf-8')
        candidate = _result(tmp_path / 'b.json')
        same_as_candidate: dict[str, object] = {'python': '3.13.0', 'packages': ['pytest==8.0.0'], 'backfilled': False}

        score.main(
            [
                *('compare', str(baseline), str(candidate), '--allow-different-environment'),
                *('--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=same_as_candidate))),
            ]
        )

        output = capsys.readouterr().out
        assert 'environment: python: 3.13.0 in the reference, 3.14.0 now' in output
        assert 'same as the reference' not in output

    def it_is_compared_with_the_candidate_when_only_the_candidate_fails_parity(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline = _result(tmp_path / 'a.json')
        candidate = _result(tmp_path / 'b.json', verdicts={'a.py:1 comparison: < to <=': 'zapped'})
        document = json.loads(candidate.read_text(encoding='utf-8'))
        document['python'] = '3.14.0'
        candidate.write_text(json.dumps(document), encoding='utf-8')

        score.main(
            [
                *('compare', str(baseline), str(candidate), '--allow-different-environment'),
                *('--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=OLD_ENVIRONMENT))),
            ]
        )

        output = capsys.readouterr().out
        assert 'python: 3.12.0 in the reference, 3.14.0 now' in output
        assert '3.13.0 now' not in output

    def it_is_not_listed_when_parity_holds_in_a_comparison(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        baseline, candidate = _result(tmp_path / 'a.json'), _result(tmp_path / 'b.json')

        code = score.main(
            [
                *('compare', str(baseline), str(candidate), '--corpus', str(_corpus(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path, environment=OLD_ENVIRONMENT))),
            ]
        )

        assert code == 0
        assert 'in the reference' not in capsys.readouterr().out


def _corpus_with_a_held_out_project(tmp_path: Path) -> Path:
    path = tmp_path / 'corpus.toml'
    project = (
        'url = "u"\ntag = "v1"\ncommit = "c"\ngremlin_targets = "t"\ntimeout_seconds = 1\n{extra}'
        '[projects.{name}.edit]\nfile = "a.py"\nold = "x"\nnew = "y"\ndescription = "fixture edit"\n'
    )
    path.write_text(
        'schema = 1\n'
        + '[projects.proj]\n'
        + project.format(name='proj', extra='')
        + '[projects.held]\n'
        + project.format(name='held', extra='holdout = true\n'),
        encoding='utf-8',
    )
    return path


@posix_only
@pytest.mark.medium
class DescribeHeldOutProjects:
    def _prepared(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *extra: str) -> tuple[int, list[str]]:
        prepared: list[str] = []
        monkeypatch.setattr(score, 'resolve_ref', lambda _ref: 'f' * 40)
        monkeypatch.setattr(score, 'ensure_environment', lambda name, *_a: prepared.append(name))
        code = score.main(
            ['prepare', '--ref', 'HEAD', '--corpus', str(_corpus_with_a_held_out_project(tmp_path)), *extra]
        )
        return code, prepared

    def it_leaves_a_held_out_project_out_of_prepare_by_default(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert self._prepared(tmp_path, monkeypatch) == (0, ['proj'])

    def it_includes_a_held_out_project_when_asked(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        assert self._prepared(tmp_path, monkeypatch, '--include-holdout') == (0, ['proj', 'held'])

    def it_works_on_only_the_held_out_project_when_named_with_the_flag(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert self._prepared(tmp_path, monkeypatch, '--project', 'held', '--include-holdout') == (0, ['held'])

    def it_refuses_a_held_out_project_named_without_the_flag(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code, prepared = self._prepared(tmp_path, monkeypatch, '--project', 'held')

        assert (code, prepared) == (score.EXIT_CANNOT_RUN, [])
        assert 'held is a held-out project; pass --include-holdout' in capsys.readouterr().err

    def it_exits_two_when_every_project_in_the_manifest_is_held_out(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(score, 'resolve_ref', lambda _ref: 'f' * 40)
        corpus = _corpus(tmp_path)
        text = corpus.read_text(encoding='utf-8')
        corpus.write_text(text.replace('[projects.proj]\n', '[projects.proj]\nholdout = true\n'), encoding='utf-8')

        code = score.main(['prepare', '--ref', 'HEAD', '--corpus', str(corpus)])

        assert code == score.EXIT_CANNOT_RUN
        assert 'no project to work on' in capsys.readouterr().err

    def it_exits_two_when_the_manifest_has_no_project_even_with_the_flag(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(score, 'resolve_ref', lambda _ref: 'f' * 40)
        corpus = tmp_path / 'empty.toml'
        corpus.write_text('schema = 1\n[projects]\n', encoding='utf-8')

        code = score.main(['prepare', '--ref', 'HEAD', '--include-holdout', '--corpus', str(corpus)])

        assert code == score.EXIT_CANNOT_RUN
        assert 'no project to work on' in capsys.readouterr().err

    def it_leaves_a_held_out_project_out_of_run_by_default(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        out = tmp_path / 'r.json'

        code = score.main(
            [
                *('run', '--ref', 'HEAD', '--repeats', '1', '--out', str(out)),
                *('--corpus', str(_corpus_with_a_held_out_project(tmp_path))),
                *('--reference-dir', str(_reference_dir(tmp_path))),
            ]
        )

        assert code == 0
        assert list(score.load_score_file(out).projects) == ['proj']

    def it_scores_a_held_out_project_when_run_is_asked_to(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        out = tmp_path / 'r.json'
        references = _reference_dir(tmp_path)
        document = json.loads((references / 'proj.json').read_text(encoding='utf-8'))
        (references / 'held.json').write_text(json.dumps({**document, 'project': 'held'}), encoding='utf-8')

        code = score.main(
            [
                *('run', '--ref', 'HEAD', '--repeats', '1', '--out', str(out), '--include-holdout'),
                *('--corpus', str(_corpus_with_a_held_out_project(tmp_path))),
                *('--reference-dir', str(references)),
            ]
        )

        assert code == 0
        assert sorted(score.load_score_file(out).projects) == ['held', 'proj']

    def it_leaves_a_held_out_project_out_of_regenerate_by_default(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        reference_dir = tmp_path / 'fresh'

        score.main(
            [
                'regenerate',
                '--corpus',
                str(_corpus_with_a_held_out_project(tmp_path)),
                '--reference-dir',
                str(reference_dir),
            ]
        )

        assert [path.name for path in reference_dir.iterdir()] == ['proj.json']

    def it_regenerates_a_held_out_project_when_asked(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        reference_dir = tmp_path / 'fresh'

        score.main(
            [
                *('regenerate', '--include-holdout', '--reference-dir', str(reference_dir)),
                *('--corpus', str(_corpus_with_a_held_out_project(tmp_path))),
            ]
        )

        assert sorted(path.name for path in reference_dir.iterdir()) == ['held.json', 'proj.json']


@pytest.mark.medium
class DescribeCannotRunExitCodes:
    @posix_only
    def it_exits_two_when_the_manifest_edit_does_not_apply(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)

        def refuse(_work: Path, _project: Project) -> None:
            raise EditError('the edit text was not found')

        monkeypatch.setattr(score, 'apply_manifest_edit', refuse)

        code = score.main(
            ['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(tmp_path / 'fresh')]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert 'the edit text was not found' in capsys.readouterr().err

    @posix_only
    def it_exits_two_when_the_reference_runs_disagree_too_much(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)

        def unstable(*_a: object, **_k: object) -> list[dict[str, str]]:
            return [{'g': 'zapped'}, {'g': 'survived'}, {'g': 'zapped'}]

        monkeypatch.setattr(score, '_reference_runs', unstable)

        code = score.main(
            ['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(tmp_path / 'fresh')]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert 'proj cold: 1 of 1 gremlins are unstable' in capsys.readouterr().err

    @pytest.mark.parametrize('repeats', ['0', '-2'])
    @posix_only
    def it_rejects_repeats_below_one_before_running_anything(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], repeats: str
    ) -> None:
        fake = _FakeRuns(monkeypatch, tmp_path, VERDICTS)

        code = score.main(
            [
                'run',
                '--ref',
                'HEAD',
                '--repeats',
                repeats,
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert '--repeats must be at least 1' in capsys.readouterr().err
        assert fake.calls == 0

    def it_exits_two_when_a_reference_file_is_missing(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        baseline, candidate = _result(tmp_path / 'a.json'), _result(tmp_path / 'b.json')

        code = score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(tmp_path / 'none'),
            ]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert 'cannot read' in capsys.readouterr().err

    def it_exits_two_when_a_score_file_is_missing(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        code = score.main(['compare', str(tmp_path / 'gone.json'), str(_result(tmp_path / 'b.json'))])

        assert code == score.EXIT_CANNOT_RUN
        assert 'gone.json' in capsys.readouterr().err

    def it_exits_two_when_a_score_file_is_not_json(self, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
        broken = tmp_path / 'broken.json'
        broken.write_text('{not json', encoding='utf-8')

        code = score.main(['compare', str(broken), str(_result(tmp_path / 'b.json'))])

        assert code == score.EXIT_CANNOT_RUN
        assert 'not valid JSON' in capsys.readouterr().err

    def it_exits_two_and_names_the_field_of_a_malformed_score_file(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        malformed = _result(tmp_path / 'm.json')
        document = json.loads(malformed.read_text(encoding='utf-8'))
        del document['node']
        malformed.write_text(json.dumps(document), encoding='utf-8')

        code = score.main(['compare', str(malformed), str(_result(tmp_path / 'b.json'))])

        assert code == score.EXIT_CANNOT_RUN
        assert "missing field 'node'" in capsys.readouterr().err


@pytest.mark.small
class DescribeFilterPackages:
    FREEZE = (
        'attrs==24.1.0\n-e file:///work/proj\npytest==8.3.1\npytest-gremlins @ git+file:///repo@abc\nPluggy==1.5.0\n\n'
    )

    def it_drops_the_editable_project_and_pytest_gremlins_and_sorts_the_rest(self) -> None:
        assert score.filter_packages(self.FREEZE) == ('attrs==24.1.0', 'pluggy==1.5.0', 'pytest==8.3.1')

    def it_drops_pytest_gremlins_written_with_an_equals_pin(self) -> None:
        assert score.filter_packages('pytest_gremlins==1.18.0\npytest==8\n') == ('pytest==8',)

    def it_keeps_a_package_whose_name_only_starts_like_pytest_gremlins(self) -> None:
        assert score.filter_packages('pytest-gremlins-extra==1\n') == ('pytest-gremlins-extra==1',)


@pytest.mark.medium
class DescribeEnvironmentTag:
    """A venv is reused only for the same gremlins ref, Python, project commit and requirements."""

    def it_is_stable_for_the_same_inputs(self) -> None:
        assert score.environment_tag('proj', _project(), 'a' * 40, '3.13') == score.environment_tag(
            'proj', _project(), 'a' * 40, '3.13'
        )

    def it_changes_when_the_project_commit_changes(self) -> None:
        moved = dataclasses.replace(_project(), commit='d')

        assert score.environment_tag('proj', moved, 'a' * 40, '3.13') != score.environment_tag(
            'proj', _project(), 'a' * 40, '3.13'
        )

    def it_changes_when_the_requirements_change(self) -> None:
        wider = dataclasses.replace(_project(), requirements=('pytest', 'extra'))

        assert score.environment_tag('proj', wider, 'a' * 40, '3.13') != score.environment_tag(
            'proj', _project(), 'a' * 40, '3.13'
        )

    def it_still_names_the_ref_python_and_project(self) -> None:
        tag = score.environment_tag('proj', _project(), 'abcdef1234567890' * 2, '3.13')

        assert tag.startswith('abcdef123456-py3.13-proj-')


@pytest.mark.medium
class DescribeEnsureCheckout:
    """A fetch that fails halfway must leave nothing that later calls mistake for a finished checkout."""

    def _fake_git(self, monkeypatch: pytest.MonkeyPatch, *, head: str, fail_checkout: bool) -> list[list[str]]:
        calls: list[list[str]] = []

        def fake_run(command: list[str], _cwd: Path | None = None) -> str:
            calls.append(command)
            if 'clone' in command:
                (Path(command[-1]) / '.git').mkdir(parents=True)
            if fail_checkout and 'checkout' in command:
                raise score.ScorerError('git checkout failed')
            return f'{head}\n'

        monkeypatch.setattr(score, '_run', fake_run)
        return calls

    def it_leaves_no_checkout_behind_when_the_checkout_step_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_GREMLINS_SCORER_CACHE', str(tmp_path))
        self._fake_git(monkeypatch, head='c', fail_checkout=True)

        with pytest.raises(score.ScorerError, match='git checkout failed'):
            score.ensure_checkout('proj', _project())

        assert list((tmp_path / 'checkouts').iterdir()) == []

    def it_fetches_again_after_a_failed_fetch(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv('PYTEST_GREMLINS_SCORER_CACHE', str(tmp_path))
        self._fake_git(monkeypatch, head='c', fail_checkout=True)
        with pytest.raises(score.ScorerError):
            score.ensure_checkout('proj', _project())
        self._fake_git(monkeypatch, head='c', fail_checkout=False)

        checkout = score.ensure_checkout('proj', _project())

        assert (checkout / '.git').is_dir()
        assert checkout.name == 'proj-c'

    def it_refuses_a_checkout_that_is_not_at_the_pinned_commit(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._fake_git(monkeypatch, head='moved', fail_checkout=False)

        with pytest.raises(score.ScorerError, match='proj checkout is at moved, not the pinned c'):
            score.ensure_checkout('proj', _project())

    def it_gives_every_fresh_fetch_a_new_token(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv('PYTEST_GREMLINS_SCORER_CACHE', str(tmp_path))
        self._fake_git(monkeypatch, head='c', fail_checkout=False)
        checkout = score.ensure_checkout('proj', _project())
        token_file = checkout.with_name('proj-c.fetched')
        first = token_file.read_text(encoding='utf-8')
        shutil.rmtree(checkout)

        score.ensure_checkout('proj', _project())

        assert token_file.read_text(encoding='utf-8') != first

    def it_writes_the_new_token_before_the_checkout_is_swapped_in(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_GREMLINS_SCORER_CACHE', str(tmp_path))
        self._fake_git(monkeypatch, head='c', fail_checkout=False)
        checkout = score.ensure_checkout('proj', _project())
        token_file = checkout.with_name('proj-c.fetched')
        old = token_file.read_text(encoding='utf-8')
        shutil.rmtree(checkout)

        def crash(_self: Path, _target: Path) -> Path:
            raise OSError('killed')

        monkeypatch.setattr(Path, 'rename', crash)
        with pytest.raises(OSError, match='killed'):
            score.ensure_checkout('proj', _project())

        assert token_file.read_text(encoding='utf-8') != old

    def it_removes_a_partial_directory_a_killed_fetch_left_behind(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_GREMLINS_SCORER_CACHE', str(tmp_path))
        stale = tmp_path / 'checkouts' / 'proj-c.partial'
        (stale / '.git').mkdir(parents=True)
        self._fake_git(monkeypatch, head='c', fail_checkout=False)

        score.ensure_checkout('proj', _project())

        assert not stale.exists()


@pytest.mark.medium
class DescribeWorkTree:
    def it_is_a_fresh_copy_of_the_checkout_without_its_git_folder(self, tmp_path: Path) -> None:
        checkout, work = tmp_path / 'checkout', tmp_path / 'work'
        (checkout / '.git').mkdir(parents=True)
        (checkout / 'a.py').write_text('pinned', encoding='utf-8')
        (work / '.gremlins_cache').mkdir(parents=True)

        score.materialize(checkout, work)

        assert [path.name for path in work.iterdir()] == ['a.py']
        assert (work / 'a.py').read_text(encoding='utf-8') == 'pinned'

    def it_gets_the_manifest_edit_written_to_the_named_file(self, tmp_path: Path) -> None:
        (tmp_path / 'a.py').write_text('a = x', encoding='utf-8')

        score.apply_manifest_edit(tmp_path, _project())

        assert (tmp_path / 'a.py').read_text(encoding='utf-8') == 'a = y'


@pytest.mark.medium
class DescribeBuildFromAPinnedTree:
    """A project whose version comes from git cannot be built from a tree without ``.git``, so the scorer says it."""

    def it_pins_the_version_to_the_manifest_tag_without_its_v(self) -> None:
        project = dataclasses.replace(_project(), tag='v8.0.5')

        environment = score.build_env_vars(project, {'HOME': '/h'})

        assert environment == {'HOME': '/h', 'SETUPTOOLS_SCM_PRETEND_VERSION': '8.0.5'}

    def it_keeps_a_tag_that_has_no_v_and_replaces_an_inherited_pin(self) -> None:
        project = dataclasses.replace(_project(), tag='25.3.0')

        environment = score.build_env_vars(project, {'SETUPTOOLS_SCM_PRETEND_VERSION': '0.0.1'})

        assert environment['SETUPTOOLS_SCM_PRETEND_VERSION'] == '25.3.0'

    def it_copies_files_the_build_generated_into_the_checkout(self, tmp_path: Path) -> None:
        checkout, work = tmp_path / 'checkout', tmp_path / 'work'
        (checkout / 'src').mkdir(parents=True)
        (work / 'src' / 'pkg').mkdir(parents=True)
        (checkout / 'src' / 'a.py').write_text('pinned', encoding='utf-8')
        (work / 'src' / 'a.py').write_text('pinned', encoding='utf-8')
        (work / 'src' / 'pkg' / '_version.py').write_text("version = '1'", encoding='utf-8')

        score.copy_generated_files_to_checkout(work, checkout)

        assert (checkout / 'src' / 'pkg' / '_version.py').read_text(encoding='utf-8') == "version = '1'"

    @posix_only
    def it_does_not_copy_a_symlink_out_of_the_work_tree(self, tmp_path: Path) -> None:
        checkout, work = tmp_path / 'checkout', tmp_path / 'work'
        checkout.mkdir()
        work.mkdir()
        (tmp_path / 'secret.txt').write_text('outside', encoding='utf-8')
        (work / 'link.txt').symlink_to(tmp_path / 'secret.txt')

        score.copy_generated_files_to_checkout(work, checkout)

        assert not (checkout / 'link.txt').exists()

    def it_leaves_no_truncated_file_when_the_copy_is_killed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        checkout, work = tmp_path / 'checkout', tmp_path / 'work'
        checkout.mkdir()
        work.mkdir()
        (work / '_version.py').write_text("version = '1'", encoding='utf-8')

        def killed_halfway(_source: Path, destination: Path) -> None:
            Path(destination).write_text('vers', encoding='utf-8')
            raise KeyboardInterrupt

        monkeypatch.setattr(shutil, 'copy2', killed_halfway)
        with pytest.raises(KeyboardInterrupt):
            score.copy_generated_files_to_checkout(work, checkout)

        assert not (checkout / '_version.py').exists()

    def it_leaves_files_the_checkout_already_has_as_pinned(self, tmp_path: Path) -> None:
        checkout, work = tmp_path / 'checkout', tmp_path / 'work'
        checkout.mkdir()
        work.mkdir()
        (checkout / 'a.py').write_text('pinned', encoding='utf-8')
        (work / 'a.py').write_text('edited', encoding='utf-8')

        score.copy_generated_files_to_checkout(work, checkout)

        assert (checkout / 'a.py').read_text(encoding='utf-8') == 'pinned'

    def it_does_not_keep_bytecode_caches(self, tmp_path: Path) -> None:
        checkout, work = tmp_path / 'checkout', tmp_path / 'work'
        checkout.mkdir()
        (work / '__pycache__').mkdir(parents=True)
        (work / '__pycache__' / 'a.pyc').write_bytes(b'x')

        score.copy_generated_files_to_checkout(work, checkout)

        assert not (checkout / '__pycache__').exists()

    def it_installs_with_the_pinned_version_and_keeps_what_the_install_generated(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_GREMLINS_SCORER_CACHE', str(tmp_path))
        monkeypatch.setenv('SCORER_PROBE', 'inherited')
        checkout = tmp_path / 'checkouts' / 'proj-c'
        checkout.mkdir(parents=True)
        installs: list[dict[str, str]] = []

        def fake_run(command: list[str], _cwd: Path | None = None, env: dict[str, str] | None = None) -> str:
            if 'install' in command:
                installs.append(env or {})
                work = Path(command[command.index('-e') + 1])
                (work / '_version.py').write_text("version = '1'", encoding='utf-8')
            elif 'venv' in command:
                Path(command[-1]).mkdir(parents=True)
            return ''

        monkeypatch.setattr(score, '_run', fake_run)
        monkeypatch.setattr(score, 'ensure_checkout', lambda *_a: checkout)

        score.ensure_environment('proj', _project(), 'a' * 40, '3.13')

        assert installs[0]['SETUPTOOLS_SCM_PRETEND_VERSION'] == '1'
        assert installs[0]['SCORER_PROBE'] == 'inherited'
        assert (checkout / '_version.py').is_file()

    def it_hands_the_given_environment_to_the_command_it_runs(self) -> None:
        command = [sys.executable, '-c', 'import os; print(os.environ["SCORER_PROBE"])']

        assert score._run(command, env={**os.environ, 'SCORER_PROBE': 'seen'}) == 'seen\n'

    def it_restores_the_generated_files_after_the_checkout_is_deleted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_GREMLINS_SCORER_CACHE', str(tmp_path))
        installs: list[Path] = []

        def fake_run(command: list[str], _cwd: Path | None = None, **_options: object) -> str:
            if 'clone' in command:
                (Path(command[-1]) / '.git').mkdir(parents=True)
            elif 'install' in command:
                work = Path(command[command.index('-e') + 1])
                (work / '_version.py').write_text("version = '1'", encoding='utf-8')
                installs.append(work)
            elif 'venv' in command:
                Path(command[-1]).mkdir(parents=True)
            return 'c\n'

        monkeypatch.setattr(score, '_run', fake_run)
        checkout = tmp_path / 'checkouts' / 'proj-c'
        score.ensure_environment('proj', _project(), 'a' * 40, '3.13')
        shutil.rmtree(checkout)

        score.ensure_environment('proj', _project(), 'a' * 40, '3.13')
        score.ensure_environment('proj', _project(), 'a' * 40, '3.13')

        assert len(installs) == 2
        assert (checkout / '_version.py').read_text(encoding='utf-8') == "version = '1'"


@pytest.mark.medium
class DescribeLoadReferences:
    def it_accepts_every_checked_in_reference_against_the_checked_in_manifest(self) -> None:
        corpus = score.load_corpus()

        references = score.load_references(list(corpus))

        assert references.keys() == corpus.keys()

    def it_finds_an_environment_in_every_checked_in_reference(self) -> None:
        environments = score.reference_environments(list(score.load_corpus()), score.REFERENCE_DIR)

        assert [name for name, environment in environments.items() if environment is None] == []

    def it_refuses_a_reference_made_for_another_edit(self, tmp_path: Path) -> None:
        other_edit = dataclasses.replace(_project(), edit=Edit('a.py', 'x', 'z', 'fixture edit'))

        with pytest.raises(score.ScorerError, match='was made for another edit than the manifest pins'):
            score.load_references(['proj'], _reference_dir(tmp_path), {'proj': other_edit})


def _write_report(work: Path) -> None:
    """Write a report with two gremlins where a real pytest-gremlins run in ``work`` would."""
    gremlin = {'file_path': f'{work.as_posix()}/a.py', 'operator': 'comparison', 'description': '<', 'status': 'zapped'}
    report = work / score.REPORT_PATH
    report.parent.mkdir(parents=True, exist_ok=True)
    results = [
        {**gremlin, 'line_number': 1, 'gremlin_id': 'a_g001'},
        {**gremlin, 'line_number': 2, 'gremlin_id': 'a_g002'},
    ]
    report.write_text(json.dumps({'results': results}), encoding='utf-8')


def _fake_gremlins_run(monkeypatch: pytest.MonkeyPatch, work: Path, *, stdout: bytes) -> None:
    def fake_run_bounded(_command: list[str], **_rest: object) -> SimpleNamespace:
        _write_report(work)
        return SimpleNamespace(returncode=0, stdout=stdout, stderr=b'')

    monkeypatch.setattr(score.process_tree, 'run_bounded', fake_run_bounded)


@pytest.mark.medium
class DescribeProjectEnvironment:
    def it_adds_the_manifest_env_table_to_the_base_environment(self) -> None:
        project = _project({'PYTEST_ADDOPTS': '--hypothesis-seed=0'})

        environment = score.project_environment(project, {'PATH': '/bin'})

        assert environment == {'PATH': '/bin', 'PYTEST_ADDOPTS': '--hypothesis-seed=0'}

    def it_lets_the_manifest_override_an_inherited_variable(self) -> None:
        environment = score.project_environment(_project({'A': 'new'}), {'A': 'old'})

        assert environment['A'] == 'new'

    def it_leaves_the_environment_alone_when_the_project_has_no_env_table(self) -> None:
        assert score.project_environment(_project(), {'PATH': '/bin'}) == {'PATH': '/bin'}

    @pytest.mark.parametrize(
        'name',
        [
            'PYTEST_ADDOPTS',
            'PYTEST_PLUGINS',
            'COVERAGE_PROCESS_START',
            'PYTHONPATH',
            'PYTHONDONTWRITEBYTECODE',
            'PYTHONPYCACHEPREFIX',
            'PYTHONTRACEMALLOC',
            'PYTHONPROFILEIMPORTTIME',
            'ACTIVE_GREMLIN',
            'GREMLIN_ROOTDIR',
        ],
    )
    def it_drops_inherited_variables_that_change_a_run(self, name: str) -> None:
        environment = score.project_environment(_project(), {name: 'inherited', 'PATH': '/bin'})

        assert environment == {'PATH': '/bin'}

    def it_lets_the_manifest_set_an_interpreter_variable_on_purpose(self) -> None:
        environment = score.project_environment(_project({'PYTHONHASHSEED': '0'}), {'PYTHONHASHSEED': 'random'})

        assert environment['PYTHONHASHSEED'] == '0'

    def it_lets_the_manifest_set_a_dropped_variable_on_purpose(self) -> None:
        environment = score.project_environment(
            _project({'PYTEST_ADDOPTS': '--hypothesis-seed=0'}), {'PYTEST_ADDOPTS': '-k nothing'}
        )

        assert environment['PYTEST_ADDOPTS'] == '--hypothesis-seed=0'


@posix_only
@pytest.mark.medium
class DescribeRunGremlins:
    def it_refuses_a_cached_run_whose_output_has_no_cache_line(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def fake_run_bounded(_command: list[str], **_rest: object) -> SimpleNamespace:
            report = tmp_path / score.REPORT_PATH
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps({'results': []}), encoding='utf-8')
            return SimpleNamespace(returncode=0, stdout=b'no cache line here', stderr=b'')

        monkeypatch.setattr(score.process_tree, 'run_bounded', fake_run_bounded)

        with pytest.raises(score.ScorerError, match='no "Cache:" line'):
            score.run_gremlins(Path('python'), tmp_path, _project(), ['--gremlin-cache'])

    def it_counts_every_gremlin_as_tested_for_an_uncached_run(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_gremlins_run(monkeypatch, tmp_path, stdout=b'')

        run = score.run_gremlins(Path('python'), tmp_path, _project(), [])

        assert (run.gremlins_tested, run.cache_hits) == (2, 0)

    def it_reads_the_hits_and_the_misses_from_the_cache_line(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_gremlins_run(monkeypatch, tmp_path, stdout=b'2 gremlins\nCache: 5 hits, 7 misses\n')

        run = score.run_gremlins(Path('python'), tmp_path, _project(), ['--gremlin-cache'])

        assert (run.cache_hits, run.gremlins_tested) == (5, 7)

    def it_refuses_to_score_the_report_an_earlier_run_left_behind(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_report(tmp_path)

        def crash(_command: list[str], **_rest: object) -> SimpleNamespace:
            return SimpleNamespace(returncode=3, stdout=b'boom', stderr=b'')

        monkeypatch.setattr(score.process_tree, 'run_bounded', crash)

        with pytest.raises(score.ScorerError, match=r'wrote no report \(exit 3\)'):
            score.run_gremlins(Path('python'), tmp_path, _project(), [])

    def it_reaches_the_gremlins_subprocess(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        seen: dict[str, object] = {}

        def fake_run_bounded(_command: list[str], *, env: dict[str, str], **_rest: object) -> SimpleNamespace:
            seen.update(env)
            report = tmp_path / score.REPORT_PATH
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text(json.dumps({'results': []}), encoding='utf-8')
            return SimpleNamespace(returncode=0, stdout=b'')

        monkeypatch.setattr(score.process_tree, 'run_bounded', fake_run_bounded)

        score.run_gremlins(Path('python'), tmp_path, _project({'MARK': 'seen'}), [])

        assert seen['MARK'] == 'seen'


@posix_only
@pytest.mark.medium
class DescribeRunGremlinsTimeout:
    """A run that outlasts its limit, or is interrupted, must not leave its process tree running."""

    @staticmethod
    def _tree_script(tmp_path: Path) -> tuple[Path, Path]:
        pidfile = tmp_path / 'grandchild.pid'
        fake = tmp_path / 'python'
        fake.write_text(f'#!/bin/sh\nsleep 60 &\necho $! > {pidfile}\nsleep 60\n', encoding='utf-8')
        fake.chmod(0o755)
        return fake, pidfile

    @staticmethod
    def _wait_until(condition: Callable[[], bool], seconds: float = 10.0) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():
                return True
            time.sleep(0.02)
        return condition()

    @staticmethod
    def _grandchild_pid(pidfile: Path) -> int | None:
        text = pidfile.read_text(encoding='utf-8') if pidfile.is_file() else ''
        return int(text) if text.endswith('\n') else None

    def _alive(self, pidfile: Path) -> bool:
        pid = self._grandchild_pid(pidfile)
        assert pid is not None
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        return True

    def _assert_tree_ends(self, pidfile: Path) -> None:
        pid = self._grandchild_pid(pidfile)
        try:
            assert self._wait_until(lambda: not self._alive(pidfile))
        finally:
            if pid is not None:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)

    def _interrupt_once_started(self, pidfile: Path) -> threading.Thread:
        def interrupt() -> None:
            if self._wait_until(lambda: self._grandchild_pid(pidfile) is not None):
                os.kill(os.getpid(), signal.SIGINT)

        thread = threading.Thread(target=interrupt)
        thread.start()
        return thread

    def it_ends_the_whole_process_tree_on_a_timeout(self, tmp_path: Path) -> None:
        fake, pidfile = self._tree_script(tmp_path)

        with pytest.raises(score.ScorerError, match='exceeded'):
            score.run_gremlins(fake, tmp_path, dataclasses.replace(_project(), timeout_seconds=1), [])

        self._assert_tree_ends(pidfile)

    def it_ends_the_whole_process_tree_when_the_run_is_interrupted(self, tmp_path: Path) -> None:
        fake, pidfile = self._tree_script(tmp_path)
        interrupter = self._interrupt_once_started(pidfile)

        try:
            with pytest.raises(KeyboardInterrupt):
                score.run_gremlins(fake, tmp_path, dataclasses.replace(_project(), timeout_seconds=30), [])
        finally:
            interrupter.join()

        self._assert_tree_ends(pidfile)


@posix_only
@pytest.mark.medium
class DescribeFailureMessages:
    """A failure names the project it happened in and shows what the child process printed on both streams."""

    @staticmethod
    def _failing_python(tmp_path: Path, last_line: str) -> Path:
        fake = tmp_path / 'python'
        fake.write_text(f'#!/bin/sh\necho from-stdout\necho from-stderr >&2\n{last_line}\n', encoding='utf-8')
        fake.chmod(0o755)
        return fake

    @pytest.mark.parametrize(
        ('last_line', 'reason'), [('exit 3', r'wrote no report \(exit 3\)'), ('sleep 60', 'exceeded 1s')]
    )
    def it_shows_the_work_tree_and_both_streams_of_a_failed_run(
        self, tmp_path: Path, last_line: str, reason: str
    ) -> None:
        fake = self._failing_python(tmp_path, last_line)

        with pytest.raises(score.ScorerError, match=reason) as caught:
            score.run_gremlins(fake, tmp_path, _project(), [])

        assert str(tmp_path) in str(caught.value)
        assert 'stdout:\nfrom-stdout' in str(caught.value)
        assert 'stderr:\nfrom-stderr' in str(caught.value)

    def it_names_the_file_a_manifest_edit_does_not_apply_to(self, tmp_path: Path) -> None:
        (tmp_path / 'a.py').write_text('nothing to replace', encoding='utf-8')

        with pytest.raises(EditError, match=r'a\.py: the edit text was not found'):
            score.apply_manifest_edit(tmp_path, _project())


@posix_only
@pytest.mark.medium
class DescribeUnexpectedFailures:
    def _main_with_handler_raising(self, monkeypatch: pytest.MonkeyPatch, error: BaseException, tmp_path: Path) -> int:
        def fail(_args: object) -> int:
            raise error

        monkeypatch.setattr(score, '_prepare_command', fail)
        return score.main(['prepare', '--ref', 'HEAD', '--corpus', str(_corpus(tmp_path))])

    def it_exits_two_with_a_message_when_the_filesystem_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = self._main_with_handler_raising(monkeypatch, FileNotFoundError(2, 'No such file', 'checkout'), tmp_path)

        assert code == score.EXIT_CANNOT_RUN
        assert capsys.readouterr().err.strip() == "score.py: [Errno 2] No such file: 'checkout'"

    def it_exits_130_with_a_one_line_message_on_ctrl_c(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = self._main_with_handler_raising(monkeypatch, KeyboardInterrupt(), tmp_path)

        assert code == score.EXIT_INTERRUPTED == 130
        assert capsys.readouterr().err.strip() == 'score.py: interrupted'


_HOLD_LOCK = (
    'import sys, time\n'
    'from benchmarks import score\n'
    'from benchmarks.score_files import Edit, Project\n'
    "project = Project(url='u', tag='v1', commit='c', requirements=(), gremlin_targets='t', pytest_args=(),\n"
    "                  timeout_seconds=1, env={}, edit=Edit('a.py', 'x', 'y', 'd'), holdout=False)\n"
    "with score.exclusive_use('proj', project, 'f' * 40, '3.13'):\n"
    "    print('held', flush=True)\n"
    '    time.sleep(60)\n'
)


def _lock() -> contextlib.AbstractContextManager[None]:
    return score.exclusive_use('proj', _project(), 'f' * 40, '3.13')


def _hold_lock_in_another_process(tmp_path: Path) -> subprocess.Popen[str]:
    """Start a real second process that takes the lock and holds it; return once it says it has it."""
    environment = {**os.environ, 'PYTEST_GREMLINS_SCORER_CACHE': str(tmp_path / 'scorer-cache'), 'PYTHONPATH': _REPO}
    holder = subprocess.Popen(
        [sys.executable, '-c', _HOLD_LOCK], env=environment, stdout=subprocess.PIPE, text=True, cwd=_REPO
    )
    assert holder.stdout is not None
    assert holder.stdout.readline().strip() == 'held'
    return holder


def _kill(holder: subprocess.Popen[str]) -> None:
    holder.kill()
    holder.wait()
    if holder.stdout is not None:
        holder.stdout.close()


@posix_only
@pytest.mark.medium
class DescribeExclusiveUse:
    def it_refuses_a_second_holder_at_once_and_names_the_lock(self) -> None:
        with (
            score.exclusive_use('proj', _project(), 'f' * 40, '3.13'),
            pytest.raises(score.ScorerError, match=r'another scorer holds .*\.lock'),
            score.exclusive_use('proj', _project(), 'f' * 40, '3.13'),
        ):
            pass

    def it_can_be_taken_again_once_released(self) -> None:
        with score.exclusive_use('proj', _project(), 'f' * 40, '3.13'):
            pass

        with score.exclusive_use('proj', _project(), 'f' * 40, '3.13'):
            pass

    def it_does_not_block_another_environment(self) -> None:
        with (
            score.exclusive_use('proj', _project(), 'f' * 40, '3.13'),
            score.exclusive_use('proj', _project(), 'e' * 40, '3.13'),
        ):
            pass

    @pytest.mark.parametrize('command', ['prepare', 'run', 'regenerate'])
    def it_makes_every_command_that_uses_a_work_tree_exit_two_while_another_scorer_holds_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: str
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        argv = [
            command,
            '--ref',
            'HEAD',
            '--corpus',
            str(_corpus(tmp_path)),
            '--reference-dir',
            str(_reference_dir(tmp_path)),
        ]

        with score.exclusive_use('proj', _project(), 'f' * 40, '3.13'):
            code = score.main(argv)

        assert code == score.EXIT_CANNOT_RUN
        assert 'another scorer holds' in capsys.readouterr().err

    def it_refuses_while_another_process_holds_the_lock(self, tmp_path: Path) -> None:
        holder = _hold_lock_in_another_process(tmp_path)
        try:
            with pytest.raises(score.ScorerError, match='another scorer holds'), _lock():
                pass
        finally:
            _kill(holder)

    def it_is_free_again_after_the_holder_is_killed(self, tmp_path: Path) -> None:
        holder = _hold_lock_in_another_process(tmp_path)
        _kill(holder)

        with _lock():
            pass


TRUNCATED = '{"project": "proj", "tag": "v1"'
EMPTY_SCENARIO = {'verdicts': {}, 'unstable': []}
EMPTY_REFERENCE = json.dumps(
    {
        'schema': 1,
        'project': 'proj',
        'tag': 'v1',
        'edit': EDIT,
        'scenarios': {'cold': EMPTY_SCENARIO, 'edit_loop': EMPTY_SCENARIO},
    }
)


def _reference_with(tmp_path: Path, text: str) -> Path:
    directory = tmp_path / 'reference'
    directory.mkdir()
    (directory / 'proj.json').write_text(text, encoding='utf-8')
    return directory


@posix_only
@pytest.mark.medium
class DescribeRegenerateOverAnUnreadableReference:
    @pytest.mark.parametrize('existing', [TRUNCATED, EMPTY_REFERENCE], ids=['truncated', 'no-gremlins'])
    def it_refuses_without_force_before_any_run_starts(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        existing: str,
    ) -> None:
        runs = _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        directory = _reference_with(tmp_path, existing)

        code = score.main(['regenerate', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(directory)])

        assert code == score.EXIT_CANNOT_RUN
        assert runs.calls == 0
        assert '--force' in capsys.readouterr().err
        assert (directory / 'proj.json').read_text(encoding='utf-8') == existing

    @pytest.mark.parametrize('existing', [TRUNCATED, EMPTY_REFERENCE], ids=['truncated', 'no-gremlins'])
    def it_replaces_it_with_force_and_says_no_differences_could_be_listed(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        existing: str,
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        directory = _reference_with(tmp_path, existing)

        code = score.main(
            ['regenerate', '--force', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(directory)]
        )

        written = json.loads((directory / 'proj.json').read_text(encoding='utf-8'))
        assert code == 0
        assert written['scenarios']['cold']['verdicts'] == VERDICTS
        assert 'the old reference was unreadable, so no differences could be listed' in capsys.readouterr().out


@pytest.mark.medium
class DescribeAtomicWrites:
    @pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no POSIX mode bits')
    def it_gives_the_file_the_mode_the_umask_allows(self, tmp_path: Path) -> None:
        target = tmp_path / 'cachetools.json'
        umask = os.umask(0o022)
        os.umask(umask)

        score.write_atomically(target, '{}')

        assert target.stat().st_mode & 0o777 == 0o666 & ~umask

    def it_removes_its_temporary_file_when_the_flush_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        real_fdopen = os.fdopen

        class FullDisk:
            def __init__(self, descriptor: int) -> None:
                self.handle = real_fdopen(descriptor, 'w', encoding='utf-8')

            def __enter__(self) -> FullDisk:
                return self

            def __exit__(self, *_exc: object) -> None:
                self.handle.close()

            def write(self, text: str) -> int:
                return self.handle.write(text)

            def flush(self) -> None:
                raise OSError('disk full')

        monkeypatch.setattr(score.os, 'fdopen', lambda descriptor, *_a, **_k: FullDisk(descriptor))

        with pytest.raises(OSError, match='disk full'):
            score.write_atomically(tmp_path / 'out.json', '{}')

        assert list(tmp_path.iterdir()) == []

    def it_removes_its_temporary_file_when_writing_the_text_fails(self, tmp_path: Path) -> None:
        target = tmp_path / 'out.json'

        with pytest.raises(UnicodeEncodeError):
            score.write_atomically(target, '\ud800 cannot be encoded as utf-8')

        assert list(tmp_path.iterdir()) == []

    @posix_only
    def it_leaves_the_old_reference_whole_when_the_replace_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        directory = _reference_dir(tmp_path)
        before = (directory / 'proj.json').read_text(encoding='utf-8')

        def fail(_source: object, _target: object) -> None:
            raise OSError('disk full')

        monkeypatch.setattr(score.os, 'replace', fail)
        code = score.main(
            ['regenerate', '--force', '--corpus', str(_corpus(tmp_path)), '--reference-dir', str(directory)]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert (directory / 'proj.json').read_text(encoding='utf-8') == before
        assert [path.name for path in directory.iterdir()] == ['proj.json']

    @posix_only
    def it_leaves_no_partial_score_file_when_the_replace_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeRuns(monkeypatch, tmp_path, VERDICTS)
        out = tmp_path / 'results' / 'out.json'

        def fail(_source: object, _target: object) -> None:
            raise OSError('disk full')

        monkeypatch.setattr(score.os, 'replace', fail)
        code = score.main(
            [
                'run',
                '--ref',
                'HEAD',
                '--repeats',
                '1',
                '--out',
                str(out),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert list(out.parent.iterdir()) == []


@pytest.mark.medium
class DescribeWindowsSupport:
    @pytest.mark.parametrize('command', ['run', 'prepare', 'regenerate'])
    def it_refuses_the_commands_that_need_posix_on_windows(
        self, command: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setattr(score.sys, 'platform', 'win32')

        code = score.main([command, '--ref', 'HEAD', '--corpus', str(_corpus(tmp_path))])

        assert code == score.EXIT_CANNOT_RUN
        assert 'POSIX' in capsys.readouterr().err

    def it_still_compares_score_files_on_windows(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(score.sys, 'platform', 'win32')
        baseline = _result(tmp_path / 'a.json')
        candidate = _result(tmp_path / 'b.json')

        code = score.main(
            [
                'compare',
                str(baseline),
                str(candidate),
                '--corpus',
                str(_corpus(tmp_path)),
                '--reference-dir',
                str(_reference_dir(tmp_path)),
            ]
        )

        assert code == 0


@pytest.mark.medium
class DescribeUnreadableInput:
    def it_exits_two_and_names_a_score_file_that_is_not_utf8(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        broken = tmp_path / 'a.json'
        broken.write_bytes(b'{"x": "\xff\xfe"}')

        code = score.main(['compare', str(broken), str(broken), '--corpus', str(_corpus(tmp_path))])

        assert code == score.EXIT_CANNOT_RUN
        assert f'{broken} is not UTF-8' in capsys.readouterr().err

    def it_exits_two_and_names_a_corpus_that_is_not_utf8(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        corpus = tmp_path / 'corpus.toml'
        corpus.write_bytes(b'\xff\xfe')

        code = score.main(
            ['compare', str(_result(tmp_path / 'a.json')), str(_result(tmp_path / 'b.json')), '--corpus', str(corpus)]
        )

        assert code == score.EXIT_CANNOT_RUN
        assert f'{corpus} is not UTF-8' in capsys.readouterr().err


@posix_only
@pytest.mark.medium
class DescribeMalformedGremlinsReport:
    @pytest.mark.parametrize(
        'report',
        [{}, {'results': [{'file_path': '/elsewhere/a.py'}]}, {'results': [{'file_path': '@WORK@/a.py'}]}],
        ids=['no-results', 'outside-work-tree', 'missing-field'],
    )
    def it_raises_a_scorer_error_naming_the_report(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, report: dict[str, object]
    ) -> None:
        def write(_command: list[str], **_rest: object) -> SimpleNamespace:
            target = tmp_path / score.REPORT_PATH
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(report).replace('@WORK@', tmp_path.as_posix()), encoding='utf-8')
            return SimpleNamespace(returncode=0, stdout=b'', stderr=b'')

        monkeypatch.setattr(score.process_tree, 'run_bounded', write)

        with pytest.raises(score.ScorerError, match='is not a pytest-gremlins report') as caught:
            score.run_gremlins(Path('python'), tmp_path, _project(), [])

        assert str(tmp_path / score.REPORT_PATH) in str(caught.value)


@posix_only
@pytest.mark.medium
class DescribeEnsureEnvironment:
    @staticmethod
    def _fake_build(monkeypatch: pytest.MonkeyPatch) -> tuple[list[list[str]], list[Path]]:
        commands: list[list[str]] = []
        materialized: list[Path] = []

        def run(command: list[str], _cwd: Path | None = None, **_options: object) -> str:
            commands.append(list(command))
            if command[1] == 'venv':
                Path(command[-1]).mkdir(parents=True)
            return ''

        monkeypatch.setattr(score, '_run', run)
        monkeypatch.setattr(score, 'materialize', lambda _checkout, work: materialized.append(work))
        monkeypatch.setattr(score, 'ensure_checkout', lambda *_a, **_k: Path('checkout'))
        return commands, materialized

    @staticmethod
    def _venv() -> Path:
        tag = score.environment_tag('proj', _project(), 'f' * 40, '3.13')
        return score.cache_root() / 'venvs' / tag

    def it_reuses_a_ready_venv_without_building_anything(self, monkeypatch: pytest.MonkeyPatch) -> None:
        commands, materialized = self._fake_build(monkeypatch)
        venv = self._venv()
        venv.mkdir(parents=True)
        (venv / '.ready').write_text('f' * 40, encoding='utf-8')

        interpreter, _work = score.ensure_environment('proj', _project(), 'f' * 40, '3.13')

        assert interpreter == venv / 'bin' / 'python'
        assert (commands, materialized) == ([], [])

    def it_rebuilds_a_half_built_venv_and_marks_it_ready(self, monkeypatch: pytest.MonkeyPatch) -> None:
        commands, materialized = self._fake_build(monkeypatch)
        venv = self._venv()
        venv.mkdir(parents=True)
        (venv / 'left-by-a-killed-build').write_text('x', encoding='utf-8')

        _interpreter, work = score.ensure_environment('proj', _project(), 'f' * 40, '3.13')

        assert not (venv / 'left-by-a-killed-build').exists()
        assert [command[1] for command in commands] == ['venv', 'pip']
        assert materialized == [work]
        assert (venv / '.ready').read_text(encoding='utf-8') == 'f' * 40

    def _ready_venv(self, built_from_checkout: str | None) -> None:
        venv = self._venv()
        venv.mkdir(parents=True)
        (venv / '.ready').write_text('f' * 40, encoding='utf-8')
        if built_from_checkout is not None:
            (venv / '.checkout').write_text(built_from_checkout, encoding='utf-8')

    @staticmethod
    def _fetched_checkout(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, token: str | None) -> None:
        checkout = tmp_path / 'checkout'
        checkout.mkdir()
        if token is not None:
            (tmp_path / 'checkout.fetched').write_text(token, encoding='utf-8')
        monkeypatch.setattr(score, 'ensure_checkout', lambda *_a, **_k: checkout)

    def it_reuses_a_venv_built_from_the_checkout_that_is_still_there(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commands, _materialized = self._fake_build(monkeypatch)
        self._fetched_checkout(monkeypatch, tmp_path, 'one')
        self._ready_venv('one')

        score.ensure_environment('proj', _project(), 'f' * 40, '3.13')

        assert commands == []

    def it_rebuilds_a_ready_venv_when_its_checkout_was_fetched_again(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commands, materialized = self._fake_build(monkeypatch)
        self._fetched_checkout(monkeypatch, tmp_path, 'two')
        self._ready_venv('one')

        score.ensure_environment('proj', _project(), 'f' * 40, '3.13')

        assert [command[1] for command in commands] == ['venv', 'pip']
        assert len(materialized) == 1
        assert (self._venv() / '.checkout').read_text(encoding='utf-8') == 'two'

    def it_rebuilds_a_venv_that_predates_the_record_when_its_checkout_was_fetched_since(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commands, _materialized = self._fake_build(monkeypatch)
        self._fetched_checkout(monkeypatch, tmp_path, 'two')
        self._ready_venv(None)

        score.ensure_environment('proj', _project(), 'f' * 40, '3.13')

        assert [command[1] for command in commands] == ['venv', 'pip']

    def it_reuses_a_venv_and_a_checkout_that_both_predate_the_record(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        commands, _materialized = self._fake_build(monkeypatch)
        self._fetched_checkout(monkeypatch, tmp_path, None)
        self._ready_venv(None)

        score.ensure_environment('proj', _project(), 'f' * 40, '3.13')

        assert commands == []
