"""A history write that fails partway leaves the saved history on disk (#1104)."""

from __future__ import annotations

import json
import logging
from typing import (
    TYPE_CHECKING,
    Any,
)

import pytest

from pytest_gremlins.reporting.history import (
    HistoryWriteError,
    append_history_entry,
)
from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_gremlins.reporting.results import GremlinResult


def _entry(score: float) -> dict[str, Any]:
    return {'timestamp': '2020-01-01T00:00:00+00:00', 'score': score, 'by_file': {}, 'by_operator': {}}


@pytest.mark.medium
class DescribeHistoryFailedWrite:
    def it_keeps_the_prior_entries_on_disk_when_the_write_fails_partway(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text(json.dumps([_entry(61.5)]), encoding='utf-8')
        failing_history_write(history_path, OSError(28, 'No space left on device', str(history_path)), leave_content='')

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, tmp_path / 'index.html')

        assert json.loads(history_path.read_text(encoding='utf-8')) == [_entry(61.5)]
        assert len(caplog.records) == 1

    def it_leaves_no_temporary_file_behind_when_the_write_fails(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text(json.dumps([_entry(61.5)]), encoding='utf-8')
        failing_history_write(history_path, OSError(28, 'No space left on device', str(history_path)), leave_content='')

        with pytest.raises(HistoryWriteError):
            append_history_entry(tmp_path, score, history_path=history_path)

        assert sorted(p.name for p in tmp_path.iterdir()) == ['history.json']
