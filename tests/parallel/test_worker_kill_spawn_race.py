"""A worker that starts a test command while its tree is being listed must not leave that command running.

``kill_process_trees`` lists the workers' descendants and only then kills them. A healthy worker that started a test
command in between left it orphaned (PPID 1), still running, in the run's own process group, where no group kill can
reach it. The stand-in worker below starts its command on SIGUSR1, which the test sends right after the listing.
"""

from __future__ import annotations

import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest

from pytest_gremlins.parallel import worker_kill
from tests.process_liveness import is_alive

_SPAWN_WAIT_SECONDS = 2
_EXIT_WAIT_SECONDS = 10
_POLL_SECONDS = 0.05

_WORKER_THAT_SPAWNS_ON_SIGUSR1 = """
import os, signal, subprocess, sys, time
from pathlib import Path

child_file, ready_file = Path(sys.argv[1]), Path(sys.argv[2])


def start_test_command(*_):
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3600)'])
    partial = child_file.with_suffix('.partial')
    partial.write_text(str(child.pid))
    os.replace(partial, child_file)


signal.signal(signal.SIGUSR1, start_test_command)
ready_file.write_text('ready')
while True:
    time.sleep(1)
"""


def _wait_for_file(path: Path, seconds: float) -> None:
    deadline = time.monotonic() + seconds
    while not path.exists() and time.monotonic() < deadline:
        time.sleep(_POLL_SECONDS)


def _still_alive_after(pid: int, seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while is_alive(pid) and time.monotonic() < deadline:
        time.sleep(_POLL_SECONDS)
    return is_alive(pid)


def _started_command_pids(child_file: Path) -> list[int]:
    return [int(path.read_text()) for path in child_file.parent.glob(child_file.name)]


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX signals and process tree')
class DescribeAWorkerThatStartsATestCommandWhileItsTreeIsListed:
    def it_leaves_no_test_command_running(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        child_file, ready_file = tmp_path / 'command.pid', tmp_path / 'worker.ready'
        worker = subprocess.Popen(
            [sys.executable, '-c', _WORKER_THAT_SPAWNS_ON_SIGUSR1, str(child_file), str(ready_file)]
        )
        _wait_for_file(ready_file, _EXIT_WAIT_SECONDS)
        list_process_table = worker_kill._children_by_parent

        def list_then_start_a_test_command(deadline: float) -> dict[int, list[int]] | None:
            table = list_process_table(deadline)
            os.kill(worker.pid, signal.SIGUSR1)
            _wait_for_file(child_file, _SPAWN_WAIT_SECONDS)
            return table

        monkeypatch.setattr(worker_kill, '_children_by_parent', list_then_start_a_test_command)
        try:
            worker_kill.kill_process_trees([worker.pid])
            worker.wait(timeout=_EXIT_WAIT_SECONDS)
            survivors = [pid for pid in _started_command_pids(child_file) if _still_alive_after(pid, 1)]
        finally:
            worker.kill()
            worker_kill.sigkill_pids(_started_command_pids(child_file))

        assert survivors == []
