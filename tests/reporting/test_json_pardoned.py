"""Tests for pardoned field in JSON report output."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.json_reporter import JsonReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult


@pytest.mark.small
class DescribeJsonReportPardonedField:
    """Tests that pardoned count appears in JSON summary output."""

    def it_includes_pardoned_in_summary(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.PARDONED),
        ]
        score = MutationScore.from_results(results)
        data = json.loads(JsonReporter().to_json(score))
        assert 'pardoned' in data['summary']

    def it_reports_the_number_of_pardoned_results(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.PARDONED),
            make_result(GremlinResultStatus.PARDONED),
        ]
        score = MutationScore.from_results(results)
        data = json.loads(JsonReporter().to_json(score))
        assert data['summary']['pardoned'] == 2

    def it_reports_zero_pardoned_when_none_are_pardoned(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED)]
        score = MutationScore.from_results(results)
        data = json.loads(JsonReporter().to_json(score))
        assert data['summary']['pardoned'] == 0
