"""Tests for per-file scores in the history file and the HTML report: a file with no verdict has no score."""

from __future__ import annotations

import json
import re
from typing import (
    TYPE_CHECKING,
    cast,
)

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
def all_errored_score(make_result: MakeResult) -> MutationScore:
    return MutationScore.from_results(
        [
            make_result(GremlinResultStatus.ERROR, file_path='a.py'),
            make_result(GremlinResultStatus.ERROR, file_path='b.py'),
        ]
    )


@pytest.fixture
def mixed_verdicts_score(make_result: MakeResult) -> MutationScore:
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


_FILE_CHART = re.compile(r"labels: (\[[^\n]*\]),\s+datasets: \[\{\s+label: 'Score %',\s+data: (\[[^\n]*\]),")


def _file_chart(score: MutationScore) -> tuple[list[str], list[float]]:
    match = _FILE_CHART.search(HtmlReporter().to_html(score))
    assert match is not None, 'the report has no per-file bar chart'
    labels = cast('list[str]', json.loads(match.group(1)))
    scores = cast('list[float]', json.loads(match.group(2)))
    return labels, scores


def _recorded_by_file(tmp_path: Path, score: MutationScore) -> dict[str, object]:
    history_path = append_history_entry(tmp_path, score)
    by_file = load_history(history_path)[-1]['by_file']
    return {str(path): recorded for path, recorded in by_file.items()}


@pytest.mark.medium
class DescribeHistoryByFile:
    def it_records_no_score_for_every_file_of_a_failed_run(
        self, tmp_path: Path, all_errored_score: MutationScore
    ) -> None:
        assert _recorded_by_file(tmp_path, all_errored_score) == {'a.py': None, 'b.py': None}

    def it_records_a_zero_score_as_zero_not_as_no_score(self, tmp_path: Path, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.SURVIVED, file_path='weak.py')])

        assert _recorded_by_file(tmp_path, score) == {'weak.py': 0.0}

    @pytest.mark.parametrize(
        ('file_path', 'expected'),
        [('good.py', 50.0), ('broken.py', None), ('pardoned.py', None)],
    )
    def it_records_a_score_only_for_files_with_a_verdict(
        self, tmp_path: Path, mixed_verdicts_score: MutationScore, file_path: str, expected: float | None
    ) -> None:
        assert _recorded_by_file(tmp_path, mixed_verdicts_score)[file_path] == expected


@pytest.mark.small
class DescribeHtmlPerFileScore:
    def it_leaves_files_without_a_score_out_of_the_bar_chart(self, mixed_verdicts_score: MutationScore) -> None:
        assert _file_chart(mixed_verdicts_score) == (['good.py'], [50.0])

    def it_lists_a_file_without_a_score_as_n_a_with_its_error_count(self, mixed_verdicts_score: MutationScore) -> None:
        html = HtmlReporter().to_html(mixed_verdicts_score)

        assert '<li>broken.py: n/a (2 errored)</li>' in html

    def it_lists_a_file_with_nothing_eligible_as_n_a_without_an_error_count(
        self, mixed_verdicts_score: MutationScore
    ) -> None:
        html = HtmlReporter().to_html(mixed_verdicts_score)

        assert '<li>pardoned.py: n/a</li>' in html

    def it_lists_every_file_of_a_failed_run_as_n_a(self, all_errored_score: MutationScore) -> None:
        html = HtmlReporter().to_html(all_errored_score)

        assert '<li>a.py: n/a (1 errored)</li>' in html
        assert '<li>b.py: n/a (1 errored)</li>' in html

    def it_sorts_scored_files_from_lowest_to_highest_score(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [
                make_result(GremlinResultStatus.ZAPPED, file_path='high.py'),
                make_result(GremlinResultStatus.ZAPPED, file_path='mid.py'),
                make_result(GremlinResultStatus.SURVIVED, file_path='mid.py'),
                make_result(GremlinResultStatus.SURVIVED, file_path='low.py'),
            ]
        )

        assert _file_chart(score) == (['low.py', 'mid.py', 'high.py'], [0.0, 50.0, 100.0])

    def it_keeps_a_file_scoring_zero_percent_in_the_bar_chart(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.SURVIVED, file_path='weak.py')])

        assert _file_chart(score) == (['weak.py'], [0.0])

    def it_does_not_list_a_scored_file_as_n_a(self, mixed_verdicts_score: MutationScore) -> None:
        html = HtmlReporter().to_html(mixed_verdicts_score)

        assert '<li>good.py:' not in html

    def it_draws_no_bars_for_a_failed_run(self, all_errored_score: MutationScore) -> None:
        assert _file_chart(all_errored_score) == ([], [])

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
