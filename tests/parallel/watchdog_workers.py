"""Worker functions for the pool watchdog tests; module level so spawned workers can import them."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import time
from typing import TYPE_CHECKING

from pytest_gremlins import process_tree
from pytest_gremlins.parallel.pool import (
    WorkerResult,
    report_fresh_start,
)
from pytest_gremlins.reporting.results import GremlinResultStatus

if TYPE_CHECKING:
    from pytest_gremlins.parallel.persistent_pool import _ProgressSender


def write_raw_bytes(sender: _ProgressSender, payload: bytes) -> None:
    """Write bytes to the sender's pipe with no framing, to stand in for a worker that died mid-write."""
    with sender.lock:
        os.write(sender.connection.fileno(), payload)


def run_scripted(
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Sleep as ``test_command`` says (its first item is the seconds), outside subprocess.run.

    The worker writes its pid to ``<rootdir>/<gremlin_id>.pid`` first, so tests can check it is gone later.
    """
    Path(rootdir, f'{gremlin_id}.pid').write_text(str(os.getpid()))
    seconds = float(test_command[0])
    time.sleep(seconds)
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED, execution_time_ms=seconds * 1000)


def run_raising(
    gremlin_id: str,
    test_command: list[str],  # noqa: ARG001
    rootdir: str,  # noqa: ARG001
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Raise out of the worker, as an unexpected failure outside the test run would."""
    msg = f'worker failed on {gremlin_id}'
    raise RuntimeError(msg)


def run_with_test_command(
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Start a long-lived child (a stand-in test command), record its pid, sleep ``test_command[0]`` seconds.

    Each start writes ``<rootdir>/<gremlin_id>.<child pid>.child``, so a test can check that the command of every
    attempt, including one cut short by a rebuild, is gone after the run.
    """
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3600)'])
    Path(rootdir, f'{gremlin_id}.{child.pid}.child').write_text(str(child.pid))
    seconds = float(test_command[0])
    time.sleep(seconds)
    child.kill()
    child.wait()
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED, execution_time_ms=seconds * 1000)


# Ignores SIGTERM, starts a SIGTERM-ignoring grandchild that stays in the command's process group, writes both
# pids, then hangs.
_HANGING_COMMAND = """
import os, signal, subprocess, sys, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
grandchild = subprocess.Popen([sys.executable, '-c', (
    'import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(3600)'
)])
open(sys.argv[1], 'w').write(f'{os.getpid()} {grandchild.pid}')
time.sleep(3600)
"""


def run_hanging_command_in_run_bounded(
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Run a hanging test command through ``run_bounded`` with ``test_command[0]`` seconds as its own timeout.

    The command writes ``<command pid> <grandchild pid>`` to ``<rootdir>/<gremlin_id>.pids``. Given a timeout far
    past the pool's, a TIMEOUT verdict can only come from the pool's per-gremlin deadline killing this worker.
    """
    pid_file = str(Path(rootdir, f'{gremlin_id}.pids'))
    process_tree.run_bounded(
        [sys.executable, '-c', _HANGING_COMMAND, pid_file],
        cwd=rootdir,
        env=dict(os.environ),
        timeout=float(test_command[0]),
    )
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED)


def run_hanging_when_named_hung(
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Hang outside subprocess.run when the id starts with ``hung``; else sleep ``test_command[0]`` seconds.

    Every gremlin of a batch shares one test command, so the id tells the hung one apart. Each start writes
    ``<rootdir>/<gremlin_id>.pid``.
    """
    Path(rootdir, f'{gremlin_id}.pid').write_text(str(os.getpid()))
    seconds = 3600.0 if gremlin_id.startswith('hung') else float(test_command[0])
    time.sleep(seconds)
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED, execution_time_ms=seconds * 1000)


def run_restarting(
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,  # noqa: ARG001
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Sleep the seconds ``test_command`` names, report a fresh start, then sleep again, as a fallback child does."""
    seconds = float(test_command[0])
    time.sleep(seconds)
    report_fresh_start(gremlin_id)
    time.sleep(seconds)
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED, execution_time_ms=seconds * 2000)
