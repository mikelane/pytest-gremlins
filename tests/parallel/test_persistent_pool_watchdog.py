"""A batch worker that hangs outside the test command cannot hold the run past its gremlin's deadline (#986)."""

from __future__ import annotations

from concurrent.futures import (
    Future,
    wait,
)
import logging
from pathlib import Path
import time
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.parallel.persistent_pool import PersistentWorkerPool
from pytest_gremlins.parallel.pool_config import PoolConfig
from pytest_gremlins.reporting.results import GremlinResultStatus
from tests.parallel.watchdog_workers import run_hanging_when_named_hung
from tests.process_liveness import is_alive

if TYPE_CHECKING:
    from pytest_gremlins.parallel.pool import WorkerResult

HARD_DEADLINE_SECONDS = 40
TIMEOUT_SECONDS = 2
GRACE_SECONDS = 0.5
QUICK = '0'


def _pool(max_workers: int) -> PersistentWorkerPool:
    return PersistentWorkerPool(
        max_workers=max_workers,
        timeout=TIMEOUT_SECONDS,
        grace_seconds=GRACE_SECONDS,
        worker_target=run_hanging_when_named_hung,
    )


def _submit(
    pool: PersistentWorkerPool, gremlin_ids: list[str], sleep_seconds: str, rootdir: Path
) -> Future[list[WorkerResult]]:
    return pool.submit_batch(
        gremlin_ids=gremlin_ids,
        test_command=[sleep_seconds],
        rootdir=str(rootdir),
        instrumented_dir=None,
        env_vars={},
    )


def _batches(pool: PersistentWorkerPool, futures: list[Future[list[WorkerResult]]]) -> list[list[WorkerResult]]:
    """Drive the pool's watchdog until every batch is done; fail rather than hang when one never is."""
    deadline = time.monotonic() + HARD_DEADLINE_SECONDS
    pending = set(futures)
    while pending:
        if time.monotonic() > deadline:
            pytest.fail(f'{len(pending)} batch(es) still pending after {HARD_DEADLINE_SECONDS}s: the pool hung')
        pool.service()
        _, pending = wait(pending, timeout=0.2)
    return [future.result() for future in futures]


def _scored_while_driving(pool: PersistentWorkerPool, future: Future[list[WorkerResult]]) -> list[str]:
    """Drive the watchdog until the batch is done, collecting every id ``service`` reports it scored."""
    scored: list[str] = []
    deadline = time.monotonic() + HARD_DEADLINE_SECONDS
    while not future.done() and time.monotonic() < deadline:
        scored += pool.service()
        wait([future], timeout=0.2)
    return scored


def _verdicts(results: list[WorkerResult]) -> list[tuple[str, GremlinResultStatus]]:
    return [(result.gremlin_id, result.status) for result in results]


@pytest.mark.medium
class DescribeABatchWorkerThatHangsOutsideTheTestRun:
    def it_scores_the_hung_gremlin_timeout_and_keeps_its_batch_mates(self, tmp_path: Path) -> None:
        with _pool(1) as pool:
            (results,) = _batches(pool, [_submit(pool, ['first', 'hung', 'last'], QUICK, tmp_path)])

        assert _verdicts(results) == [
            ('first', GremlinResultStatus.SURVIVED),
            ('hung', GremlinResultStatus.TIMEOUT),
            ('last', GremlinResultStatus.SURVIVED),
        ]

    def it_returns_each_gremlin_of_the_hung_batch_once(self, tmp_path: Path) -> None:
        with _pool(1) as pool:
            (results,) = _batches(pool, [_submit(pool, ['a', 'b', 'hung', 'c', 'd'], QUICK, tmp_path)])

        assert [result.gremlin_id for result in results] == ['a', 'b', 'hung', 'c', 'd']

    def it_leaves_the_verdicts_of_other_batches_unchanged(self, tmp_path: Path) -> None:
        with _pool(2) as pool:
            futures = [
                _submit(pool, ['hung', 'after'], QUICK, tmp_path),
                _submit(pool, ['other-1', 'other-2'], QUICK, tmp_path),
            ]
            hung_batch, other_batch = _batches(pool, futures)

        assert _verdicts(other_batch) == [
            ('other-1', GremlinResultStatus.SURVIVED),
            ('other-2', GremlinResultStatus.SURVIVED),
        ]
        assert _verdicts(hung_batch) == [
            ('hung', GremlinResultStatus.TIMEOUT),
            ('after', GremlinResultStatus.SURVIVED),
        ]

    def it_runs_batches_that_were_queued_behind_the_hung_one(self, tmp_path: Path) -> None:
        with _pool(1) as pool:
            futures = [_submit(pool, ['hung'], QUICK, tmp_path)]
            futures += [_submit(pool, [f'queued-{n}'], QUICK, tmp_path) for n in range(3)]
            batches = _batches(pool, futures)

        assert [result.status for batch in batches for result in batch] == [
            GremlinResultStatus.TIMEOUT,
            *[GremlinResultStatus.SURVIVED] * 3,
        ]

    def it_kills_the_hung_worker(self, tmp_path: Path) -> None:
        with _pool(2) as pool:
            _batches(pool, [_submit(pool, ['hung'], QUICK, tmp_path)])
            hung_pid = int((tmp_path / 'hung.pid').read_text())

        assert not is_alive(hung_pid)

    def it_names_the_hung_gremlin_when_service_scores_it(self, tmp_path: Path) -> None:
        with _pool(1) as pool:
            scored = _scored_while_driving(pool, _submit(pool, ['hung'], QUICK, tmp_path))

        assert scored == ['hung']


@pytest.mark.small
class DescribeServiceBeforeTheBatchPoolStarts:
    def it_returns_no_scored_gremlins(self) -> None:
        assert PersistentWorkerPool(max_workers=1).service() == []


@pytest.mark.small
class DescribeABatchWatchdogThatFails:
    def it_logs_a_warning_and_reraises(self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
        def failing_scoring(_pool: PersistentWorkerPool) -> list[str]:
            msg = 'scoring failed'
            raise RuntimeError(msg)

        monkeypatch.setattr(PersistentWorkerPool, '_score_overdue_gremlins', failing_scoring)

        with (
            PersistentWorkerPool(config=PoolConfig(max_workers=1, warmup=False)) as pool,
            pytest.raises(RuntimeError, match='scoring failed'),
        ):
            pool.service()

        assert [record.levelno for record in caplog.records] == [logging.WARNING]
        assert 'batch watchdog failed' in caplog.records[0].getMessage()
