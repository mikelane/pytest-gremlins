"""Gremlin runs that overlap never share a pytest temporary folder (#1317).

Every test below waits, under a gremlin, until a run for another gremlin has started, so the overlap is certain
rather than left to timing. With a shared ``--basetemp`` the other run empties the folder in between, the test's own
file is gone, and a gremlin that no test can catch is reported as zapped.
"""

from __future__ import annotations

import multiprocessing
from pathlib import Path
import sys

import pytest

from tests.integration._helpers import verdicts

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_SOURCE = """
def bigger(a, b):
    if a > b:
        return a + 1
    return b - 1


def smaller(a, b):
    if a < b:
        return a * 2
    return b / 2
"""

# The barrier: under a gremlin, record this run, then wait (bounded) until a run for a different gremlin has
# recorded itself. That run has asked for tmp_path by then, so a shared basetemp has already been emptied.
_TESTS = """
import os
import pathlib
import time

import pytest

import calc

BARRIER = pathlib.Path(os.environ['GREMLIN_TEST_BARRIER'])
WAIT_SECONDS = 15


def wait_for_another_gremlin(tmp_path):
    gremlin = os.environ.get('ACTIVE_GREMLIN')
    if not gremlin:
        return
    (BARRIER / f'{gremlin}-{os.getpid()}').write_text(str(tmp_path))
    deadline = time.monotonic() + WAIT_SECONDS
    while time.monotonic() < deadline:
        if any(not path.name.startswith(f'{gremlin}-') for path in BARRIER.iterdir()):
            return
        time.sleep(0.02)
    pytest.fail('no run for another gremlin started, so nothing overlapped')


@pytest.mark.medium
@pytest.mark.parametrize('pair', [(1, 2), (2, 1), (3, 3)])
def test_calc(tmp_path, pair):
    own_file = tmp_path / 'own.txt'
    own_file.write_text('x')
    calc.bigger(*pair)
    calc.smaller(*pair)
    wait_for_another_gremlin(tmp_path)
    assert own_file.read_text() == 'x'
"""

_PATH_LENGTH_TEST = """
import os
import pathlib

import pytest

import calc


@pytest.mark.medium
def test_records_its_path_length(tmp_path):
    name = f'gremlin-{os.getpid()}' if os.environ.get('ACTIVE_GREMLIN') else 'unmutated'
    pathlib.Path(os.environ['GREMLIN_TEST_LENGTHS'], name).write_text(str(len(str(tmp_path))))
    calc.bigger(1, 2)
"""

_HANGING_SOURCE = """
def count_down(n):
    while n != 0:
        n = n - 1
    return n
"""

_HANGING_TESTS = """
import pytest

import hang


@pytest.mark.medium
def test_count_down(tmp_path):
    (tmp_path / 'f').write_text('x')
    assert hang.count_down(3) == 0
"""

# Started at import, so in the main session it runs before the mutation run makes its run root.
_FORKSERVER_PREAMBLE = """
import multiprocessing
import multiprocessing.forkserver

multiprocessing.set_start_method('forkserver', force=True)
multiprocessing.forkserver.ensure_running()
"""

_PLAIN_TESTS = """
import calc


def test_bigger() -> None:
    assert calc.bigger(3, 2) == 4
"""

_ARGS = ('--gremlins', '--gremlin-targets=calc.py', '--gremlin-operators=arithmetic', '-p', 'no:cacheprovider')
_PARALLEL = ('--gremlin-parallel', '--gremlin-workers=4')
_BATCH = ('--gremlin-batch', '--gremlin-batch-size=1', '--gremlin-workers=4')


