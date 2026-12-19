"""Tests for history management utilities."""

from __future__ import annotations

import json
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

    def it_records_the_evaluation_counts_and_status_of_a_partial_run(
        self, make_result: MakeResult, tmp_path: Path
    ) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.ERROR),
        ]

        entry = self._append_one(MutationScore.from_results(results), tmp_path)

        assert (entry['status'], entry['eligible'], entry['evaluated'], entry['errors'], entry['completeness']) == (
            'partial',
            4,
            2,
            2,
            50.0,
        )

    def it_keeps_the_conservative_score_of_a_partial_run(self, make_result: MakeResult, tmp_path: Path) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.ERROR)]

        entry = self._append_one(MutationScore.from_results(results), tmp_path)

        assert entry['score'] == 50.0

    def it_records_a_complete_run_as_complete(self, make_result: MakeResult, tmp_path: Path) -> None:
        entry = self._append_one(MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)]), tmp_path)

        assert (entry['status'], entry['completeness']) == ('complete', 100.0)

    def it_leaves_the_score_out_of_a_failed_run_but_keeps_its_diagnostics(
        self, make_result: MakeResult, tmp_path: Path
    ) -> None:
        results = [make_result(GremlinResultStatus.ERROR) for _ in range(3)]

        entry = self._append_one(MutationScore.from_results(results), tmp_path)

        assert (entry['score'], entry['status'], entry['eligible'], entry['evaluated'], entry['errors']) == (
            None,
            'failed',
            3,
            0,
            3,
        )
        assert entry['completeness'] == 0.0
        assert 'timestamp' in entry
