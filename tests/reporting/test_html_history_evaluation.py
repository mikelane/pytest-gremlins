"""Tests for how the HTML trend view treats failed, partial and pre-evaluation history entries."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_gremlins.reporting.history import HistoryEntry
    from tests.reporting.fixture_types import MakeResult


def _old_entry(day: int, score: float | None) -> HistoryEntry:
    """An entry as written before evaluation status existed: no status, counts or completeness."""
    return {'timestamp': f'2026-01-{day:02d}T00:00:00+00:00', 'score': score, 'by_file': {}}


def _entry(day: int, score: float | None, status: str = 'complete', **extra: object) -> HistoryEntry:
    return {**_old_entry(day, score), 'evaluation_status': status, **extra}


@pytest.fixture
def current_score(make_result: MakeResult) -> MutationScore:
    return MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])


@pytest.mark.small
class DescribeHtmlTrendSkippedRuns:
    """A failed run is skipped by the trend, and the view says how many runs it skipped."""

    def it_says_one_failed_run_is_not_plotted(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed', eligible=3, evaluated=0), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<p class="history-skipped">1 failed run is not plotted' in html

    def it_says_how_many_failed_runs_are_not_plotted(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, None, 'failed'), _entry(4, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<p class="history-skipped">2 failed runs are not plotted' in html

    def it_says_nothing_about_skipped_runs_when_every_run_has_a_score(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<p class="history-skipped">' not in html

    def it_draws_the_chart_when_two_scored_runs_surround_a_failed_one(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<canvas id="historyChart"' in html

    def it_draws_no_chart_and_says_why_when_fewer_than_two_runs_have_a_score(
        self, current_score: MutationScore
    ) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, None, 'failed')]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<canvas id="historyChart"' not in html
        assert '<p class="no-history">Not enough scored runs to plot a trend yet.</p>' in html
        assert '<p class="history-skipped">2 failed runs are not plotted' in html

    def it_passes_a_failed_run_to_the_chart_with_a_null_score_not_zero(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert (
            '&quot;score&quot;: null, &quot;by_file&quot;: {}, &quot;evaluation_status&quot;: &quot;failed&quot;'
            in html
        )

    def it_filters_the_chart_data_to_entries_with_a_numeric_score(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert "typeof e.score === 'number'" in html

    def it_draws_the_chart_from_old_entries_that_have_no_status(self, current_score: MutationScore) -> None:
        history = [_old_entry(1, 80.0), _old_entry(2, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<canvas id="historyChart"' in html
        assert '<p class="history-skipped">' not in html


@pytest.mark.small
class DescribeHtmlTrendRunTable:
    """Every run stays visible in the trend view with its status and completeness."""

    def it_lists_a_failed_run_with_its_counts_and_a_dash_for_the_score(self, current_score: MutationScore) -> None:
        failed = _entry(2, None, 'failed', eligible=3, evaluated=0, error=3, completeness=0.0)

        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), failed])

        assert '<td>2026-01-02</td><td>failed</td><td>&mdash;</td><td>0 / 3</td><td>3</td><td>0.0%</td>' in html

    def it_lists_a_partial_run_with_its_conservative_score_and_completeness(self, current_score: MutationScore) -> None:
        partial = _entry(2, 50.0, 'partial', eligible=4, evaluated=3, error=1, completeness=75.0)

        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), partial])

        assert '<td>2026-01-02</td><td>partial</td><td>50.0%</td><td>3 / 4</td><td>1</td><td>75.0%</td>' in html

    def it_lists_a_complete_run_with_its_score_and_full_completeness(self, current_score: MutationScore) -> None:
        complete = _entry(2, 62.5, 'complete', eligible=8, evaluated=8, error=0, completeness=100.0)

        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), complete])

        assert '<td>2026-01-02</td><td>complete</td><td>62.5%</td><td>8 / 8</td><td>0</td><td>100.0%</td>' in html

    def it_reads_an_entry_without_a_status_as_unknown_not_complete(self, current_score: MutationScore) -> None:
        history = [_old_entry(1, 80.0), _entry(2, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<td>2026-01-01</td><td>unknown</td><td>80.0%</td><td>n/a</td><td>n/a</td><td>n/a</td>' in html

    def it_shows_a_null_error_count_as_not_available(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0, eligible=4, evaluated=4, error=None), _entry(2, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<td>4 / 4</td><td>n/a</td>' in html

    def it_colors_and_labels_partial_points_from_the_evaluation_status_field(
        self, current_score: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), _entry(2, 85.0)])

        assert html.count("e.evaluation_status === 'partial'") == 2

    @pytest.mark.parametrize(
        ('field', 'expected_cell'),
        [
            pytest.param('evaluation_status', '<td>&lt;b&gt;x&lt;/b&gt;</td>', id='status'),
            pytest.param('timestamp', '<td>&lt;b&gt;x&lt;/b&gt;</td><td>complete</td>', id='timestamp'),
            pytest.param('error', '<td>&lt;b&gt;x&lt;/b&gt;</td>', id='errors'),
            pytest.param('evaluated', '<td>&lt;b&gt;x&lt;/b&gt; / 4</td>', id='evaluated'),
        ],
    )
    def it_escapes_a_cell_taken_from_an_edited_history_file(
        self, current_score: MutationScore, field: str, expected_cell: str
    ) -> None:
        hostile = {**_entry(1, 80.0, eligible=4, evaluated=4, error=0), field: '<b>x</b>'}

        html = HtmlReporter().to_html(current_score, history=[hostile, _entry(2, 85.0)])

        assert expected_cell in html
        assert '<td><b>x</b>' not in html


@pytest.mark.medium
class DescribeHtmlTrendHistoryFile:
    """The report reads history.json written by older versions and by hand without failing."""

    def it_ignores_entries_that_are_not_objects(self, current_score: MutationScore, tmp_path: Path) -> None:
        history_path = tmp_path / 'history.json'
        history_path.write_text(json.dumps([1, 'text', _entry(1, 80.0)]), encoding='utf-8')
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(current_score, output_path)

        assert '<canvas id="historyChart"' in output_path.read_text(encoding='utf-8')

    def it_lists_an_old_format_run_as_unknown_beside_the_new_complete_run(
        self, current_score: MutationScore, tmp_path: Path
    ) -> None:
        history_path = tmp_path / 'history.json'
        history_path.write_text(json.dumps([_old_entry(1, 80.0)]), encoding='utf-8')
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(current_score, output_path)

        html = output_path.read_text(encoding='utf-8')
        assert '<td>2026-01-01</td><td>unknown</td><td>80.0%</td><td>n/a</td><td>n/a</td><td>n/a</td>' in html
        assert '<td>complete</td><td>100.0%</td><td>1 / 1</td><td>0</td><td>100.0%</td>' in html
