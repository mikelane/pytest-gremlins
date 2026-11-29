"""A healthy but slow ``ps`` (6 s on a loaded box) still finds the descendants (regression guard for #1094 / #980)."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

import pytest

from pytest_gremlins.parallel import worker_kill
from pytest_gremlins.parallel.pool import kill_workers_and_their_trees

SLOW_PS_SECONDS = 6.0
"""Under the old 10 s timeout this listing succeeded; the shared budget gives the PATH ps only 5 s."""


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.medium
class DescribeAHealthyButSlowPs:
    def it_still_kills_the_test_command_below_a_worker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        clock = _FakeClock()
        sent: list[int] = []
        monkeypatch.setattr(worker_kill, '_clock', clock)
        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', False)
        monkeypatch.setattr(worker_kill, 'PROC_ROOT', Path('/nonexistent/proc'))
        monkeypatch.setattr(worker_kill, '_groups_to_signal', lambda _root, _descendants: set())
        monkeypatch.setattr(os, 'kill', lambda pid, _signal: sent.append(pid))

        def slow_ps(command: list[str], timeout: float, **_kwargs: object) -> subprocess.CompletedProcess[str]:
            if timeout < SLOW_PS_SECONDS:
                clock.now += timeout
                raise subprocess.TimeoutExpired(command, timeout)
            clock.now += SLOW_PS_SECONDS
            return subprocess.CompletedProcess(command, 0, stdout='100 1\n101 100\n')

        monkeypatch.setattr(subprocess, 'run', slow_ps)

        kill_workers_and_their_trees({100})

        assert 101 in sent
