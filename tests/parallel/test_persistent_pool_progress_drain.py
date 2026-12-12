"""The batch pool drains its workers' progress reports on a thread of its own, so no worker blocks on them (#986)."""

from __future__ import annotations

from concurrent.futures import (
    Future,
    wait,
)
import multiprocessing
from pathlib import Path
import struct
import sys
import threading
import time
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.parallel.persistent_pool import (
    PersistentWorkerPool,
    _ProgressChannel,
    _ProgressReport,
)
from pytest_gremlins.parallel.pool_config import PoolConfig
from tests.parallel.test_persistent_pool_adversarial import run_instantly
from tests.parallel.watchdog_workers import (
    run_hanging_when_named_hung,
    write_raw_bytes,
)

if TYPE_CHECKING:
    from pytest_gremlins.parallel.pool import WorkerResult
    from pytest_gremlins.parallel.pool_config import StartMethod

DRAIN_THREAD_NAME = 'pytest-gremlins-progress-drain'
HARD_DEADLINE_SECONDS = 40
MORE_THAN_A_PIPE_HOLDS = 5000


def _drain_threads() -> list[threading.Thread]:
    return [thread for thread in threading.enumerate() if thread.name == DRAIN_THREAD_NAME]


def _wait_until(condition: object, seconds: float = 10.0) -> bool:
    assert callable(condition)
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return bool(condition())


def _collect(channel: _ProgressChannel, taken: list[_ProgressReport]) -> list[_ProgressReport]:
    taken.extend(channel.take())
    return taken


def _report(n: int) -> _ProgressReport:
    return ('start', f'g{n}', 1, 0.0, None)


def _send_reports(channel: _ProgressChannel, count: int) -> None:
    for n in range(count):
        channel.sender.send(_report(n))


def _service_until_done(pool: PersistentWorkerPool, future: Future[list[WorkerResult]]) -> None:
    deadline = time.monotonic() + HARD_DEADLINE_SECONDS
    while not future.done() and time.monotonic() < deadline:
        pool.service()
        wait([future], timeout=0.2)


@pytest.mark.medium
class DescribeAProgressChannel:
    def it_keeps_every_report_sent_while_nobody_takes_them(self) -> None:
        channel = _ProgressChannel(multiprocessing.get_context())
        try:
            _send_reports(channel, MORE_THAN_A_PIPE_HOLDS)
            taken: list[_ProgressReport] = []
            _wait_until(lambda: len(_collect(channel, taken)) >= MORE_THAN_A_PIPE_HOLDS)
        finally:
            channel.close()

        assert [report[1] for report in taken] == [f'g{n}' for n in range(MORE_THAN_A_PIPE_HOLDS)]

    def it_stops_its_thread_when_closed(self) -> None:
        channel = _ProgressChannel(multiprocessing.get_context())

        channel.close()

        assert _wait_until(lambda: not channel.is_draining())

    def it_warns_when_its_pipe_fails_before_it_is_closed(self, caplog: pytest.LogCaptureFixture) -> None:
        channel = _ProgressChannel(multiprocessing.get_context())
        caplog.set_level('WARNING', logger='pytest_gremlins.parallel.persistent_pool')

        channel.sender.connection.close()  # the reader reaches EOF, as when the pipe breaks

        assert _wait_until(lambda: not channel.is_draining())
        assert 'progress report pipe closed unexpectedly' in caplog.text
        channel.close()

    def it_does_not_warn_when_closed(self, caplog: pytest.LogCaptureFixture) -> None:
        channel = _ProgressChannel(multiprocessing.get_context())
        caplog.set_level('WARNING', logger='pytest_gremlins.parallel.persistent_pool')

        channel.close()

        assert _wait_until(lambda: not channel.is_draining())
        assert 'unexpectedly' not in caplog.text

    def it_returns_nothing_once_closed(self) -> None:
        channel = _ProgressChannel(multiprocessing.get_context())
        channel.sender.send(_report(0))
        assert _wait_until(channel.has_reports)

        channel.close()

        assert channel.take() == []

    @pytest.mark.skipif(sys.platform == 'win32', reason='writes raw POSIX bytes to the pipe fd')
    def it_closes_without_hanging_on_a_message_cut_short_by_a_dying_worker(self) -> None:
        channel = _ProgressChannel(multiprocessing.get_context())
        write_raw_bytes(channel.sender, struct.pack('!i', 100) + b'cut short')
        time.sleep(0.2)

        started = time.monotonic()
        channel.close()

        assert time.monotonic() - started < 5
        assert _wait_until(lambda: not channel.is_draining())


START_METHODS = [
    pytest.param(
        method,
        marks=pytest.mark.skipif(method == 'fork' and sys.platform == 'darwin', reason='fork is unsafe on macOS'),
    )
    for method in ('spawn', 'forkserver', 'fork')
    if method in multiprocessing.get_all_start_methods()
]


@pytest.mark.medium
class DescribeADrainingPool:
    def it_runs_one_drain_thread_while_it_is_open_and_none_after(self) -> None:
        before = len(_drain_threads())
        with PersistentWorkerPool(max_workers=1, worker_target=run_instantly):
            assert len(_drain_threads()) == before + 1

        assert _wait_until(lambda: len(_drain_threads()) == before)

    def it_replaces_the_drain_thread_when_it_replaces_the_executor(self, tmp_path: Path) -> None:
        before = set(_drain_threads())
        with PersistentWorkerPool(
            max_workers=1, timeout=1, grace_seconds=0.5, worker_target=run_hanging_when_named_hung
        ) as pool:
            (first_thread,) = set(_drain_threads()) - before
            future = pool.submit_batch(
                gremlin_ids=['hung'],
                test_command=['0'],
                rootdir=str(tmp_path),
                instrumented_dir=None,
                env_vars={},
            )
            _service_until_done(pool, future)
            replacements = set(_drain_threads()) - before

        assert future.done()
        assert not first_thread.is_alive()
        assert len(replacements) == 1
        assert first_thread not in replacements
        assert _wait_until(lambda: not any(thread.is_alive() for thread in replacements))

    @pytest.mark.parametrize('start_method', START_METHODS)
    def it_finishes_a_large_batch_nobody_services_under_every_start_method(
        self, start_method: StartMethod, tmp_path: Path
    ) -> None:
        config = PoolConfig(max_workers=1, start_method=start_method, warmup=False)
        gremlin_ids = [f'g{n}' for n in range(1500)]
        with PersistentWorkerPool(config=config, worker_target=run_instantly) as pool:
            future = pool.submit_batch(
                gremlin_ids=gremlin_ids,
                test_command=['unused'],
                rootdir=str(tmp_path),
                instrumented_dir=None,
                env_vars={},
            )
            done, _ = wait([future], timeout=HARD_DEADLINE_SECONDS)

        assert future in done
