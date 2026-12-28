"""A dropped WorkerPool frees its semaphores at once, never through the cyclic garbage collector (#1262).

A multiprocessing semaphore that only the cyclic collector can free is finalized whenever a collection happens to
run. When that collection runs on a thread that is inside the resource tracker, registering another semaphore or
starting a worker, the finalizer calls back into the tracker, which refuses the reentrant call and warns that the
semaphore might leak. pytest reports that warning as an unraisable exception in whatever test is running then.
"""

from __future__ import annotations

from concurrent.futures import (
    Future,
    wait,
)
import gc
from multiprocessing.synchronize import SemLock
from pathlib import Path
from typing import TYPE_CHECKING
import weakref

import pytest

from pytest_gremlins.parallel.pool import (
    WorkerPool,
    WorkerResult,
)
from tests.parallel.watchdog_workers import run_scripted

if TYPE_CHECKING:
    from collections.abc import Iterator

TIMEOUT_SECONDS = 2
GRACE_SECONDS = 0.5
FOREVER_SLEEP_SECONDS = '3600'


@pytest.fixture
def cyclic_collector_paused() -> Iterator[None]:
    """Pause the cyclic collector, so only reference counting can free what the test drops."""
    gc.collect()
    gc.disable()
    try:
        yield
    finally:
        gc.enable()


def _find_live_semaphores() -> list[SemLock]:
    return [candidate for candidate in gc.get_objects() if isinstance(candidate, SemLock)]


def _submit_sleeping_gremlin(
    pool: WorkerPool, gremlin_id: str, sleep_seconds: str, rootdir: Path
) -> Future[WorkerResult]:
    return pool.submit(
        gremlin_id=gremlin_id, test_command=[sleep_seconds], rootdir=str(rootdir), instrumented_dir=None, env_vars={}
    )


def _semaphores_alive_after_dropping_a_pool(tmp_path: Path, sleep_seconds: list[str]) -> int:
    """Run one gremlin per ``sleep_seconds`` entry, leave the pool, drop every reference, count its live semaphores.

    The pool is left right after the last future settles, with no further watchdog call, as a caller that collects
    results and then exits does.
    """
    semaphore_ids_before_pool = {id(semaphore) for semaphore in _find_live_semaphores()}
    with WorkerPool(
        max_workers=2, timeout=TIMEOUT_SECONDS, grace_seconds=GRACE_SECONDS, worker_target=run_scripted
    ) as pool:
        futures = [
            _submit_sleeping_gremlin(pool, f'gremlin-{gremlin_number}', seconds, tmp_path)
            for gremlin_number, seconds in enumerate(sleep_seconds)
        ]
        semaphores = [
            weakref.ref(semaphore)
            for semaphore in _find_live_semaphores()
            if id(semaphore) not in semaphore_ids_before_pool
        ]
        pending = set(futures)
        while pending:
            pool.service()
            _, pending = wait(pending, timeout=0.2)
    del pool, futures, pending
    return sum(semaphore() is not None for semaphore in semaphores)


@pytest.mark.medium
@pytest.mark.usefixtures('cyclic_collector_paused')
class DescribeADroppedWorkerPool:
    @pytest.mark.parametrize(
        'sleep_seconds',
        [
            pytest.param(['0'], id='one gremlin'),
            pytest.param(['0', '0', '0'], id='several gremlins'),
            pytest.param(
                [FOREVER_SLEEP_SECONDS, '0'], id='a hung gremlin that makes the watchdog replace the executor'
            ),
        ],
    )
    def it_frees_every_semaphore_it_created_without_the_cyclic_collector(
        self, tmp_path: Path, sleep_seconds: list[str]
    ) -> None:
        assert _semaphores_alive_after_dropping_a_pool(tmp_path, sleep_seconds) == 0
