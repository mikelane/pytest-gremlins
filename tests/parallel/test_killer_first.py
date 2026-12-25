"""Killer first (#1109 spike, experiment 7): an edited run tries a gremlin's last killing test before its suite."""

from __future__ import annotations

from concurrent.futures import wait
import os
from pathlib import Path
import sys

import pytest

from pytest_gremlins.parallel import (
    entry_recording,
    fork_server,
)
from pytest_gremlins.parallel.entry_recording import (
    ENTRY_RECORD_DIR_ENV_VAR,
    ENTRY_RECORDER_PLUGIN_MODULE,
)
from pytest_gremlins.parallel.first_failure import RECORDER_PLUGIN_MODULE
from pytest_gremlins.parallel.killer_controls import run_killer_controls
from pytest_gremlins.parallel.killer_first import RUN_ONLY_ENV_VAR
from pytest_gremlins.parallel.pool import (
    WorkerPool,
    WorkerResult,
    _run_gremlin_test,
)
from pytest_gremlins.reporting.results import GremlinResultStatus
from tests.parallel.watchdog_workers import run_restarting

WATCHDOG_TIMEOUT_SECONDS = 2
WATCHDOG_GRACE_SECONDS = 0.5

SUITE = """
def test_passes():
    pass


def test_fails():
    assert False


def test_fails_later():
    assert False
"""


