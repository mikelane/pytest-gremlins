"""Tests for how the HTML summary shows a failed or partial run's score."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult

SCORE_CARD_ZERO = '<div class="stat-value">0%</div>\n                <div class="stat-label">Mutation Score</div>'


@pytest.fixture
def failed_score(make_result: MakeResult) -> MutationScore:
    return MutationScore.from_results([make_result(GremlinResultStatus.ERROR) for _ in range(3)])


@pytest.fixture
def partial_score(make_result: MakeResult) -> MutationScore:
    results = [
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.SURVIVED),
        make_result(GremlinResultStatus.ERROR),
        make_result(GremlinResultStatus.ERROR),
    ]
    return MutationScore.from_results(results)


@pytest.mark.small
class DescribeHtmlFailedRunSummary:
    """A run where every eligible gremlin errored shows no score, not 0%."""

    def it_shows_the_score_card_as_not_available(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert '<div class="stat-value">n/a</div>\n                <div class="stat-label">Mutation Score</div>' in html

    def it_does_not_show_a_zero_percent_score_anywhere(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert SCORE_CARD_ZERO not in html
        assert 'gauge: 0%' not in html

    def it_says_no_gremlin_reached_a_verdict(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert 'The run failed: none of the 3 eligible gremlins reached a verdict, so there is no score.' in html


@pytest.mark.small
class DescribeHtmlPartialRunSummary:
    """A partial run keeps its conservative score and shows its completeness beside it."""

    def it_keeps_the_conservative_score(self, partial_score: MutationScore) -> None:
        html = HtmlReporter().to_html(partial_score)

        assert '<div class="stat-value">25%</div>\n                <div class="stat-label">Mutation Score</div>' in html

    def it_shows_the_completeness_beside_the_score(self, partial_score: MutationScore) -> None:
        html = HtmlReporter().to_html(partial_score)

        assert 'The run is partial: 2 of 4 eligible gremlins (50.0%) reached a verdict.' in html

    def it_says_nothing_about_completeness_for_a_complete_run(self, make_result: MakeResult) -> None:
        html = HtmlReporter().to_html(MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)]))

        assert 'The run is partial' not in html
        assert 'The run failed' not in html
