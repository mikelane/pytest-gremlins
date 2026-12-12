"""Adversarial QA findings on the progress-report pipes of the worker pools (#986, runs 2 and 3).

The first guards the new drain thread against an undecodable frame. The second (run 3) is a strict xfail: a frame
whose pickle ends early makes unpickling raise EOFError, which the drain thread takes for a closed pipe, so it stops
for good. The third is a strict xfail: it is pre-existing on main in ``WorkerPool`` and tracked in #1138. Removing
the cause turns an xfail into a failure, so its marker goes too.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import wait
import contextlib
import multiprocessing
from pathlib import Path
import struct
import sys
import time

import pytest

from pytest_gremlins.parallel.persistent_pool import _ProgressChannel
from pytest_gremlins.parallel.pool import WorkerPool
from tests.parallel.test_persistent_pool_adversarial import run_instantly
from tests.parallel.watchdog_workers import write_raw_bytes

MORE_START_REPORTS_THAN_A_PIPE_HOLDS = 3000
SECONDS_TO_FINISH_INSTANT_GREMLINS = 15


class _StopWaiting(Exception):  # noqa: N818 - a signal to leave the pool on an error, not a failure
    pass


def _wait_until(condition: Callable[[], bool], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.02)
    return condition()


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='writes raw POSIX bytes to the pipe fd')
def it_keeps_draining_after_a_frame_that_does_not_unpickle() -> None:
    channel = _ProgressChannel(multiprocessing.get_context('spawn'))
    try:
        payload = b'not a pickle'
        write_raw_bytes(channel.sender, struct.pack('!i', len(payload)) + payload)
        channel.sender.send(('start', 'g0', 1, 0.0, None))

        assert _wait_until(channel.has_reports, seconds=SECONDS_TO_FINISH_INSTANT_GREMLINS)
        assert channel.take() == [('start', 'g0', 1, 0.0, None)]
    finally:
        channel.close()


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='writes raw POSIX bytes to the pipe fd')
@pytest.mark.xfail(
    strict=True,
    reason='hardening (run 3): unpickling a truncated pickle raises EOFError, which _drain takes for a closed pipe',
)
def it_keeps_draining_after_a_frame_whose_pickle_ends_early() -> None:
    channel = _ProgressChannel(multiprocessing.get_context('spawn'))
    try:
        payload = b'\x80\x05'
        write_raw_bytes(channel.sender, struct.pack('!i', len(payload)) + payload)
        channel.sender.send(('start', 'g0', 1, 0.0, None))

        assert _wait_until(channel.has_reports, seconds=SECONDS_TO_FINISH_INSTANT_GREMLINS)
        assert channel.take() == [('start', 'g0', 1, 0.0, None)]
    finally:
        channel.close()


@pytest.mark.medium
@pytest.mark.xfail(
    strict=True,
    reason='pre-existing on main (#1138): WorkerPool workers block on a full start-report queue nobody services',
)
def it_finishes_gremlins_submitted_to_the_worker_pool_without_servicing(tmp_path: Path) -> None:
    finished_count = 0
    with contextlib.suppress(_StopWaiting), WorkerPool(max_workers=1, worker_target=run_instantly) as pool:
        futures = [
            pool.submit(f'g{n}', ['unused'], str(tmp_path), None, {})
            for n in range(MORE_START_REPORTS_THAN_A_PIPE_HOLDS)
        ]
        done, _ = wait(futures, timeout=SECONDS_TO_FINISH_INSTANT_GREMLINS)
        finished_count = len(done)
        raise _StopWaiting  # leaving the pool on an error abandons its workers, which would never finish

    assert finished_count == MORE_START_REPORTS_THAN_A_PIPE_HOLDS
