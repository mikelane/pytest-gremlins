"""Adversarial QA findings for #1089: history.json failure shapes the branch does not cover."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
)

import pytest

from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_gremlins.reporting.results import GremlinResult


@pytest.mark.medium
class DescribeHistoryNoticeAdversarial:
    def it_logs_one_notice_when_history_is_corrupt_json_and_cannot_be_written(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        output_path = tmp_path / 'index.html'
        history_path = tmp_path / 'history.json'
        history_path.write_text('not json', encoding='utf-8')
        original_write_text = Path.write_text

        def _write_text(self: Path, *args: Any, **kwargs: Any) -> int:
            if self == history_path:
                raise PermissionError(13, 'Permission denied', str(history_path))
            return original_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, 'write_text', _write_text)

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, output_path)

        assert len(caplog.records) == 1
        assert output_path.exists()

    def it_names_the_write_error_as_the_cause_of_the_one_notice(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('not json', encoding='utf-8')
        original_write_text = Path.write_text

        def _write_text(self: Path, *args: Any, **kwargs: Any) -> int:
            if self == history_path:
                raise PermissionError(13, 'Permission denied', str(history_path))
            return original_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, 'write_text', _write_text)

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, tmp_path / 'index.html')

        record = caplog.records[0]
        assert str(history_path) in record.getMessage()
        assert record.exc_info is not None
        assert isinstance(record.exc_info[1], PermissionError)

    def it_writes_the_report_when_history_is_json_nested_too_deeply_to_decode(
        self, make_result: Callable[..., GremlinResult], tmp_path: Path
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        output_path = tmp_path / 'index.html'
        (tmp_path / 'history.json').write_text('[' * 100_000, encoding='utf-8')

        HtmlReporter().write_report(score, output_path)

        assert output_path.exists()
