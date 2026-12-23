"""The record directory's cleanup must not change a gremlin's verdict (adversarial QA, #1299).

On main a gremlin run made no temporary directory, so nothing after the subprocess could fail. ``run_and_score`` now
removes a ``TemporaryDirectory`` after every run without ``ignore_cleanup_errors``; on Windows a file that is still
held (an antivirus scan, a child the kill has not reaped yet) makes that removal raise ``PermissionError``. The error
replaces the verdict: callers turn it into ERROR, and a timeout's ``TimeoutExpired`` is masked by it.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from pytest_gremlins.parallel.run_scoring import run_and_score
from pytest_gremlins.reporting.results import GremlinResultStatus

_real_rmdir = os.rmdir
_real_unlink = os.unlink


def _locked_rmdir(path: str, *, dir_fd: int | None = None) -> None:
    """Refuse to remove the record directory, as Windows does while a file in it is still held."""
    if 'pytest_gremlins_failure_' in str(path):
        raise PermissionError(32, 'The process cannot access the file because it is being used by another process')
    _real_rmdir(path, dir_fd=dir_fd)


def _linux_unlink(path: str, *, dir_fd: int | None = None) -> None:
    """Refuse to unlink a directory with ``IsADirectoryError``, as Linux does (macOS raises ``PermissionError``)."""
    if Path(path).is_dir():
        raise IsADirectoryError(21, 'Is a directory', path)
    _real_unlink(path, dir_fd=dir_fd)


@pytest.mark.medium
class DescribeRecordDirectoryCleanup:
    def it_keeps_a_kill_when_the_record_directory_cannot_be_removed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(os, 'rmdir', _locked_rmdir)
        command = [sys.executable, '-c', 'import sys; sys.exit(1)']

        scored = run_and_score(command, cwd=str(tmp_path), env=dict(os.environ), timeout=30)

        assert scored.status == GremlinResultStatus.ZAPPED

    def it_keeps_a_timeout_when_the_record_directory_cannot_be_removed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(os, 'rmdir', _locked_rmdir)
        command = [sys.executable, '-c', 'import time; time.sleep(30)']

        with pytest.raises(subprocess.TimeoutExpired):
            run_and_score(command, cwd=str(tmp_path), env=dict(os.environ), timeout=0.5)

    def it_keeps_a_kill_when_unlink_of_a_directory_raises_is_a_directory_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # CPython 3.11's TemporaryDirectory cleanup recurses without end on this pair of errors (CI, Linux).
        monkeypatch.setattr(os, 'rmdir', _locked_rmdir)
        monkeypatch.setattr(os, 'unlink', _linux_unlink)
        command = [sys.executable, '-c', 'import sys; sys.exit(1)']

        scored = run_and_score(command, cwd=str(tmp_path), env=dict(os.environ), timeout=30)

        assert scored.status == GremlinResultStatus.ZAPPED
