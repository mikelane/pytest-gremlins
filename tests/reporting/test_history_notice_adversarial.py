"""Adversarial QA findings for #1089: history.json failure shapes the branch does not cover."""

from __future__ import annotations

import json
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

    def it_logs_one_notice_when_the_history_write_fails_after_truncating_the_file(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        prior = [{'timestamp': '2020-01-01T00:00:00+00:00', 'score': 61.5, 'by_file': {}, 'by_operator': {}}]
        history_path.write_text(json.dumps(prior), encoding='utf-8')
        original_write_text = Path.write_text

        def _write_text(self: Path, *args: Any, **kwargs: Any) -> int:
            if self == history_path:
                original_write_text(self, '', encoding='utf-8')
                raise OSError(28, 'No space left on device', str(history_path))
            return original_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, 'write_text', _write_text)
        output_path = tmp_path / 'index.html'

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, output_path)

        assert len(caplog.records) == 1
        assert '61.5' in output_path.read_text(encoding='utf-8')

    def it_names_the_original_os_error_as_the_cause_when_only_the_history_write_fails(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('[]', encoding='utf-8')
        original_write_text = Path.write_text

        def _write_text(self: Path, *args: Any, **kwargs: Any) -> int:
            if self == history_path:
                raise PermissionError(13, 'Permission denied', str(history_path))
            return original_write_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, 'write_text', _write_text)

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, tmp_path / 'index.html')

        assert caplog.records[0].exc_info is not None
        assert isinstance(caplog.records[0].exc_info[1], PermissionError)
