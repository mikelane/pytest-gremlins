"""Adversarial QA findings for #1089: history.json failure shapes the branch does not cover."""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_gremlins.reporting.results import GremlinResult


@pytest.mark.medium
class DescribeHistoryNoticeAdversarial:
    def it_logs_one_notice_when_history_is_corrupt_json_and_cannot_be_written(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        output_path = tmp_path / 'index.html'
        history_path = tmp_path / 'history.json'
        history_path.write_text('not json', encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, output_path)

        assert len(caplog.records) == 1
        assert output_path.exists()

    def it_names_the_write_error_as_the_cause_of_the_one_notice(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('not json', encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, tmp_path / 'index.html')

        record = caplog.records[0]
        assert str(history_path) in record.getMessage()
        exc_info = record.exc_info
        assert isinstance(exc_info, tuple)
        assert isinstance(exc_info[1], PermissionError)

    def it_writes_the_report_when_history_is_json_nested_too_deeply_to_decode(
        self, make_result: Callable[..., GremlinResult], tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        output_path = tmp_path / 'index.html'
        history_path = tmp_path / 'history.json'
        history_path.write_text('[' * 100_000, encoding='utf-8')

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, output_path)

        assert output_path.exists()
        assert [record.getMessage() for record in caplog.records] == [
            f'Could not read existing history from {history_path}, starting fresh'
        ]
        assert len(json.loads(history_path.read_text(encoding='utf-8'))) == 1

    def it_logs_one_notice_when_the_history_write_fails_after_truncating_the_file(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        prior = [{'timestamp': '2020-01-01T00:00:00+00:00', 'score': 61.5, 'by_file': {}, 'by_operator': {}}]
        history_path.write_text(json.dumps(prior), encoding='utf-8')
        failing_history_write(history_path, OSError(28, 'No space left on device', str(history_path)), leave_content='')
        output_path = tmp_path / 'index.html'

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, output_path)

        assert len(caplog.records) == 1
        assert '61.5' in output_path.read_text(encoding='utf-8')

    def it_names_the_original_os_error_as_the_cause_when_only_the_history_write_fails(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('[]', encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, tmp_path / 'index.html')

        exc_info = caplog.records[0].exc_info
        assert isinstance(exc_info, tuple)
        assert isinstance(exc_info[1], PermissionError)