def _project(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
    barrier = pytester.mkdir('barrier')
    monkeypatch.setenv('GREMLIN_TEST_BARRIER', str(barrier))
    pytester.makepyfile(calc=_SOURCE, test_calc=_TESTS)
    return barrier


def _run(pytester: pytest.Pytester, *args: str) -> pytest.RunResult:
    """Run pytest in a subprocess without the ``--basetemp`` that ``runpytest_subprocess`` adds."""
    return pytester.run(sys.executable, '-m', 'pytest', *_ARGS, *args)


def _recorded_tmp_paths(barrier: Path) -> list[Path]:
    return [Path(record.read_text()) for record in barrier.iterdir()]


@pytest.mark.medium
@pytest.mark.xdist_group(name='gremlin_run_temp_folders')
class DescribeOverlappingGremlinRuns:
    @pytest.mark.parametrize(
        ('ini', 'env_addopts', 'command_line', 'mode'),
        [
            ('[pytest]\naddopts = --basetemp=.tmp\n', '', (), _PARALLEL),
            ('[pytest]\n', '--basetemp=.tmp', (), _PARALLEL),
            ('[pytest]\n', '', ('--basetemp=.tmp',), _PARALLEL),
            ('[pytest]\naddopts = --basetemp=.tmp\n', '', (), _BATCH),
        ],
        ids=['addopts-parallel', 'env-parallel', 'cli-parallel', 'addopts-batch'],
    )
    def it_lets_every_gremlin_survive_when_basetemp_is_set(
        self,
        *,
        pytester_with_markers: pytest.Pytester,
        monkeypatch: pytest.MonkeyPatch,
        ini: str,
        env_addopts: str,
        command_line: tuple[str, ...],
        mode: tuple[str, ...],
    ) -> None:
        barrier = _project(pytester_with_markers, monkeypatch)
        pytester_with_markers.makefile('.ini', pytest=ini)
        monkeypatch.setenv('PYTEST_ADDOPTS', env_addopts)
        basetemp = pytester_with_markers.path / '.tmp'

        result = _run(pytester_with_markers, *mode, *command_line)

        counts = verdicts(result.stdout.str())
        not_survived = (counts['Zapped'], counts['Error'], counts['Timeout'])
        assert (not_survived, counts['Survived'] > 0) == ((0, 0, 0), True), result.stdout.str()
        assert {path.is_relative_to(basetemp) for path in _recorded_tmp_paths(barrier)} == {True}
        assert list(basetemp.glob('pg*')) == []

    @pytest.mark.skipif(
        'forkserver' not in multiprocessing.get_all_start_methods(), reason='needs the forkserver start method'
    )
    @pytest.mark.parametrize('mode', [_PARALLEL, _BATCH], ids=['parallel', 'batch'])
    def it_lets_every_gremlin_survive_when_a_forkserver_was_started_before_the_run(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, mode: tuple[str, ...]
    ) -> None:
        # A forkserver keeps the environment it started with, so its workers see nothing the plugin sets later.
        barrier = _project(pytester_with_markers, monkeypatch)
        pytester_with_markers.makepyfile(test_calc=_FORKSERVER_PREAMBLE + _TESTS)
        pytester_with_markers.makefile('.ini', pytest='[pytest]\naddopts = --basetemp=.tmp\n')
        monkeypatch.delenv('PYTEST_ADDOPTS', raising=False)
        basetemp = pytester_with_markers.path / '.tmp'

        result = _run(pytester_with_markers, *mode)

        counts = verdicts(result.stdout.str())
        not_survived = (counts['Zapped'], counts['Error'], counts['Timeout'])
        assert (not_survived, counts['Survived'] > 0) == ((0, 0, 0), True), result.stdout.str()
        assert {path.is_relative_to(basetemp) for path in _recorded_tmp_paths(barrier)} == {True}
        assert list(basetemp.glob('pg*')) == []

    def it_gives_each_run_its_own_base_folder_outside_the_shared_pytest_folder(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        barrier = _project(pytester_with_markers, monkeypatch)
        temproot = pytester_with_markers.mkdir('temproot')
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(temproot))
        monkeypatch.delenv('PYTEST_ADDOPTS', raising=False)

        result = _run(pytester_with_markers, *_PARALLEL)

        recorded = _recorded_tmp_paths(barrier)
        counts = verdicts(result.stdout.str())
        assert (counts['Zapped'], counts['Error'], counts['Timeout']) == (0, 0, 0), result.stdout.str()
        # A finished run's number is reused, so only the runs that overlapped must differ.
        assert len({path.parent for path in recorded}) > 1
        assert {path.relative_to(temproot).parts[0].startswith('pytest-of-') for path in recorded} == {False}
        assert list(temproot.glob('pg*')) == []

    def it_runs_gremlins_unchanged_when_the_tmpdir_plugin_is_disabled(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
        monkeypatch.delenv('PYTEST_ADDOPTS', raising=False)
        pytester_with_markers.makefile('.ini', pytest='[pytest]\naddopts = -p no:tmpdir\n')
        pytester_with_markers.makepyfile(
            calc=_SOURCE, test_calc='import calc\n\n\ndef test_bigger():\n    assert calc.bigger(1, 2) == 1\n'
        )

        result = _run(pytester_with_markers, *_PARALLEL)

        counts = verdicts(result.stdout.str())
        assert (counts['Error'], counts['Zapped'] > 0) == (0, True), result.stdout.str()

    def it_keeps_tmp_path_no_longer_than_in_the_unmutated_run_for_socket_paths(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
        monkeypatch.delenv('PYTEST_ADDOPTS', raising=False)
        monkeypatch.delenv('PYTEST_DEBUG_TEMPROOT', raising=False)
        lengths = pytester_with_markers.mkdir('lengths')
        monkeypatch.setenv('GREMLIN_TEST_LENGTHS', str(lengths))
        pytester_with_markers.makepyfile(calc=_SOURCE, test_calc=_PATH_LENGTH_TEST)

        result = _run(pytester_with_markers, *_PARALLEL)

        baseline = int((lengths / 'unmutated').read_text())
        gremlin_lengths = [int(path.read_text()) for path in lengths.glob('gremlin-*')]
        assert verdicts(result.stdout.str())['Error'] == 0, result.stdout.str()
        assert max(gremlin_lengths) <= baseline

    def it_leaves_no_run_folders_behind_after_timed_out_gremlins(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
        monkeypatch.delenv('PYTEST_ADDOPTS', raising=False)
        temproot = pytester_with_markers.mkdir('temproot')
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(temproot))
        pytester_with_markers.makepyfile(hang=_HANGING_SOURCE, test_hang=_HANGING_TESTS)

        result = pytester_with_markers.run(
            sys.executable,
            '-m',
            'pytest',
            '--gremlins',
            '--gremlin-targets=hang.py',
            # A timeout counts as a kill only if the unmutated tests finish in half of it. Slow Windows runners need
            # more than 1 s just to start pytest.
            '--gremlin-mutant-timeout=15',
            *_PARALLEL,
        )

        assert verdicts(result.stdout.str())['Timeout'] > 0, result.stdout.str()
        assert list(temproot.glob('pg*')) == []


@pytest.mark.medium
class DescribeAnUnusableRunRootFolder:
    def it_ends_the_run_with_a_message_naming_the_setting_and_the_path(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
        pytester_with_markers.makepyfile(calc=_SOURCE, test_calc=_PLAIN_TESTS)
        temproot = pytester_with_markers.path / 'a-file'
        temproot.write_text('')
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(temproot))

        result = _run(pytester_with_markers)

        output = result.stdout.str() + result.stderr.str()
        assert result.ret == pytest.ExitCode.USAGE_ERROR, output
        assert ('PYTEST_DEBUG_TEMPROOT' in output, str(temproot) in output, 'Traceback' in output) == (
            True,
            True,
            False,
        )
