"""Killer first (#1109 spike, experiment 7): an edited run tries a gremlin's last killing test before its suite."""

from __future__ import annotations

import os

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
from pytest_gremlins.parallel.killer_first import RUN_ONLY_ENV_VAR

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