@pytest.mark.medium
class DescribeTheRunOnlyChild:
    def it_collects_the_whole_selection_and_runs_only_the_named_test(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(RUN_ONLY_ENV_VAR, 'test_suite.py::test_fails_later')
        pytester_with_markers.makepyfile(test_suite=SUITE)

        reprec = pytester_with_markers.inline_run('-p', RECORDER_PLUGIN_MODULE, '-p', 'no:randomly')

        failed = [report.nodeid for report in reprec.getfailures()]
        deselected = len(reprec.getcalls('pytest_deselected')[0].items)
        assert (failed, deselected) == (['test_suite.py::test_fails_later'], 2)

    def it_runs_nothing_when_the_named_test_is_not_collected(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(RUN_ONLY_ENV_VAR, 'test_suite.py::test_gone')
        pytester_with_markers.makepyfile(test_suite=SUITE)

        reprec = pytester_with_markers.inline_run('-p', RECORDER_PLUGIN_MODULE, '-p', 'no:randomly')

        assert reprec.ret == pytest.ExitCode.NO_TESTS_COLLECTED

    def it_hides_the_named_test_from_pytest_sessions_the_tests_start(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(RUN_ONLY_ENV_VAR, 'test_suite.py::test_fails')

        pytester_with_markers.parseconfigure('-p', RECORDER_PLUGIN_MODULE)

        is_named_test_visible = RUN_ONLY_ENV_VAR in os.environ
        assert not is_named_test_visible

    def it_writes_no_entry_recording(self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
        pytester.makepyfile(test_sample='def test_used():\n    pass\n')
        record_dir = pytester.path / 'records'
        record_dir.mkdir()
        monkeypatch.setenv(ENTRY_RECORD_DIR_ENV_VAR, str(record_dir))
        monkeypatch.setenv('ACTIVE_GREMLIN', 'sample_g001')
        monkeypatch.setenv('GREMLIN_ROOTDIR', str(pytester.path))
        monkeypatch.setenv(RUN_ONLY_ENV_VAR, 'test_sample.py::test_used')

        pytester.runpytest_subprocess(
            '-p', RECORDER_PLUGIN_MODULE, '-p', ENTRY_RECORDER_PLUGIN_MODULE, '-p', 'no:cacheprovider'
        )

        assert list(record_dir.iterdir()) == []

    def it_shares_the_variable_name_with_the_entry_recorder(self) -> None:
        assert entry_recording._KILLER_FIRST_RUN_ONLY_ENV_VAR == RUN_ONLY_ENV_VAR


@pytest.mark.small
class DescribeTheForkServer:
    def it_lets_the_named_test_differ_between_a_template_and_its_gremlins(self) -> None:
        assert RUN_ONLY_ENV_VAR in fork_server.PER_GREMLIN_ENV_VARS


ORDERED_SUITE = """
import pytest

STATE = {'set': False}


@pytest.fixture
def broken():
    raise RuntimeError('setup breaks')


@pytest.fixture
def breaks_on_teardown():
    yield
    raise RuntimeError('teardown breaks')


def test_passes():
    pass


def test_fails():
    assert False


def test_sets():
    STATE['set'] = True


def test_fails_once_set():
    assert not STATE['set']


def test_setup_error(broken):
    pass


def test_teardown_error(breaks_on_teardown):
    pass
"""


def _run(pytester: pytest.Pytester, selection: list[str], killer: str | None) -> WorkerResult:
    pytester.makepyfile(test_suite=ORDERED_SUITE)
    command = [
        sys.executable,
        '-m',
        'pytest',
        '-x',
        '-q',
        '-p',
        RECORDER_PLUGIN_MODULE,
        '-p',
        'no:randomly',
        '-p',
        'no:cacheprovider',
        *(f'test_suite.py::{name}' for name in selection),
    ]
    env_vars = {} if killer is None else {RUN_ONLY_ENV_VAR: f'test_suite.py::{killer}'}
    return _run_gremlin_test('g001', command, str(pytester.path), env_vars, 60)


def _verdict(result: WorkerResult) -> tuple[GremlinResultStatus, str | None, str | None, str | None]:
    return result.status, result.killing_test, result.failure_phase, result.killer_first


@pytest.mark.medium
class DescribeTheKillerFirstWorker:
    def it_scores_a_plain_failure_of_the_killer_run_alone_as_its_zap(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)

        result = _run(pytester_with_markers, ['test_passes', 'test_fails'], 'test_fails')

        assert _verdict(result) == (GremlinResultStatus.ZAPPED, 'test_suite.py::test_fails', 'call', 'zapped')

    @pytest.mark.parametrize(
        ('selection', 'killer', 'today'),
        [
            pytest.param(
                ['test_fails', 'test_passes'],
                'test_passes',
                (GremlinResultStatus.ZAPPED, 'test_suite.py::test_fails', 'call'),
                id='killer passes alone',
            ),
            pytest.param(
                ['test_passes', 'test_setup_error'],
                'test_setup_error',
                (GremlinResultStatus.ZAPPED, 'test_suite.py::test_setup_error', 'setup'),
                id='killer errors in setup',
            ),
            pytest.param(
                ['test_passes', 'test_teardown_error'],
                'test_teardown_error',
                (GremlinResultStatus.ZAPPED, 'test_suite.py::test_teardown_error', 'teardown'),
                id='killer fails in teardown',
            ),
            pytest.param(
                ['test_passes'],
                'test_gone',
                (GremlinResultStatus.SURVIVED, None, None),
                id='killer not collected',
            ),
            pytest.param(
                ['test_fails_once_set', 'test_sets'],
                'test_sets',
                (GremlinResultStatus.SURVIVED, None, None),
                id='killer leaves state behind',
            ),
        ],
    )
    def it_scores_every_other_outcome_with_todays_run_in_a_fresh_child(
        self,
        pytester_with_markers: pytest.Pytester,
        monkeypatch: pytest.MonkeyPatch,
        selection: list[str],
        killer: str,
        today: tuple[GremlinResultStatus, str | None, str | None],
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)

        result = _run(pytester_with_markers, selection, killer)

        assert _verdict(result) == (*today, 'fell_back')

    def it_leaves_a_gremlin_without_a_killer_as_today(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)

        result = _run(pytester_with_markers, ['test_passes', 'test_fails'], None)

        assert _verdict(result) == (GremlinResultStatus.ZAPPED, 'test_suite.py::test_fails', 'call', None)


MASKED_SUITE = """
import os

STATE = {'warm': False}


def compute():
    if os.environ.get('ACTIVE_GREMLIN', 'NONE') != 'NONE' and not STATE['warm']:
        return 0
    return 1


def test_warms():
    STATE['warm'] = True


def test_k():
    assert compute() == 1
"""
"""The gremlin breaks ``compute`` until ``test_warms`` runs: in today's order it survives, alone it is zapped."""


@pytest.mark.medium
class DescribeTheMaskedKiller:
    """The one difference killer first can make, open for a decision (see :mod:`pytest_gremlins.parallel.killer_first`).

    ``test_k`` passes alone on unmutated code, so its control passes. On the mutant it fails alone, but in today's
    order ``test_warms`` runs first and hides the failure. Today says survived; killer first says zapped.
    """

    def it_zaps_a_gremlin_that_todays_order_lets_survive(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
        pytester_with_markers.makepyfile(test_suite=MASKED_SUITE)
        command = [sys.executable, '-m', 'pytest', '-x', '-q', '-p', RECORDER_PLUGIN_MODULE, '-p', 'no:randomly']
        selection = ['test_suite.py::test_warms', 'test_suite.py::test_k']
        rootdir = str(pytester_with_markers.path)

        control = run_killer_controls(
            command, selection, ['test_suite.py::test_k'], pytester_with_markers.path, {}, timeout=30, node_ids_dir=None
        )
        today = _run_gremlin_test('g001', [*command, *selection], rootdir, {}, 60)
        killer_first = _run_gremlin_test(
            'g001', [*command, *selection], rootdir, {RUN_ONLY_ENV_VAR: 'test_suite.py::test_k'}, 60
        )

        assert (control, today.status, _verdict(killer_first)) == (
            {'test_suite.py::test_k': 'passed'},
            GremlinResultStatus.SURVIVED,
            (GremlinResultStatus.ZAPPED, 'test_suite.py::test_k', 'call', 'zapped'),
        )


@pytest.mark.medium
class DescribeTheFallbackDeadline:
    def it_gives_todays_child_a_full_deadline_after_the_killer_ran(self, tmp_path: Path) -> None:
        seconds_per_child = 0.65 * (WATCHDOG_TIMEOUT_SECONDS + WATCHDOG_GRACE_SECONDS)
        with WorkerPool(
            max_workers=1,
            timeout=WATCHDOG_TIMEOUT_SECONDS,
            grace_seconds=WATCHDOG_GRACE_SECONDS,
            worker_target=run_restarting,
        ) as pool:
            future = pool.submit('g001', [str(seconds_per_child)], str(tmp_path), None, {})
            while not future.done():
                pool.service()
                wait([future], timeout=0.1)

        assert future.result().status == GremlinResultStatus.SURVIVED
