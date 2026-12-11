"""A WorkerPool finishes its gremlins when the caller never calls ``service()`` (issue #1138).

A worker writes one start report per gremlin into a pipe, and a pipe write blocks once it is full.
``service()`` reads that pipe, but a caller that only waits on its futures never calls it, so the
workers block on the write and their gremlins never finish.
"""

from __future__ import annotations

from concurrent.futures import wait
from pathlib import Path

import pytest

from pytest_gremlins.parallel.pool import (
    WorkerPool,
    WorkerResult,
)
from pytest_gremlins.reporting.results import GremlinResultStatus

GREMLINS = 2500
"""More gremlins than the start-report pipe can hold, so a reporting worker blocks without a reader."""

HARD_DEADLINE_SECONDS = 30


def _survived(
    gremlin_id: str,
    test_command: list[str],  # noqa: ARG001
    rootdir: str,  # noqa: ARG001
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """A worker target that finishes at once, so nothing but the start report can block the worker."""
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED)


@pytest.mark.large
def it_finishes_gremlins_submitted_to_the_worker_pool_without_servicing(tmp_path: Path) -> None:
    pool = WorkerPool(max_workers=2, timeout=5, worker_target=_survived)
    try:
        pool.__enter__()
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
        _, unfinished = wait(futures, timeout=HARD_DEADLINE_SECONDS)
    finally:
        # Not the context manager's exit: a blocked worker makes that wait for ever, and this test has to
        # fail with a count, not hang.
        pool.shutdown(wait=False)

    assert not unfinished, f'{len(unfinished)} of {GREMLINS} gremlins never finished without service()'
    assert [future.result().status for future in futures] == [GremlinResultStatus.SURVIVED] * GREMLINS
