"""Adversarial QA run 3 findings for #1089: the history.json write keeps symlinks, file modes and read-only dirs intact.

The atomic write tried in 1caf2f7 broke these and was backed out; the tests pin the in-place write.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import sys
from typing import (
    TYPE_CHECKING,
)

import pytest

from pytest_gremlins.reporting.history import append_history_entry
from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_gremlins.reporting.results import GremlinResult

posix_only = pytest.mark.skipif(sys.platform == 'win32', reason='POSIX file modes do not exist on Windows')


@pytest.mark.medium
class DescribeHistoryInPlaceWriteAdversarial:
    @posix_only
    def it_keeps_the_permissions_of_an_existing_history_file(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('[]', encoding='utf-8')
        history_path.chmod(0o644)

        append_history_entry(tmp_path, score, history_path=history_path)

        assert stat.S_IMODE(history_path.stat().st_mode) == 0o644

    @posix_only
    def it_creates_a_new_history_file_with_umask_permissions(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        old_umask = os.umask(0o022)
        try:
            append_history_entry(tmp_path, score, history_path=history_path)
        finally:
            os.umask(old_umask)

        assert stat.S_IMODE(history_path.stat().st_mode) == 0o644

    def it_writes_through_a_symlinked_history_file_to_its_target(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        store = tmp_path / 'store'
        store.mkdir()
        target = store / 'history.json'
        target.write_text('[]', encoding='utf-8')
        report_dir = tmp_path / 'report'
        report_dir.mkdir()
        history_path = report_dir / 'history.json'
        history_path.symlink_to(target)

        append_history_entry(tmp_path, score, history_path=history_path)

        assert len(json.loads(target.read_text(encoding='utf-8'))) == 1

    def it_appends_to_a_writable_history_file_in_a_read_only_directory(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        report_dir = tmp_path / 'report'
        report_dir.mkdir()
        history_path = report_dir / 'history.json'
        history_path.write_text('[]', encoding='utf-8')
        report_dir.chmod(0o555)
        try:
            append_history_entry(tmp_path, score, history_path=history_path)
        finally:
            report_dir.chmod(0o755)

        assert len(json.loads(history_path.read_text(encoding='utf-8'))) == 1

    def it_reports_the_write_error_when_a_corrupt_history_file_is_read_only(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('not json', encoding='utf-8')
        history_path.chmod(0o444)

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, tmp_path / 'index.html')

        assert len(caplog.records) == 1
        assert caplog.records[0].getMessage().startswith('Failed to persist history')
