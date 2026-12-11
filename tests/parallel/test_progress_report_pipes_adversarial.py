"""Adversarial QA findings on the progress-report pipes of the worker pools (#986, run 2).

Both are recorded as strict xfails: neither blocks #986. The first is hardening of the new drain thread, the second
is pre-existing on main in ``WorkerPool``. Removing the cause turns the xfail into a failure, so the marker goes too.
"""

from __future__ import annotations

from concurrent.futures import wait
import multiprocessing
from pathlib import Path
import struct
import sys
import time

import pytest

from pytest_gremlins.parallel.persistent_pool import _ProgressChannel
from pytest_gremlins.parallel.pool import WorkerPool
from tests.parallel.test_persistent_pool_adversarial import run_instantly

MORE_START_REPORTS_THAN_A_PIPE_HOLDS = 3000
SECONDS_TO_FINISH_INSTANT_GREMLINS = 15


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='writes raw POSIX bytes to the pipe fd')
@pytest.mark.xfail(
    strict=True,
    reason='hardening: _drain catches only EOFError and OSError, so an undecodable frame ends the thread for good',
)
def it_keeps_draining_after_a_frame_that_does_not_unpickle() -> None:
    channel = _ProgressChannel(multiprocessing.get_context('spawn'))
    try:
        payload = b'not a pickle'
        channel.sender.write_raw_bytes(struct.pack('!i', len(payload)) + payload)
        time.sleep(0.3)
        channel.sender.send(('start', 'g0', 1, 0.0, None))
        time.sleep(0.3)

        assert channel.take() == [('start', 'g0', 1, 0.0, None)]
    finally:
        channel.close()


@pytest.mark.medium
@pytest.mark.xfail(
    strict=True,
    reason='pre-existing on main: WorkerPool workers block on a full start-report queue nobody services',
)
def it_finishes_gremlins_submitted_to_the_worker_pool_without_servicing(tmp_path: Path) -> None:
    with WorkerPool(max_workers=1, worker_target=run_instantly) as pool:
        futures = [
            pool.submit(f'g{n}', ['unused'], str(tmp_path), None, {})
            for n in range(MORE_START_REPORTS_THAN_A_PIPE_HOLDS)
        ]
        done, _ = wait(futures, timeout=SECONDS_TO_FINISH_INSTANT_GREMLINS)
        finished = len(done)
        pool._abandon_workers()

    assert finished == MORE_START_REPORTS_THAN_A_PIPE_HOLDS
