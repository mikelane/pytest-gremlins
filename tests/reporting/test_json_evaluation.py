"""Tests for evaluation completeness fields in JSON report output."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.json_reporter import JsonReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore
from pytest_gremlins.reporting.types import JsonReport

if TYPE_CHECKING:
    from pytest_gremlins.reporting.results import GremlinResult
    from tests.reporting.fixture_types import MakeResult

EVALUATION_KEYS = {'eligible', 'evaluated', 'completeness', 'evaluated_score', 'evaluation_status'}


def report_for(results: list[GremlinResult]) -> JsonReport:
    return JsonReport(**json.loads(JsonReporter().to_json(MutationScore.from_results(results))))


@pytest.mark.small
class DescribeJsonSummaryEvaluation:
    """The summary carries the evaluation fields next to the unchanged percentage."""

    def it_includes_every_evaluation_field(self, make_result: MakeResult) -> None:
        data = report_for([make_result(GremlinResultStatus.ZAPPED)])
        assert data['summary'].keys() >= EVALUATION_KEYS

    def it_reports_a_partial_run(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.PARDONED),
        ]
        summary = report_for(results)['summary']
        assert {key: value for key, value in summary.items() if key in {*EVALUATION_KEYS, 'percentage'}} == {
            'eligible': 4,
            'evaluated': 2,
            'completeness': 50.0,
            'evaluated_score': 50.0,
            'evaluation_status': 'partial',
            'percentage': 25.0,
        }

    def it_reports_null_percentages_when_nothing_is_eligible(self) -> None:
        summary = report_for([])['summary']
        assert (summary['completeness'], summary['evaluated_score'], summary['evaluation_status']) == (
            None,
            None,
            'no_eligible_gremlins',
        )

    def it_reports_a_complete_run_with_a_zero_score_when_every_gremlin_survived(self, make_result: MakeResult) -> None:
        summary = report_for([make_result(GremlinResultStatus.SURVIVED)])['summary']
        assert (summary['completeness'], summary['evaluated_score'], summary['evaluation_status']) == (
            100.0,
            0.0,
            'complete',
        )

    def it_keeps_the_existing_summary_fields_with_their_values(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.ERROR)]
        summary = report_for(results)['summary']
        assert {
            key: summary[key] for key in ('total', 'zapped', 'survived', 'timeout', 'error', 'pardoned', 'percentage')
        } == {
            'total': 2,
            'zapped': 1,
            'survived': 0,
            'timeout': 0,
            'error': 1,
            'pardoned': 0,
            'percentage': 50.0,
        }

    def it_reports_a_null_evaluated_score_when_every_gremlin_errored(self, make_result: MakeResult) -> None:
        summary = report_for([make_result(GremlinResultStatus.ERROR)])['summary']
        assert (summary['completeness'], summary['evaluated_score'], summary['evaluation_status']) == (
            0.0,
            None,
            'failed',
        )


@pytest.mark.small
class DescribeJsonFileEvaluation:
    """Each per-file entry carries the counts and evaluation fields."""

    def it_includes_timeout_error_and_pardoned_counts(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.TIMEOUT),
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.PARDONED),
        ]
        entry = report_for(results)['files']['test.py']
        assert (entry['timeout'], entry['error'], entry['pardoned']) == (1, 1, 1)

    def it_includes_every_evaluation_field(self, make_result: MakeResult) -> None:
        entry = report_for([make_result(GremlinResultStatus.ZAPPED)])['files']['test.py']
        assert entry.keys() >= EVALUATION_KEYS

    def it_distinguishes_files_with_the_same_percentage(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.SURVIVED, file_path='survived.py'),
            make_result(GremlinResultStatus.ERROR, file_path='errored.py'),
        ]
        files = report_for(results)['files']
        assert (files['survived.py']['evaluation_status'], files['errored.py']['evaluation_status']) == (
            'complete',
            'failed',
        )

    def it_keeps_the_existing_file_fields_with_their_values(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.SURVIVED)]
        entry = report_for(results)['files']['test.py']
        assert {key: entry[key] for key in ('total', 'zapped', 'survived', 'percentage')} == {
            'total': 2,
            'zapped': 1,
            'survived': 1,
            'percentage': 50.0,
        }

    def it_reports_null_percentages_for_an_all_pardoned_file(self, make_result: MakeResult) -> None:
        entry = report_for([make_result(GremlinResultStatus.PARDONED)])['files']['test.py']
        assert (entry['completeness'], entry['evaluated_score'], entry['evaluation_status']) == (
            None,
            None,
            'no_eligible_gremlins',
        )

    def it_reports_a_partial_file(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.TIMEOUT), make_result(GremlinResultStatus.ERROR)]
        entry = report_for(results)['files']['test.py']
        assert {key: value for key, value in entry.items() if key in EVALUATION_KEYS} == {
            'eligible': 2,
            'evaluated': 1,
            'completeness': 50.0,
            'evaluated_score': 100.0,
            'evaluation_status': 'partial',
        }
