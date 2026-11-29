"""A slow or hung ``ps`` cannot hold up the kill of an interrupted run's workers (issue #1094)."""

from __future__ import annotations

from collections.abc import (
    Callable,
    Iterator,
)
import os
from pathlib import Path
import subprocess
import sys
import time
from unittest.mock import create_autospec

import pytest

from pytest_gremlins.parallel import worker_kill
from pytest_gremlins.parallel.pool import kill_workers_and_their_trees

WORKERS = {100, 200, 300}
BUDGET_SECONDS = 10


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _FakeClock:
    fake = _FakeClock()
    monkeypatch.setattr(worker_kill, '_clock', fake)
    return fake


@pytest.fixture
def killed(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    sent: list[int] = []
    monkeypatch.setattr(worker_kill, '_IS_WINDOWS', False)
    monkeypatch.setattr(worker_kill, 'PROC_ROOT', Path('/nonexistent/proc'))
    monkeypatch.setattr(worker_kill, '_groups_to_signal', lambda _root, _descendants: set())
    monkeypatch.setattr(os, 'kill', lambda pid, _signal: sent.append(pid))
    return sent


def _hang_until_timeout(
    clock: _FakeClock, waited: list[tuple[str, float]]
) -> Callable[..., subprocess.CompletedProcess[str]]:
    def hang(command: list[str], timeout: float, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        waited.append((command[0], timeout))
        clock.now += timeout
        raise subprocess.TimeoutExpired(command, timeout)

    return hang


@pytest.mark.medium
class DescribeListingTheProcessTableOnce:
    def it_runs_ps_once_for_every_worker_and_kills_each_tree(
        self, monkeypatch: pytest.MonkeyPatch, killed: list[int]
    ) -> None:
        listing = subprocess.CompletedProcess([], 0, stdout='100 1\n101 100\n200 1\n201 200\n300 1\n301 300\n')
        run = create_autospec(subprocess.run, return_value=listing)
        monkeypatch.setattr(subprocess, 'run', run)

        kill_workers_and_their_trees(set(WORKERS))

        assert run.call_count == 1
        assert {100, 101, 200, 201, 300, 301} <= set(killed)


@pytest.mark.medium
class DescribeAHungProcessListing:
    def it_waits_no_longer_than_one_budget_across_every_worker(
        self, monkeypatch: pytest.MonkeyPatch, killed: list[int], clock: _FakeClock
    ) -> None:
        waited: list[tuple[str, float]] = []
        monkeypatch.setattr(subprocess, 'run', _hang_until_timeout(clock, waited))

        kill_workers_and_their_trees(set(WORKERS))

        assert sum(timeout for _command, timeout in waited) <= BUDGET_SECONDS
        assert set(killed) >= WORKERS

    def it_gives_a_hung_path_ps_the_whole_budget(
        self, monkeypatch: pytest.MonkeyPatch, killed: list[int], clock: _FakeClock
    ) -> None:
        waited: list[tuple[str, float]] = []
        monkeypatch.setattr(subprocess, 'run', _hang_until_timeout(clock, waited))

        kill_workers_and_their_trees({100})

        assert waited == [(worker_kill.PS_COMMAND, BUDGET_SECONDS)]
        assert set(killed) == {100}

    @pytest.mark.usefixtures('clock')
    def it_still_runs_the_fixed_path_ps_when_the_path_ps_fails_fast(
        self, monkeypatch: pytest.MonkeyPatch, killed: list[int]
    ) -> None:
        listing = subprocess.CompletedProcess([], 0, stdout='100 1\n101 100\n')
        run = create_autospec(subprocess.run, side_effect=[FileNotFoundError(worker_kill.PS_COMMAND), listing])
        monkeypatch.setattr(subprocess, 'run', run)

        kill_workers_and_their_trees({100})

        commands = [call.args[0][0] for call in run.call_args_list]
        timeouts = [call.kwargs['timeout'] for call in run.call_args_list]
        assert commands == [worker_kill.PS_COMMAND, worker_kill.FIXED_PATH_PS_COMMAND]
        assert timeouts == [BUDGET_SECONDS, BUDGET_SECONDS]
        assert {100, 101} <= set(killed)

    def it_warns_that_test_commands_may_outlive_the_run(
        self, monkeypatch: pytest.MonkeyPatch, killed: list[int], clock: _FakeClock, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(subprocess, 'run', _hang_until_timeout(clock, []))

        kill_workers_and_their_trees({100})

        assert 'may outlive the run' in caplog.text
        assert set(killed) == {100}


@pytest.fixture
def sleeping_ps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    shim = tmp_path / 'ps'
    shim.write_text('#!/bin/sh\nexec sleep 30\n')
    shim.chmod(0o755)
    monkeypatch.setenv('PATH', f'{tmp_path}{os.pathsep}{os.environ["PATH"]}')
    monkeypatch.setattr(worker_kill, 'FIXED_PATH_PS_COMMAND', str(shim))
    monkeypatch.setattr(worker_kill, 'PROC_ROOT', tmp_path / 'no-proc')
    return shim


@pytest.fixture
def sleeping_workers() -> Iterator[list[subprocess.Popen[bytes]]]:
    workers = [subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']) for _ in range(3)]
    yield workers
    for worker in workers:
        worker.kill()
        worker.wait()


@pytest.mark.large
@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX ps')
@pytest.mark.usefixtures('sleeping_ps')
class DescribeAbandoningWorkersWithARealSlowPs:
    def it_kills_every_worker_within_the_budget(
        self, monkeypatch: pytest.MonkeyPatch, sleeping_workers: list[subprocess.Popen[bytes]]
    ) -> None:
        budget_seconds = 2
        monkeypatch.setattr(worker_kill, '_TREE_WALK_BUDGET_SECONDS', budget_seconds)
        started = time.monotonic()

        kill_workers_and_their_trees({worker.pid for worker in sleeping_workers})

        elapsed = time.monotonic() - started
        assert elapsed < budget_seconds + 2
        assert [worker.wait(timeout=5) for worker in sleeping_workers] == [-9, -9, -9]
