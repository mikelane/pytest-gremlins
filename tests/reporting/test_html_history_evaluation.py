"""Tests for how the HTML trend view treats failed, partial and pre-evaluation history entries."""

from __future__ import annotations

import html as html_module
import json
import logging
import math
import re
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


def _report_html(score: MutationScore, tmp_path: Path, entries: list[object]) -> str:
    """Write the report beside a history file holding *entries*, which may be any JSON, and read it back."""
    (tmp_path / 'history.json').write_text(json.dumps(entries), encoding='utf-8')
    output_path = tmp_path / 'index.html'
    HtmlReporter().write_report(score, output_path)
    return output_path.read_text(encoding='utf-8')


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

        assert '<td>2026-01-02 00:00</td><td>failed</td><td>&mdash;</td><td>0 / 3</td><td>3</td><td>0.0%</td>' in html

    def it_lists_a_partial_run_with_its_conservative_score_and_completeness(self, current_score: MutationScore) -> None:
        partial = _entry(2, 50.0, 'partial', eligible=4, evaluated=3, error=1, completeness=75.0)

        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), partial])

        assert '<td>2026-01-02 00:00</td><td>partial</td><td>50.0%</td><td>3 / 4</td><td>1</td><td>75.0%</td>' in html

    def it_lists_a_complete_run_with_its_score_and_full_completeness(self, current_score: MutationScore) -> None:
        complete = _entry(2, 62.5, 'complete', eligible=8, evaluated=8, error=0, completeness=100.0)

        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), complete])

        assert '<td>2026-01-02 00:00</td><td>complete</td><td>62.5%</td><td>8 / 8</td><td>0</td><td>100.0%</td>' in html

    def it_reads_an_entry_without_a_status_as_unknown_not_complete(self, current_score: MutationScore) -> None:
        history = [_old_entry(1, 80.0), _entry(2, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<td>2026-01-01 00:00</td><td>unknown</td><td>80.0%</td><td>n/a</td><td>n/a</td><td>n/a</td>' in html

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
        assert '<td>2026-01-01 00:00</td><td>unknown</td><td>80.0%</td><td>n/a</td><td>n/a</td><td>n/a</td>' in html
        assert '<td>complete</td><td>100.0%</td><td>1 / 1</td><td>0</td><td>100.0%</td>' in html


@pytest.mark.small
class DescribeHtmlTrendNotes:
    """Each kind of run the trend leaves out or draws differently gets its own plain note."""

    def it_says_a_failed_run_stays_in_the_run_list(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert (
            '<p class="history-skipped">1 failed run is not plotted: no gremlin reached a verdict. '
            'It stays in the run list below.</p>'
        ) in html

    def it_says_an_entry_with_no_readable_score_is_not_plotted(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _old_entry(2, None), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<p class="history-skipped">1 history entry has no readable score and is not plotted.</p>' in html

    def it_does_not_call_an_unreadable_entry_a_failed_run(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _old_entry(2, None), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert 'failed run' not in html

    def it_pluralizes_the_unreadable_entry_note(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _old_entry(2, None), _old_entry(3, None), _entry(4, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '2 history entries have no readable score and are not plotted.' in html

    def it_counts_a_failed_run_and_an_unreadable_entry_separately(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, None, 'failed'), _old_entry(3, None), _entry(4, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '1 failed run is not plotted' in html
        assert '1 history entry has no readable score' in html

    def it_says_one_partial_run_is_plotted_with_a_provisional_score(self, current_score: MutationScore) -> None:
        history = [_entry(1, 80.0), _entry(2, 50.0, 'partial', completeness=75.0), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<p class="history-note">1 partial run is plotted with a provisional score (orange).</p>' in html

    def it_says_how_many_partial_runs_are_plotted_with_provisional_scores(self, current_score: MutationScore) -> None:
        history = [_entry(1, 50.0, 'partial'), _entry(2, 60.0, 'partial'), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=history)

        assert '<p class="history-note">2 partial runs are plotted with provisional scores (orange).</p>' in html

    def it_says_nothing_about_partial_runs_when_there_are_none(self, current_score: MutationScore) -> None:
        html = HtmlReporter().to_html(current_score, history=[_entry(1, 80.0), _entry(2, 85.0)])

        assert 'provisional' not in html

    def it_shows_the_time_of_each_run_in_the_run_list(self, current_score: MutationScore) -> None:
        entry = {**_entry(1, 80.0), 'timestamp': '2026-01-01T13:45:09+00:00'}

        html = HtmlReporter().to_html(current_score, history=[entry, _entry(2, 85.0)])

        assert '<td>2026-01-01 13:45</td>' in html


@pytest.mark.medium
class DescribeHtmlTrendEntriesThatAreNotObjects:
    """A history file edited by hand may hold entries that are not JSON objects; the report says so."""

    def it_says_how_many_entries_are_not_json_objects(self, current_score: MutationScore, tmp_path: Path) -> None:
        html = _report_html(current_score, tmp_path, [1, 'text', _entry(1, 80.0), _entry(2, 85.0)])

        assert '<p class="history-skipped">2 history entries are not JSON objects and are ignored.</p>' in html

    def it_says_one_entry_is_not_a_json_object(self, current_score: MutationScore, tmp_path: Path) -> None:
        html = _report_html(current_score, tmp_path, [None, _entry(1, 80.0), _entry(2, 85.0)])

        assert '<p class="history-skipped">1 history entry is not a JSON object and is ignored.</p>' in html

    def it_logs_a_warning_for_entries_that_are_not_json_objects(
        self, current_score: MutationScore, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            _report_html(current_score, tmp_path, [1, _entry(1, 80.0), _entry(2, 85.0)])

        assert [record.getMessage() for record in caplog.records] == [
            'Ignoring 1 history entry that is not a JSON object'
        ]


@pytest.mark.small
class DescribeHtmlHistoryRunListRoundsDown:
    """The run table never shows a partial run as 100.0%."""

    def it_shows_a_partial_run_below_100_percent(self, current_score: MutationScore) -> None:
        partial = _entry(2, 99.95, 'partial', eligible=2000, evaluated=1999, error=1, completeness=99.95)
        complete = _entry(1, 100.0, 'complete', eligible=2000, evaluated=2000, error=0, completeness=100.0)

        html = HtmlReporter().to_html(current_score, history=[complete, partial])

        assert html.count('<td>99.9%</td>') == 2

    def it_keeps_a_complete_run_at_100_percent(self, current_score: MutationScore) -> None:
        complete = _entry(1, 100.0, 'complete', eligible=2000, evaluated=2000, error=0, completeness=100.0)

        html = HtmlReporter().to_html(current_score, history=[complete, complete])

        assert html.count('<td>100.0%</td>') == 4


@pytest.mark.small
class DescribeHtmlHistoryWithHugeIntegers:
    """A hand-edited history holding an integer too large for a float never stops the report."""

    def it_renders_the_run_table_for_a_huge_integer_score(self, current_score: MutationScore) -> None:
        entries = [_entry(1, 80.0), _entry(2, int('9' * 400))]

        html = HtmlReporter().to_html(current_score, history=entries)

        assert 'Run details' in html

    def it_shows_the_placeholder_for_a_huge_integer_score_in_the_run_table(self, current_score: MutationScore) -> None:
        entries = [_entry(1, 80.0), _entry(2, int('9' * 400))]

        html = HtmlReporter().to_html(current_score, history=entries)

        assert '<td>&mdash;</td>' in html

    def it_shows_the_placeholder_for_a_huge_integer_completeness_in_the_run_table(
        self, current_score: MutationScore
    ) -> None:
        entries = [_entry(1, 80.0), _entry(2, 80.0, completeness=int('9' * 400))]

        html = HtmlReporter().to_html(current_score, history=entries)

        assert '<td>n/a</td>' in html

    def it_counts_a_huge_integer_score_as_having_no_readable_score(self, current_score: MutationScore) -> None:
        entries = [_entry(1, 80.0), _entry(2, 70.0), _entry(3, int('9' * 400))]

        html = HtmlReporter().to_html(current_score, history=entries)

        assert '1 history entry has no readable score and is not plotted.' in html


@pytest.mark.medium
class DescribeWrittenHtmlReportWithHugeIntegers:
    """The written report survives a hand-edited history."""

    def it_writes_the_report_for_a_huge_integer_score(self, current_score: MutationScore, tmp_path: Path) -> None:
        entries: list[object] = [_entry(1, 80.0), _entry(2, int('9' * 400))]

        html = _report_html(current_score, tmp_path, entries)

        assert 'Run details' in html


@pytest.mark.medium
class DescribeHtmlHistoryRunListOfAWrittenReport:
    """The run table of a written report never shows a run with a survivor as 100.0%."""

    def it_shows_a_run_with_a_survivor_below_100_percent_when_the_history_stores_its_unrounded_score(
        self, tmp_path: Path, make_result: MakeResult
    ) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED) for _ in range(24999)]
        results.append(make_result(GremlinResultStatus.SURVIVED))
        score = MutationScore.from_results(results)

        HtmlReporter().write_report(score, tmp_path / 'index.html')
        HtmlReporter().write_report(score, tmp_path / 'index.html')

        assert '<td>99.9%</td><td>25000 / 25000</td>' in (tmp_path / 'index.html').read_text(encoding='utf-8')


def _reject_constant(name: str) -> object:
    raise ValueError(f'{name} is not valid JSON')


def _chart_history(html: str) -> list[dict[str, object]]:
    """The chart's ``data-history`` payload, parsed as strictly as the browser's ``JSON.parse`` parses it."""
    match = re.search(r'data-history="([^"]*)"', html)
    assert match is not None
    entries = json.loads(html_module.unescape(match.group(1)), parse_constant=_reject_constant)
    assert isinstance(entries, list)
    return [entry for entry in entries if isinstance(entry, dict)]


@pytest.mark.small
class DescribeHtmlTrendChartWithNonFiniteNumbers:
    """A hand-edited history holding NaN, infinity or a huge integer still lets the trend chart draw (#1199)."""

    def it_embeds_strict_json_for_a_nan_score_and_an_infinite_completeness(self, current_score: MutationScore) -> None:
        entries = [_entry(1, 80.0), _entry(2, math.nan), _entry(3, 85.0, completeness=math.inf)]

        html = HtmlReporter().to_html(current_score, history=entries)

        assert [entry['score'] for entry in _chart_history(html)] == [80.0, None, 85.0]

    def it_embeds_no_number_for_a_huge_integer_score(self, current_score: MutationScore) -> None:
        entries = [_entry(1, 80.0), _entry(2, int('9' * 400)), _entry(3, 85.0)]

        html = HtmlReporter().to_html(current_score, history=entries)

        assert [entry['score'] for entry in _chart_history(html)] == [80.0, None, 85.0]

    def it_embeds_null_for_a_nan_nested_in_a_field_the_chart_does_not_read(self, current_score: MutationScore) -> None:
        entries = [_entry(1, 80.0, by_file={'a.py': math.nan}), _entry(2, 85.0)]

        html = HtmlReporter().to_html(current_score, history=entries)

        assert _chart_history(html)[0]['by_file'] == {'a.py': None}

    def it_keeps_a_boolean_in_the_chart_data(self, current_score: MutationScore) -> None:
        entries = [_entry(1, 80.0, edited=True), _entry(2, 85.0)]

        html = HtmlReporter().to_html(current_score, history=entries)

        assert _chart_history(html)[0]['edited'] is True
