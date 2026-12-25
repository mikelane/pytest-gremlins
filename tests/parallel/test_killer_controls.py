"""Killer controls (#1109 spike, experiment 7): each killing test must pass alone on unmutated code first."""

from __future__ import annotations

import json
from pathlib import Path
import sys

import pytest

from pytest_gremlins.parallel.first_failure import RECORDER_PLUGIN_MODULE
from pytest_gremlins.parallel.killer_controls import run_killer_controls
from pytest_gremlins.parallel.killer_first import CONTROL_JOB_ENV_VAR
from pytest_gremlins.parallel.pool import _run_gremlin_test

SUITE = """
import time

import pytest

STATE = {'set': False}


@pytest.fixture
def broken():
    raise RuntimeError('setup breaks')


def test_passes():
    pass


def test_fails():
    assert False


def test_sets():
    STATE['set'] = True


def test_needs_state():
    assert STATE['set']


def test_fails_once_set():
    assert not STATE['set']


def test_setup_error(broken):
    pass


def test_hangs():
    time.sleep(60)
"""

THREAD_CONFTEST_LINES = """
import threading

threading.Thread(target=threading.Event().wait, name='other', daemon=True).start()
"""

UNSAFE_CONFTEST_LINES = """
import sys
import types

sys.modules['_scproxy'] = types.ModuleType('_scproxy')
"""


def _controls(pytester: pytest.Pytester, killers: list[str], *, timeout: int = 30) -> dict[str, str]:
    pytester.makepyfile(test_suite=SUITE)
    command = [sys.executable, '-m', 'pytest', '-q', '-p', RECORDER_PLUGIN_MODULE, '-p', 'no:randomly']
    names = ['test_passes', 'test_fails', 'test_sets', 'test_needs_state', 'test_fails_once_set', 'test_setup_error']
    node_ids = [f'test_suite.py::{name}' for name in [*names, 'test_hangs']]
    outcomes = run_killer_controls(
        command,
        node_ids,
        [f'test_suite.py::{killer}' for killer in killers],
        pytester.path,
        {},
        timeout=timeout,
        node_ids_dir=None,
    )
    return {node_id.removeprefix('test_suite.py::'): outcome for node_id, outcome in outcomes.items()}


@pytest.mark.medium
class DescribeKillerControls:
    def it_passes_a_killer_that_passes_alone_on_unmutated_code(self, pytester_with_markers: pytest.Pytester) -> None:
        assert _controls(pytester_with_markers, ['test_passes']) == {'test_passes': 'passed'}

    @pytest.mark.parametrize(
        ('killer', 'outcome'),
        [
            pytest.param('test_fails', 'failed', id='fails alone'),
            pytest.param('test_needs_state', 'failed', id='relies on an earlier test'),
            pytest.param('test_setup_error', 'failed', id='errors in setup'),
            pytest.param('test_gone', 'missing', id='not collected'),
        ],
    )
    def it_refuses_every_killer_that_does_not_pass_alone(
        self, pytester_with_markers: pytest.Pytester, killer: str, outcome: str
    ) -> None:
        assert _controls(pytester_with_markers, [killer]) == {killer: outcome}

    def it_runs_each_killer_in_its_own_fork(self, pytester_with_markers: pytest.Pytester) -> None:
        outcomes = _controls(pytester_with_markers, ['test_sets', 'test_fails_once_set'])

        assert outcomes == {'test_sets': 'passed', 'test_fails_once_set': 'passed'}

    def it_stops_a_killer_that_outlasts_its_timeout(self, pytester_with_markers: pytest.Pytester) -> None:
        outcomes = _controls(pytester_with_markers, ['test_hangs', 'test_passes'], timeout=2)

        assert outcomes == {'test_hangs': 'timeout', 'test_passes': 'passed'}

    def it_forks_nothing_once_a_fork_unsafe_module_is_imported(self, pytester_with_markers: pytest.Pytester) -> None:
        conftest = pytester_with_markers.path / 'conftest.py'
        conftest.write_text(conftest.read_text(encoding='utf-8') + UNSAFE_CONFTEST_LINES, encoding='utf-8')

        assert _controls(pytester_with_markers, ['test_passes']) == {'test_passes': 'unsafe'}

    def it_reads_a_child_that_cannot_start_as_no_control(self, tmp_path: Path) -> None:
        outcomes = run_killer_controls(
            [str(tmp_path / 'no-such-python')], ['t.py::k'], ['t.py::k'], tmp_path, {}, timeout=5, node_ids_dir=None
        )

        assert outcomes == {'t.py::k': 'missing'}

    def it_forks_nothing_while_another_thread_runs(self, pytester_with_markers: pytest.Pytester) -> None:
        conftest = pytester_with_markers.path / 'conftest.py'
        conftest.write_text(conftest.read_text(encoding='utf-8') + THREAD_CONFTEST_LINES, encoding='utf-8')

        assert _controls(pytester_with_markers, ['test_passes']) == {'test_passes': 'unsafe'}


@pytest.mark.medium
class DescribeTheControlJob:
    def it_runs_the_controls_of_one_selection_as_a_pool_job(self, pytester_with_markers: pytest.Pytester) -> None:
        pytester_with_markers.makepyfile(test_suite=SUITE)
        command = [sys.executable, '-m', 'pytest', '-q', '-p', RECORDER_PLUGIN_MODULE, '-p', 'no:randomly']
        selection = ['test_suite.py::test_sets', 'test_suite.py::test_needs_state', 'test_suite.py::test_passes']
        killers = ['test_suite.py::test_needs_state', 'test_suite.py::test_passes']

        result = _run_gremlin_test(
            'killer-control-0',
            [*command, *selection],
            str(pytester_with_markers.path),
            {CONTROL_JOB_ENV_VAR: json.dumps(killers)},
            30,
        )

        assert result.control_outcomes == {
            'test_suite.py::test_needs_state': 'failed',
            'test_suite.py::test_passes': 'passed',
        }
