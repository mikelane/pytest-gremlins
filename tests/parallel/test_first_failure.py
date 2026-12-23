"""The child-side recorder writes the first failing test of a gremlin run where the parent can read it."""

from __future__ import annotations

from pathlib import Path
from typing import (
    Literal,
    cast,
)

import pytest

from pytest_gremlins.parallel.first_failure import (
    FIRST_FAILURE_FILE_ENV_VAR,
    RECORDER_PLUGIN_MODULE,
    FirstFailureRecorder,
    RecordedFailure,
    read_first_failure,
)

Outcome = Literal['passed', 'failed', 'skipped']
When = Literal['setup', 'call', 'teardown']


def _test_report(node_id: str, when: str, outcome: str) -> pytest.TestReport:
    # pytest-rerunfailures reports an intermediate attempt with outcome 'rerun', which pytest's own types leave out.
    return pytest.TestReport(node_id, ('test_x.py', 1, node_id), {}, cast('Outcome', outcome), None, cast('When', when))


def _collect_report(node_id: str, outcome: str) -> pytest.CollectReport:
    return pytest.CollectReport(node_id, cast('Outcome', outcome), None, [])


@pytest.mark.medium
class DescribeFirstFailureRecorder:
    def it_records_the_node_id_and_phase_of_a_failing_call(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'first_failure.json'
        recorder = FirstFailureRecorder(record_file)

        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_a', 'call', 'failed'))

        assert read_first_failure(record_file) == RecordedFailure('test_x.py::test_a', 'call')

    @pytest.mark.parametrize('when', ['setup', 'teardown'])
    def it_records_the_phase_a_fixture_failed_in(self, tmp_path: Path, when: str) -> None:
        record_file = tmp_path / 'first_failure.json'
        recorder = FirstFailureRecorder(record_file)

        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_b', when, 'failed'))

        assert read_first_failure(record_file) == RecordedFailure('test_x.py::test_b', when)

    def it_keeps_the_first_failure_when_a_later_test_fails(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'first_failure.json'
        recorder = FirstFailureRecorder(record_file)

        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_a', 'call', 'failed'))
        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_b', 'teardown', 'failed'))

        assert read_first_failure(record_file) == RecordedFailure('test_x.py::test_a', 'call')

    def it_ignores_passing_reports_and_rerun_attempts(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'first_failure.json'
        recorder = FirstFailureRecorder(record_file)

        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_a', 'call', 'passed'))
        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_b', 'call', 'rerun'))
        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_b', 'call', 'failed'))

        assert read_first_failure(record_file) == RecordedFailure('test_x.py::test_b', 'call')

    def it_records_a_collection_failure_with_the_collection_phase(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'first_failure.json'
        recorder = FirstFailureRecorder(record_file)

        recorder.pytest_collectreport(_collect_report('test_x.py', 'passed'))
        recorder.pytest_collectreport(_collect_report('test_y.py', 'failed'))

        assert read_first_failure(record_file) == RecordedFailure('test_y.py', 'collection')

    def it_records_nothing_when_no_test_fails(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'first_failure.json'
        recorder = FirstFailureRecorder(record_file)

        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_a', 'call', 'passed'))

        assert not record_file.exists()

    def it_keeps_running_when_the_record_file_cannot_be_written(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'missing_dir' / 'first_failure.json'
        recorder = FirstFailureRecorder(record_file)

        recorder.pytest_runtest_logreport(_test_report('test_x.py::test_a', 'call', 'failed'))

        assert read_first_failure(record_file) is None


@pytest.mark.medium
class DescribeReadFirstFailure:
    @pytest.mark.parametrize(
        'content',
        [
            '',
            '{"node_id": "test_x.py::test_a", "pha',
            '["test_x.py::test_a", "call"]',
            '{"node_id": 3, "phase": "call"}',
            '{"node_id": "test_x.py::test_a", "phase": "lunch"}',
        ],
        ids=['empty', 'cut-short', 'not-an-object', 'node-id-not-text', 'unknown-phase'],
    )
    def it_returns_none_for_a_record_it_cannot_trust(self, tmp_path: Path, content: str) -> None:
        record_file = tmp_path / 'first_failure.json'
        record_file.write_text(content, encoding='utf-8')

        assert read_first_failure(record_file) is None


@pytest.mark.medium
class DescribeRecorderPlugin:
    FAILING_SUITE = """
def test_passes():
    pass


def test_fails():
    assert False


def test_fails_later():
    assert False
"""

    def it_writes_the_first_failing_test_of_a_real_session(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        record_file = tmp_path / 'first_failure.json'
        monkeypatch.setenv(FIRST_FAILURE_FILE_ENV_VAR, str(record_file))
        pytester_with_markers.makepyfile(test_suite=self.FAILING_SUITE)

        pytester_with_markers.inline_run('-p', RECORDER_PLUGIN_MODULE, '-p', 'no:randomly', '-p', 'no:cacheprovider')

        assert read_first_failure(record_file) == RecordedFailure('test_suite.py::test_fails', 'call')

    def it_registers_no_recorder_without_the_environment_variable(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(FIRST_FAILURE_FILE_ENV_VAR, raising=False)
        pytester_with_markers.makepyfile(test_suite=self.FAILING_SUITE)

        config = pytester_with_markers.parseconfigure('-p', RECORDER_PLUGIN_MODULE)

        assert config.pluginmanager.get_plugin('gremlin-first-failure-recorder') is None
