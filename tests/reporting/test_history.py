"""Tests for history management utilities."""

from __future__ import annotations

from datetime import datetime
import json
import logging
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.history import (
    append_history_entry,
    load_history,
)
from pytest_gremlins.reporting.results import (
    GremlinResultStatus,
)
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_gremlins.reporting.history import HistoryEntry
    from tests.reporting.fixture_types import MakeResult


@pytest.mark.medium
class DescribeLoadHistory:
    def it_returns_empty_list_when_file_does_not_exist(self, tmp_path: Path) -> None:
        assert load_history(tmp_path / 'missing.json') == []


@pytest.mark.medium
class DescribeLoadHistoryFileIO:
    def it_returns_entries_from_valid_file(self, tmp_path: Path) -> None:
        history_file = tmp_path / 'history.json'
        history_file.write_text(json.dumps([{'score': 100.0}]), encoding='utf-8')
        assert load_history(history_file) == [{'score': 100.0}]

    def it_returns_empty_list_when_file_is_corrupt(self, tmp_path: Path) -> None:
        corrupt = tmp_path / 'history.json'
        corrupt.write_text('not valid json', encoding='utf-8')
        assert load_history(corrupt) == []

    def it_returns_empty_list_when_the_top_level_is_not_a_list(self, tmp_path: Path) -> None:
        history_file = tmp_path / 'history.json'
        history_file.write_text(json.dumps({'score': 100.0}), encoding='utf-8')

        assert load_history(history_file) == []

    def it_warns_naming_the_file_when_the_top_level_is_not_a_list(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        history_file = tmp_path / 'history.json'
        history_file.write_text(json.dumps({'score': 100.0}), encoding='utf-8')

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            load_history(history_file)

        assert [record.getMessage() for record in caplog.records] == [
            f'History file {history_file} does not hold a JSON list, so it is treated as empty'
        ]


@pytest.mark.medium
class DescribeAppendHistoryEntryCorruptRecovery:
    def it_starts_fresh_when_existing_file_is_corrupt(self, make_result: MakeResult, tmp_path: Path) -> None:
        corrupt = tmp_path / 'history.json'
        corrupt.write_text('not valid json', encoding='utf-8')
        results = [make_result(GremlinResultStatus.ZAPPED)]
        score = MutationScore.from_results(results)
        append_history_entry(rootdir=tmp_path, score=score, history_path=corrupt)
        entries = json.loads(corrupt.read_text(encoding='utf-8'))
        assert len(entries) == 1
        assert entries[0]['score'] == 100.0


@pytest.mark.medium
class DescribeAppendHistoryEntryEvaluation:
    """A history entry records how much of the run reached a verdict, and leaves a failed run's score out."""

    @staticmethod
    def _append_one(score: MutationScore, tmp_path: Path) -> HistoryEntry:
        history_path = tmp_path / 'history.json'
        append_history_entry(rootdir=tmp_path, score=score, history_path=history_path)
        entries: list[HistoryEntry] = json.loads(history_path.read_text(encoding='utf-8'))
        return entries[0]

    def it_records_the_score_evaluation_counts_and_status_of_a_partial_run(
        self, make_result: MakeResult, tmp_path: Path
    ) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
            make_result(GremlinResultStatus.ERROR),
        ]

        entry = self._append_one(MutationScore.from_results(results), tmp_path)

        assert (
            entry['score'],
            entry['evaluation_status'],
            entry['eligible'],
            entry['evaluated'],
            entry['error'],
            entry['completeness'],
        ) == (50.0, 'partial', 4, 3, 1, 75.0)

    def it_records_a_complete_run_with_its_score_and_full_completeness(
        self, make_result: MakeResult, tmp_path: Path
    ) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.SURVIVED)]

        entry = self._append_one(MutationScore.from_results(results), tmp_path)

        assert (
            entry['score'],
            entry['evaluation_status'],
            entry['eligible'],
            entry['evaluated'],
            entry['error'],
            entry['completeness'],
        ) == (50.0, 'complete', 2, 2, 0, 100.0)

    def it_leaves_the_score_out_of_a_failed_run_but_keeps_its_diagnostics(
        self, make_result: MakeResult, tmp_path: Path
    ) -> None:
        results = [
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.ERROR),
        ]

        entry = self._append_one(MutationScore.from_results(results), tmp_path)

        assert (
            entry['score'],
            entry['evaluation_status'],
            entry['eligible'],
            entry['evaluated'],
            entry['error'],
            entry['completeness'],
        ) == (None, 'failed', 3, 0, 3, 0.0)

    def it_records_no_completeness_when_nothing_was_eligible(self, make_result: MakeResult, tmp_path: Path) -> None:
        pardoned = make_result(GremlinResultStatus.PARDONED, pardon_reason='generated code')

        entry = self._append_one(MutationScore.from_results([pardoned]), tmp_path)

        assert (entry['score'], entry['evaluation_status'], entry['eligible'], entry['completeness']) == (
            None,
            'no_eligible_gremlins',
            0,
            None,
        )

    def it_keeps_a_parseable_timestamp_on_a_failed_run(self, make_result: MakeResult, tmp_path: Path) -> None:
        entry = self._append_one(MutationScore.from_results([make_result(GremlinResultStatus.ERROR)]), tmp_path)

        assert datetime.fromisoformat(entry['timestamp']).tzinfo is not None

    def it_leaves_an_old_entry_without_evaluation_fields_unchanged_when_appending(
        self, make_result: MakeResult, tmp_path: Path
    ) -> None:
        history_path = tmp_path / 'history.json'
        old_entry = {'timestamp': '2026-01-01T00:00:00+00:00', 'score': 80.0, 'by_file': {}, 'by_operator': {}}
        history_path.write_text(json.dumps([old_entry]), encoding='utf-8')

        append_history_entry(
            rootdir=tmp_path,
            score=MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)]),
            history_path=history_path,
        )

        entries = load_history(history_path)
        assert (entries[0], entries[1]['evaluation_status']) == (old_entry, 'complete')


@pytest.mark.medium
class DescribeAppendHistoryEntryKeepsUnroundedNumbers:
    """The history stores unrounded numbers, like the JSON report, so a run with a survivor never reads 100."""

    def it_stores_a_score_below_100_for_a_run_with_a_survivor(self, make_result: MakeResult, tmp_path: Path) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED) for _ in range(24999)]
        results.append(make_result(GremlinResultStatus.SURVIVED))
        score = MutationScore.from_results(results)

        history_path = append_history_entry(rootdir=tmp_path, score=score, history_path=tmp_path / 'history.json')

        assert load_history(history_path)[-1]['score'] == score.reported_score

    def it_stores_a_file_percentage_below_100_for_a_file_with_a_survivor(
        self, make_result: MakeResult, tmp_path: Path
    ) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED, file_path='big.py') for _ in range(24999)]
        results.append(make_result(GremlinResultStatus.SURVIVED, file_path='big.py'))
        score = MutationScore.from_results(results)

        history_path = append_history_entry(rootdir=tmp_path, score=score, history_path=tmp_path / 'history.json')

        assert load_history(history_path)[-1]['by_file']['big.py'] == score.by_file()['big.py'].percentage
