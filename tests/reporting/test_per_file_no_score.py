"""Tests for per-file scores in the history file and the HTML report: a file with no verdict has no score."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.history import (
    append_history_entry,
    load_history,
)
from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from pathlib import Path

    from tests.reporting.fixture_types import MakeResult


@pytest.fixture
def failed_run(make_result: MakeResult) -> MutationScore:
    return MutationScore.from_results(
        [
            make_result(GremlinResultStatus.ERROR, file_path='a.py'),
            make_result(GremlinResultStatus.ERROR, file_path='b.py'),
        ]
    )


@pytest.fixture
def partial_run(make_result: MakeResult) -> MutationScore:
    """``good.py`` is scored; ``broken.py`` has only errors; ``pardoned.py`` has nothing eligible."""
    return MutationScore.from_results(
        [
            make_result(GremlinResultStatus.ZAPPED, file_path='good.py'),
            make_result(GremlinResultStatus.SURVIVED, file_path='good.py'),
            make_result(GremlinResultStatus.ERROR, file_path='broken.py'),
            make_result(GremlinResultStatus.ERROR, file_path='broken.py'),
            make_result(GremlinResultStatus.PARDONED, file_path='pardoned.py', pardon_reason='generated'),
        ]
    )


def _recorded_by_file(tmp_path: Path, score: MutationScore) -> dict[str, object]:
    history_path = append_history_entry(tmp_path, score)
    by_file = load_history(history_path)[-1]['by_file']
    return {str(path): recorded for path, recorded in by_file.items()}


@pytest.mark.medium
class DescribeHistoryByFile:
    def it_records_no_score_for_every_file_of_a_failed_run(self, tmp_path: Path, failed_run: MutationScore) -> None:
        assert _recorded_by_file(tmp_path, failed_run) == {'a.py': None, 'b.py': None}

    @pytest.mark.parametrize(
        ('file_path', 'expected'),
        [('good.py', 50.0), ('broken.py', None), ('pardoned.py', None)],
    )
    def it_records_no_score_only_for_files_without_a_verdict(
        self, tmp_path: Path, partial_run: MutationScore, file_path: str, expected: float | None
    ) -> None:
        assert _recorded_by_file(tmp_path, partial_run)[file_path] == expected


@pytest.mark.small
class DescribeHtmlPerFileScore:
    def it_leaves_files_without_a_score_out_of_the_bar_chart(self, partial_run: MutationScore) -> None:
        chart_data = HtmlReporter()._build_chart_data(partial_run)

        assert (chart_data['file_labels'], chart_data['file_scores']) == (['good.py'], [50.0])

    def it_lists_a_file_without_a_score_as_n_a_with_its_error_count(self, partial_run: MutationScore) -> None:
        html = HtmlReporter().to_html(partial_run)

        assert '<li>broken.py: n/a (2 errored)</li>' in html

    def it_lists_a_file_with_nothing_eligible_as_n_a_without_an_error_count(self, partial_run: MutationScore) -> None:
        html = HtmlReporter().to_html(partial_run)

        assert '<li>pardoned.py: n/a</li>' in html

    def it_lists_every_file_of_a_failed_run_as_n_a(self, failed_run: MutationScore) -> None:
        html = HtmlReporter().to_html(failed_run)

        assert '<li>a.py: n/a (1 errored)</li>' in html
        assert '<li>b.py: n/a (1 errored)</li>' in html

    def it_draws_no_bars_for_a_failed_run(self, failed_run: MutationScore) -> None:
        assert HtmlReporter()._build_chart_data(failed_run)['file_labels'] == []

    def it_adds_no_unscored_files_list_when_every_file_has_a_score(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED, file_path='ok.py')])

        assert 'unscored-files' not in HtmlReporter().to_html(score)

    def it_escapes_the_path_of_a_file_without_a_score(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ERROR, file_path='<x>.py')])

        assert '<li>&lt;x&gt;.py: n/a (1 errored)</li>' in HtmlReporter().to_html(score)

    def it_sorts_files_without_a_score_by_path(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [
                make_result(GremlinResultStatus.ERROR, file_path='z.py'),
                make_result(GremlinResultStatus.ERROR, file_path='m.py'),
            ]
        )
        html = HtmlReporter().to_html(score)

        assert html.index('<li>m.py:') < html.index('<li>z.py:')
