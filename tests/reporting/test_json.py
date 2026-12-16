"""Tests for the JSON reporter."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.json_reporter import JsonReporter
from pytest_gremlins.reporting.results import (
    TIMEOUT_NOT_CONFIRMED_PREFIX,
    GremlinResult,
    GremlinResultStatus,
)
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.reporting.factories import MakeResultFactory


@pytest.mark.small
class DescribeJsonReporterOutput:
    """Tests for JSON reporter structure."""

    def it_produces_valid_json(self, make_result: MakeResultFactory) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED)]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        json_str = reporter.to_json(score)

        # Should not raise
        parsed = json.loads(json_str)
        assert isinstance(parsed, dict)

    def it_includes_skipped_paths_and_reasons(self) -> None:
        score = MutationScore.from_results([])
        skipped = {'src/broken.py': 'RecursionError: maximum recursion depth exceeded'}

        assert json.loads(JsonReporter().to_json(score, skipped_files=skipped))['skipped_files'] == skipped

    @pytest.mark.parametrize('skipped_files', [None, {}])
    def it_omits_skipped_files_when_none_were_skipped(self, skipped_files: dict[str, str] | None) -> None:
        score = MutationScore.from_results([])

        assert 'skipped_files' not in json.loads(JsonReporter().to_json(score, skipped_files=skipped_files))

    def it_includes_summary_section(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert 'summary' in data
        assert data['summary']['total'] == 2
        assert data['summary']['zapped'] == 1
        assert data['summary']['survived'] == 1

    def it_includes_percentage_in_summary(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert 'percentage' in data['summary']
        assert data['summary']['percentage'] == 50.0

    def it_includes_results_array(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert 'results' in data
        assert len(data['results']) == 2


@pytest.mark.small
class DescribeJsonReporterResultFormat:
    """Tests for individual result format in JSON."""

    def it_includes_gremlin_id(self, make_result: MakeResultFactory) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED)]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert data['results'][0]['gremlin_id'] == 'g001'

    def it_includes_file_and_line(self, make_result: MakeResultFactory) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED, file_path='src/auth.py', line_number=42)]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert data['results'][0]['file_path'] == 'src/auth.py'
        assert data['results'][0]['line_number'] == 42

    def it_includes_status(self, make_result: MakeResultFactory) -> None:
        results = [make_result(GremlinResultStatus.SURVIVED)]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert data['results'][0]['status'] == 'survived'

    def it_includes_operator_and_description(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(
                GremlinResultStatus.ZAPPED,
                operator_name='boundary',
                description='>= 18 to >= 19',
            ),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert data['results'][0]['operator'] == 'boundary'
        assert data['results'][0]['description'] == '>= 18 to >= 19'

    def it_includes_killing_test_when_present(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(
                GremlinResultStatus.ZAPPED,
                killing_test='test_age_validation',
            ),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert data['results'][0]['killing_test'] == 'test_age_validation'


@pytest.mark.medium
class DescribeJsonReporterFileOutput:
    """Tests for writing JSON to file."""

    def it_writes_to_file(self, make_result: Callable[..., GremlinResult], tmp_path: Path) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED)]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()
        output_file = tmp_path / 'report.json'

        reporter.write_report(score, output_file)

        assert output_file.exists()
        data = json.loads(output_file.read_text())
        assert 'summary' in data

    def it_writes_formatted_json(self, make_result: Callable[..., GremlinResult], tmp_path: Path) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED)]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()
        output_file = tmp_path / 'report.json'

        reporter.write_report(score, output_file)

        content = output_file.read_text()
        # Pretty-printed JSON has newlines
        assert '\n' in content


@pytest.mark.small
class DescribeJsonReporterFileBreakdown:
    """Tests for per-file breakdown in JSON."""

    def it_includes_files_section(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED, file_path='auth.py'),
            make_result(GremlinResultStatus.SURVIVED, file_path='utils.py'),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert 'files' in data
        assert 'auth.py' in data['files']
        assert 'utils.py' in data['files']

    def it_includes_per_file_stats_in_file_breakdown(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED, file_path='auth.py'),
            make_result(GremlinResultStatus.ZAPPED, file_path='auth.py'),
            make_result(GremlinResultStatus.SURVIVED, file_path='auth.py'),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        auth_stats = data['files']['auth.py']
        assert auth_stats['total'] == 3
        assert auth_stats['zapped'] == 2
        assert auth_stats['survived'] == 1
        assert auth_stats['percentage'] == pytest.approx(66.67, rel=0.01)


@pytest.mark.small
class DescribeJsonReporterSelectedTests:
    """Tests for selected_tests and execution_time_ms in JSON results."""

    def it_includes_selected_tests_when_present(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(
                GremlinResultStatus.SURVIVED,
                selected_tests=['tests/test_a.py::test_foo', 'tests/test_b.py::test_bar'],
            ),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert data['results'][0]['selected_tests'] == ['tests/test_a.py::test_foo', 'tests/test_b.py::test_bar']

    def it_includes_execution_time_ms_when_present(self, make_result: MakeResultFactory) -> None:
        results = [
            make_result(
                GremlinResultStatus.ZAPPED,
                execution_time_ms=123.45,
            ),
        ]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert data['results'][0]['execution_time_ms'] == 123.45

    def it_omits_selected_tests_when_empty(self, make_result: MakeResultFactory) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED)]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert 'selected_tests' not in data['results'][0]

    def it_omits_execution_time_ms_when_none(self, make_result: MakeResultFactory) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED)]
        score = MutationScore.from_results(results)
        reporter = JsonReporter()

        data = json.loads(reporter.to_json(score))

        assert 'execution_time_ms' not in data['results'][0]


@pytest.mark.small
class DescribeJsonReporterTimeoutWarning:
    """The report says when timeouts were downgraded because the unmutated tests were too slow."""

    def it_omits_the_field_when_nothing_was_downgraded(self, make_result: MakeResultFactory) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.TIMEOUT)], mutant_timeout=3)

        assert 'timeout_warning' not in json.loads(JsonReporter().to_json(score))

    def it_reports_count_timeout_and_message_when_timeouts_were_downgraded(
        self, make_result: MakeResultFactory
    ) -> None:
        downgraded = make_result(GremlinResultStatus.ERROR, error_output=f'{TIMEOUT_NOT_CONFIRMED_PREFIX} (3s) ...')
        score = MutationScore.from_results([downgraded], mutant_timeout=3)

        warning = json.loads(JsonReporter().to_json(score))['timeout_warning']

        assert warning['downgraded'] == 1
        assert warning['mutant_timeout'] == 3
        assert '--gremlin-mutant-timeout' in warning['message']
