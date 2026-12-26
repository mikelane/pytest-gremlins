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
from pytest_gremlins.parallel import pool as pool_module
from pytest_gremlins.parallel.fork_server import TEMPLATE_START_SECONDS
from pytest_gremlins.parallel.pool import (
    StartReport,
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


TIMEOUT_SECONDS = 30
GRACE_SECONDS = 1


class _PoolThatRebuildsNothing(_PoolThatRunsNothing):
    @override
    def _start_executor(self) -> None:
        self._executor = StandInExecutor()


def _pool_with_jobs(*gremlin_ids: str) -> WorkerPool:
    pool = _PoolThatRebuildsNothing(max_workers=1, timeout=TIMEOUT_SECONDS, grace_seconds=GRACE_SECONDS)
    pool._executor = StandInExecutor()
    pool._reports = multiprocessing.get_context().SimpleQueue()
    for gremlin_id in gremlin_ids:
        pool.submit(gremlin_id=gremlin_id, test_command=['x'], rootdir='.', instrumented_dir=None, env_vars={})
    return pool


def _pool_with_one_job() -> WorkerPool:
    return _pool_with_jobs('g1')


@pytest.mark.medium
class DescribeARepeatedStartReport:
    def it_restarts_the_deadline_from_the_workers_latest_report(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start, StartReport.DISPATCHED))
        pool.service()
        pool._reports.put(('g1', WORKER_PID, first_start + 1, StartReport.RERUN))

        pool.service()

        assert pool._jobs['g1'].started_at == first_start + 1

    def it_ignores_a_report_from_another_worker_once_the_gremlin_started(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start, StartReport.DISPATCHED))
        pool.service()
        pool._reports.put(('g1', WORKER_PID + 1, first_start + 1, StartReport.RERUN))

        pool.service()

        assert (pool._jobs['g1'].pid, pool._jobs['g1'].started_at) == (WORKER_PID, first_start)

    def it_restarts_the_deadline_only_once_per_gremlin(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start, StartReport.DISPATCHED))
        pool._reports.put(('g1', WORKER_PID, first_start + 1, StartReport.RERUN))
        pool.service()
        pool._reports.put(('g1', WORKER_PID, first_start + 2, StartReport.RERUN))

        pool.service()

        assert pool._jobs['g1'].started_at == first_start + 1

    def it_allows_one_more_restart_after_the_gremlin_is_dispatched_again(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start, StartReport.DISPATCHED))
        pool._reports.put(('g1', WORKER_PID, first_start + 1, StartReport.RERUN))
        pool.service()
        pool._executor = _ExecutorThatRunsNothing()
        WorkerPool._dispatch(pool, pool._jobs['g1'])
        pool._reports.put(('g1', WORKER_PID, first_start + 2, StartReport.DISPATCHED))
        pool._reports.put(('g1', WORKER_PID, first_start + 3, StartReport.RERUN))

        pool.service()

        assert pool._jobs['g1'].started_at == first_start + 3

    def it_restarts_the_deadline_once_for_the_template_start_and_once_for_the_rerun(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        first_start = time.monotonic()
        pool._reports.put(('g1', WORKER_PID, first_start, StartReport.DISPATCHED))
        pool._reports.put(('g1', WORKER_PID, first_start + 1, StartReport.TEMPLATE_SETTLED))
        pool._reports.put(('g1', WORKER_PID, first_start + 2, StartReport.RERUN))
        pool._reports.put(('g1', WORKER_PID, first_start + 3, StartReport.TEMPLATE_SETTLED))
        pool._reports.put(('g1', WORKER_PID, first_start + 4, StartReport.DISPATCHED))

        pool.service()

        assert pool._jobs['g1'].started_at == first_start + 2


@pytest.fixture
def no_worker_kills(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pool_module, 'kill_process_trees', lambda _pids: None)


@pytest.mark.medium
@pytest.mark.usefixtures('no_worker_kills')
class DescribeAGremlinWhoseWorkerIsStartingItsTemplate:
    def it_is_not_overdue_once_the_start_outlasts_the_timeout_and_grace(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        began = time.monotonic() - TIMEOUT_SECONDS - GRACE_SECONDS - 5
        pool._reports.put(('g1', WORKER_PID, began, StartReport.DISPATCHED))
        pool._reports.put(('g1', WORKER_PID, began, StartReport.TEMPLATE_STARTING))

        assert pool.service() == []

    def it_is_overdue_once_the_start_outlasts_the_template_start_limit_and_grace(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        began = time.monotonic() - TEMPLATE_START_SECONDS - GRACE_SECONDS - 1
        pool._reports.put(('g1', WORKER_PID, began, StartReport.DISPATCHED))
        pool._reports.put(('g1', WORKER_PID, began, StartReport.TEMPLATE_STARTING))

        assert pool.service() == ['g1']

    def it_is_timed_from_the_end_of_the_start_once_the_template_settles(self) -> None:
        pool = _pool_with_one_job()
        assert pool._reports is not None
        settled = time.monotonic() - TIMEOUT_SECONDS - GRACE_SECONDS - 1
        pool._reports.put(('g1', WORKER_PID, settled - 50, StartReport.DISPATCHED))
        pool._reports.put(('g1', WORKER_PID, settled - 50, StartReport.TEMPLATE_STARTING))
        pool._reports.put(('g1', WORKER_PID, settled, StartReport.TEMPLATE_SETTLED))

        assert pool.service() == ['g1']

    def it_is_restarted_not_scored_when_a_neighbour_hangs(self) -> None:
        pool = _pool_with_jobs('hung', 'starting')
        assert pool._reports is not None
        now = time.monotonic()
        pool._reports.put(('hung', WORKER_PID, now - TIMEOUT_SECONDS - GRACE_SECONDS - 1, StartReport.DISPATCHED))
        pool._reports.put(('starting', WORKER_PID + 1, now - TIMEOUT_SECONDS - 1, StartReport.DISPATCHED))
        pool._reports.put(('starting', WORKER_PID + 1, now - TIMEOUT_SECONDS - 1, StartReport.TEMPLATE_STARTING))

        assert pool.service() == ['hung']


@pytest.mark.small
class DescribeATimeoutResult:
    def it_never_reports_a_negative_run_time(self) -> None:
        pool = _pool_with_one_job()
        job = pool._jobs['g1']
        now = time.monotonic()
        job.started_at = now + 5

        assert pool._timeout_result(job, now).execution_time_ms == 0
