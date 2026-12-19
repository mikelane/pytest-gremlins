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


def _entry(day: int, score: float | None, status: str | None = 'complete', **extra: object) -> HistoryEntry:
    entry: HistoryEntry = {'timestamp': f'2026-01-{day:02d}T00:00:00+00:00', 'score': score, 'by_file': {}}
    if status is not None:
        entry['status'] = status
    entry.update(extra)
    return entry


@pytest.fixture
def current_score(make_result: MakeResult) -> MutationScore:
    return MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])


@pytest.mark.small
class DescribeHtmlTrendSkippedRuns:
    """A failed run is skipped by the trend, and the view says how many runs it skipped."""

    def it_says_one_failed_run_is_not_plotted(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed', eligible=3, evaluated=0), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '1 failed run is not plotted' in html

    def it_says_how_many_failed_runs_are_not_plotted(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, None, 'failed'), _entry(4, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '2 failed runs are not plotted' in html

    def it_says_nothing_about_skipped_runs_when_every_run_has_a_score(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert 'not plotted' not in html

    def it_draws_the_chart_when_two_scored_runs_surround_a_failed_one(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<canvas id="historyChart"' in html

    def it_does_not_draw_the_chart_when_fewer_than_two_runs_have_a_score(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, None, 'failed')]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<canvas id="historyChart"' not in html
        assert '2 failed runs are not plotted' in html

    def it_leaves_failed_runs_out_of_the_plotted_points(self, current_score: MutationScore) -> None:
        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0)])

        assert "typeof e.score === 'number'" in html


@pytest.mark.small
class DescribeHtmlTrendRunTable:
    """Every run stays visible in the trend view with its status and completeness."""

    def it_lists_a_failed_run_with_its_counts_and_a_dash_for_the_score(self, current_score: MutationScore) -> None:
        failed = _entry(2, None, 'failed', eligible=3, evaluated=0, errors=3, completeness=0.0)

        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), failed])

        assert '<td>2026-01-02</td><td>failed</td><td>&mdash;</td><td>0 / 3</td><td>3</td><td>0.0%</td>' in html

    def it_lists_a_partial_run_with_its_conservative_score_and_completeness(self, current_score: MutationScore) -> None:
        partial = _entry(2, 50.0, 'partial', eligible=4, evaluated=2, errors=2, completeness=50.0)

        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), partial])

        assert '<td>2026-01-02</td><td>partial</td><td>50.0%</td><td>2 / 4</td><td>2</td><td>50.0%</td>' in html

    def it_reads_an_entry_without_a_status_as_unknown_not_complete(self, current_score: MutationScore) -> None:
        old = _entry(1, 80.0, status=None)

        html = HtmlReporter().to_html(current_score, history=[old, _entry(2, 85.0)])

        assert '<td>2026-01-01</td><td>unknown</td><td>80.0%</td><td>n/a</td><td>n/a</td><td>n/a</td>' in html

    def it_escapes_a_status_taken_from_an_edited_history_file(self, current_score: MutationScore) -> None:
        hostile = _entry(1, 80.0, status='<script>alert(1)</script>')

        html = HtmlReporter().to_html(current_score, history=[hostile, _entry(2, 85.0)])

        assert '<td>&lt;script&gt;alert(1)&lt;/script&gt;</td>' in html


@pytest.mark.medium
class DescribeHtmlTrendHandEditedHistory:
    """A history file edited by hand must not stop the report from rendering."""

    def it_ignores_entries_that_are_not_objects(self, current_score: MutationScore, tmp_path: Path) -> None:
        history_path = tmp_path / 'history.json'
        history_path.write_text(json.dumps([1, 'text', _entry(1, 80.0)]), encoding='utf-8')
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(current_score, output_path)

        assert '<canvas id="historyChart"' in output_path.read_text(encoding='utf-8')
