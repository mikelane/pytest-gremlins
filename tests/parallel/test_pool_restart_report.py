"""A worker that runs a gremlin again in a fresh process after a forked attempt restarts the gremlin's deadline (#1326).

The worker reports each start on the start-report queue, and the parent's watchdog times the gremlin from its
latest report. A forked attempt that is discarded (its template died, or a signal ended it) is followed by a fresh
run with a full time limit of its own, so the parent must not kill the worker on the first attempt's clock.
"""

from __future__ import annotations

from concurrent.futures import Future
import multiprocessing
import time
from typing import (
    TYPE_CHECKING,
    TypeVar,
)

import pytest

from pytest_gremlins._typing_compat import override
from pytest_gremlins.parallel.pool import (
    WorkerPool,
    _Job,
)
from tests.parallel.executor_stand_ins import StandInExecutor

if TYPE_CHECKING:
    from collections.abc import Callable

T = TypeVar('T')

WORKER_PID = 4_000_000
"""A pid no process has; the reports never make the gremlin overdue, so nothing is ever signalled."""


class _PoolThatRunsNothing(WorkerPool):
    @override
    def _dispatch(self, job: _Job) -> None:  # noqa: ARG002 - the override runs no gremlin
        return


class _ExecutorThatRunsNothing(StandInExecutor):
    @override
    def submit(self, fn: Callable[..., T], /, *args: object, **kwargs: object) -> Future[T]:  # noqa: ARG002
        return Future()


def _pool_with_one_job() -> WorkerPool:
    pool = _PoolThatRunsNothing(max_workers=1, timeout=30, grace_seconds=1)
    pool._executor = StandInExecutor()
    pool._reports = multiprocessing.get_context().SimpleQueue()
    pool.submit(gremlin_id='g1', test_command=['x'], rootdir='.', instrumented_dir=None, env_vars={})
    return pool


@pytest.mark.medium
class DescribeARepeatedStartReport:
    def it_restarts_the_deadline_from_the_workers_latest_report(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start))
        pool.service()
        pool._reports.put(('g1', WORKER_PID, first_start + 1))

        pool.service()

        assert pool._jobs['g1'].started_at == first_start + 1

    def it_ignores_a_report_from_another_worker_once_the_gremlin_started(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start))
        pool.service()
        pool._reports.put(('g1', WORKER_PID + 1, first_start + 1))

        pool.service()

        assert (pool._jobs['g1'].pid, pool._jobs['g1'].started_at) == (WORKER_PID, first_start)

    def it_restarts_the_deadline_only_once_per_gremlin(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start))
        pool._reports.put(('g1', WORKER_PID, first_start + 1))
        pool.service()
        pool._reports.put(('g1', WORKER_PID, first_start + 2))

        pool.service()

        assert pool._jobs['g1'].started_at == first_start + 1

    def it_allows_one_more_restart_after_the_gremlin_is_dispatched_again(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start))
        pool._reports.put(('g1', WORKER_PID, first_start + 1))
        pool.service()
        pool._executor = _ExecutorThatRunsNothing()
        WorkerPool._dispatch(pool, pool._jobs['g1'])
        pool._reports.put(('g1', WORKER_PID, first_start + 2))
        pool._reports.put(('g1', WORKER_PID, first_start + 3))

        pool.service()

        assert pool._jobs['g1'].started_at == first_start + 3
