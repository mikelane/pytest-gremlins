"""Tests for how the HTML summary shows a failed, partial or complete run's score."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.percent_format import FLOAT_ERROR_ALLOWANCE
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult


def _score_card(value: str) -> str:
    return f'<div class="stat-value">{value}</div>\n                <div class="stat-label">Mutation Score</div>'


def _score_under_gauge(value: str) -> str:
    return f'margin:8px 0 0">\n                    {value}\n                </p>'


EVALUATION_NOTE_ELEMENT = '<p class="evaluation-note"'


@pytest.fixture
def failed_score(make_result: MakeResult) -> MutationScore:
    results = [
        make_result(GremlinResultStatus.ERROR),
        make_result(GremlinResultStatus.ERROR),
        make_result(GremlinResultStatus.ERROR),
    ]
    return MutationScore.from_results(results)


@pytest.fixture
def no_eligible_score(make_result: MakeResult) -> MutationScore:
    pardoned = make_result(GremlinResultStatus.PARDONED, pardon_reason='generated code')
    return MutationScore.from_results([pardoned])


@pytest.fixture
def partial_score(make_result: MakeResult) -> MutationScore:
    results = [
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.SURVIVED),
        make_result(GremlinResultStatus.ERROR),
    ]
    return MutationScore.from_results(results)


@pytest.fixture
def one_survivor_in_two_hundred(make_result: MakeResult) -> MutationScore:
    results = [make_result(GremlinResultStatus.ZAPPED) for _ in range(199)]
    results.append(make_result(GremlinResultStatus.SURVIVED))
    return MutationScore.from_results(results)


@pytest.fixture
def one_survivor_in_three_thousand(make_result: MakeResult) -> MutationScore:
    results = [make_result(GremlinResultStatus.ZAPPED, file_path='big.py') for _ in range(2999)]
    results.append(make_result(GremlinResultStatus.SURVIVED, file_path='big.py'))
    return MutationScore.from_results(results)


@pytest.fixture
def one_error_in_two_thousand(make_result: MakeResult) -> MutationScore:
    results = [make_result(GremlinResultStatus.ZAPPED) for _ in range(1999)]
    results.append(make_result(GremlinResultStatus.ERROR))
    return MutationScore.from_results(results)


@pytest.fixture
def complete_score(make_result: MakeResult) -> MutationScore:
    results = [
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.SURVIVED),
    ]
    return MutationScore.from_results(results)


@pytest.mark.small
class DescribeHtmlFailedRunSummary:
    """A run where every eligible gremlin errored shows no score, not 0%."""

    def it_shows_the_score_card_as_not_available(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert _score_card('n/a') in html

    def it_labels_the_gauge_as_not_available(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert 'aria-label="Mutation score gauge: n/a"' in html

    def it_gives_the_gauge_fallback_text_as_not_available(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert 'Mutation score: n/a. Chart requires JavaScript.' in html

    def it_shows_not_available_under_the_gauge(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert _score_under_gauge('n/a') in html

    def it_shows_no_zero_percent_score_card(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert _score_card('0%') not in html

    def it_says_no_gremlin_reached_a_verdict(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert (
            '<p class="evaluation-note" role="status">The run failed: none of the 3 eligible gremlins reached a '
            'verdict, so there is no score. 3 gremlins errored: see Errored Gremlins below.</p>'
        ) in html

    def it_draws_a_neutral_gauge_ring_not_a_red_zero_percent_one(self, failed_score: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_score)

        assert 'backgroundColor: [borderColor, borderColor]' in html


@pytest.mark.small
class DescribeHtmlNoEligibleRunSummary:
    """A run where every gremlin was pardoned or none was generated shows no score, not 0%."""

    def it_shows_the_score_card_as_not_available(self, no_eligible_score: MutationScore) -> None:
        html = HtmlReporter().to_html(no_eligible_score)

        assert _score_card('n/a') in html

    def it_labels_the_gauge_as_not_available(self, no_eligible_score: MutationScore) -> None:
        html = HtmlReporter().to_html(no_eligible_score)

        assert 'aria-label="Mutation score gauge: n/a"' in html

    def it_shows_not_available_under_the_gauge(self, no_eligible_score: MutationScore) -> None:
        html = HtmlReporter().to_html(no_eligible_score)

        assert _score_under_gauge('n/a') in html

    def it_says_no_gremlin_was_eligible(self, no_eligible_score: MutationScore) -> None:
        html = HtmlReporter().to_html(no_eligible_score)

        assert (
            '<p class="evaluation-note" role="status">No gremlin was eligible: every gremlin was pardoned or none '
            'was generated, so there is no score.</p>'
        ) in html

    def it_says_the_same_for_a_run_with_no_gremlins_at_all(self) -> None:
        html = HtmlReporter().to_html(MutationScore.from_results([]))

        assert _score_card('n/a') in html


@pytest.mark.small
class DescribeHtmlPartialRunSummary:
    """A partial run keeps its conservative score and shows its completeness beside it."""

    def it_keeps_the_conservative_score(self, partial_score: MutationScore) -> None:
        html = HtmlReporter().to_html(partial_score)

        assert _score_card('50%') in html

    def it_shows_the_completeness_beside_the_score(self, partial_score: MutationScore) -> None:
        html = HtmlReporter().to_html(partial_score)

        assert (
            '<p class="evaluation-note" role="status">The run is partial: 3 of 4 eligible gremlins (75.0%) reached '
            'a verdict. The score counts the rest as not caught. Score among evaluated gremlins: 66.6%. '
            '1 gremlin errored: see Errored Gremlins below.</p>'
        ) in html

    def it_shows_the_evaluated_score_rounded_down(self, partial_score: MutationScore) -> None:
        html = HtmlReporter().to_html(partial_score)

        assert 'Score among evaluated gremlins: 66.6%.' in html


@pytest.mark.small
class DescribeHtmlPercentagesRoundDown:
    """A run with a survivor or an errored gremlin never reads 100% (the #1195 round-down rule)."""

    def it_shows_a_run_with_a_survivor_below_100_percent_on_the_score_card(
        self, one_survivor_in_two_hundred: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(one_survivor_in_two_hundred)

        assert _score_card('99%') in html

    def it_shows_a_run_with_a_survivor_below_100_percent_under_the_gauge(
        self, one_survivor_in_two_hundred: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(one_survivor_in_two_hundred)

        assert _score_under_gauge('99%') in html

    def it_shows_a_partial_run_completeness_below_100_percent_in_the_note(
        self, one_error_in_two_thousand: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(one_error_in_two_thousand)

        assert '(99.9%) reached a verdict' in html

    def it_floors_the_completeness_in_the_chart_tooltip_with_the_shared_helper(
        self, complete_score: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(complete_score)

        assert 'floorTenth(e.completeness).toFixed(1)' in html

    def it_plots_the_trend_line_floored_so_a_survivor_never_reads_100_in_the_tooltip(
        self, complete_score: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(complete_score)

        assert 'return floorTenth(e.score);' in html

    def it_gives_the_chart_floor_helper_the_python_float_error_allowance(self, complete_score: MutationScore) -> None:
        html = HtmlReporter().to_html(complete_score)

        assert f'function floorTenth(x) {{ return Math.floor(x * 10 + {FLOAT_ERROR_ALLOWANCE!r}) / 10; }}' in html

    def it_shows_a_file_with_a_survivor_below_100_in_the_file_chart(
        self, one_survivor_in_three_thousand: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(one_survivor_in_three_thousand)

        assert 'data: [100.0],' not in html
        assert 'data: [99.9],' in html

    def it_leaves_a_gap_in_the_gauge_ring_for_a_run_with_a_survivor(
        self, one_survivor_in_three_thousand: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(one_survivor_in_three_thousand)

        assert 'data: [100.0, 0.0]' not in html


@pytest.mark.small
class DescribeHtmlCompleteRunSummary:
    """A complete run shows its score with no evaluation note."""

    def it_shows_the_score(self, complete_score: MutationScore) -> None:
        html = HtmlReporter().to_html(complete_score)

        assert _score_card('75%') in html

    def it_shows_the_score_under_the_gauge(self, complete_score: MutationScore) -> None:
        html = HtmlReporter().to_html(complete_score)

        assert _score_under_gauge('75%') in html

    def it_adds_no_evaluation_note(self, complete_score: MutationScore) -> None:
        html = HtmlReporter().to_html(complete_score)

        assert EVALUATION_NOTE_ELEMENT not in html
