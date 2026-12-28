"""A WorkerPool's drain thread and executor rebuilds leave no start-report drain thread behind (issue #1138).

A worker writes one start report per gremlin into a pipe, and a pipe write blocks once it is full.
``service()`` reads that pipe, but a caller that only waits on its futures never calls it, so the
workers block on the write and their gremlins never finish. The channel drains on a daemon thread
and is closed on shutdown and on every executor rebuild.
"""

from __future__ import annotations

from concurrent.futures import wait
import multiprocessing
from pathlib import Path
import struct
import sys
import threading
import time
import types

import pytest

from pytest_gremlins.parallel import pool as pool_module
from pytest_gremlins.parallel.pool import (
    DRAIN_THREAD_NAME,
    WorkerPool,
    WorkerResult,
)
from pytest_gremlins.reporting.results import GremlinResultStatus
from tests.parallel.watchdog_workers import (
    run_scripted,
    write_raw_bytes,
)

GREMLINS = 10
HARD_DEADLINE_SECONDS = 20


def _drain_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name.startswith('pytest-gremlins-')]


def _survived(
    gremlin_id: str,
    test_command: list[str],  # noqa: ARG001
    rootdir: str,  # noqa: ARG001
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """A worker target that finishes at once, so nothing but the start report can block the worker."""
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED)


def _sleep_then_survive(
    gremlin_id: str,
    test_command: list[str],  # noqa: ARG001
    rootdir: str,  # noqa: ARG001
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """A worker target that takes a second, so later gremlins are still queued when the pool shuts down."""
    time.sleep(1)
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED)


@pytest.mark.medium
class DescribeAShutdownThatDoesNotWait:
    def it_finishes_queued_gremlins_when_the_reader_closes_under_spawn(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """shutdown(wait=False) closes the start-report reader while workers still have gremlins to run.

        Under spawn those gremlins' start reports hit a closed pipe (BrokenPipeError); the report no longer
        matters once the pool is shutting down, so they must still finish.
        """
        spawn_context = multiprocessing.get_context('spawn')
        monkeypatch.setattr(pool_module, 'multiprocessing', types.SimpleNamespace(get_context=lambda: spawn_context))
        pool = WorkerPool(max_workers=1, timeout=10, worker_target=_sleep_then_survive)
        with pool:
            futures = [
                pool.submit(
                    gremlin_id=f'gremlin_{index}',
                    test_command=[],
                    rootdir=str(tmp_path),
                    instrumented_dir=None,
                    env_vars={},
                )
                for index in range(4)
            ]
            deadline = time.monotonic() + HARD_DEADLINE_SECONDS
            while not any(job.pid is not None for job in pool._jobs.values()):
                assert time.monotonic() < deadline, 'a worker never reported a start'
                pool.service()
                time.sleep(0.05)
            pool.shutdown(wait=False)
            done, unfinished = wait(futures, timeout=HARD_DEADLINE_SECONDS)

        assert not unfinished
        assert [future.result().status for future in done] == [GremlinResultStatus.SURVIVED] * 4


@pytest.mark.medium
class DescribeAWorkerPoolDrainThread:
    def it_leaves_no_drain_thread_after_shutdown(self, tmp_path: Path) -> None:
        pool = WorkerPool(max_workers=1, timeout=5, worker_target=_survived)
        pool.__enter__()
        try:
            futures = [
                pool.submit(
                    gremlin_id=f'gremlin_{index}',
                    test_command=[],
                    rootdir=str(tmp_path),
                    instrumented_dir=None,
                    env_vars={},
                )
                for index in range(GREMLINS)
            ]
            _done, unfinished = wait(futures, timeout=HARD_DEADLINE_SECONDS)
            assert not unfinished
            assert [future.result().status for future in futures] == [GremlinResultStatus.SURVIVED] * GREMLINS
        finally:
            pool.shutdown(wait=True)

        assert not any(thread.name == DRAIN_THREAD_NAME and thread.is_alive() for thread in threading.enumerate())

    def it_replaces_its_drain_thread_when_it_replaces_the_executor(self, tmp_path: Path) -> None:
        before = set(_drain_threads())
        with WorkerPool(max_workers=1, timeout=1, grace_seconds=0.5, worker_target=run_scripted) as pool:
            (first_thread,) = set(_drain_threads()) - before
            future = pool.submit(
                gremlin_id='hung',
                test_command=['3600'],
                rootdir=str(tmp_path),
                instrumented_dir=None,
                env_vars={},
            )
            deadline = time.monotonic() + HARD_DEADLINE_SECONDS
            while not future.done() and time.monotonic() < deadline:
                pool.service()
                wait([future], timeout=0.1)
            assert future.done()
            replacements = set(_drain_threads()) - before

        assert not first_thread.is_alive()
        assert len(replacements) == 1
        assert first_thread not in replacements
        assert not any(thread.is_alive() for thread in replacements)


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='writes raw POSIX bytes to the pipe fd')
class DescribeAStartReportChannelCutShort:
    def it_closes_without_hanging_on_a_message_cut_short_by_a_dying_worker(self) -> None:
        channel = pool_module._ProgressChannel()
        write_raw_bytes(channel.sender, struct.pack('!i', 100) + b'cut short')
        time.sleep(0.2)

        started = time.monotonic()
        channel.close()

        assert time.monotonic() - started < 5
        assert not channel.is_draining()
