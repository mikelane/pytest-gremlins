"""BatchExecutor ends a hung batch worker at its gremlin's deadline and finishes the run (#986)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_gremlins.parallel.batch_executor import BatchExecutor
from pytest_gremlins.reporting.results import GremlinResultStatus
from tests.parallel.watchdog_workers import run_hanging_when_named_hung

TIMEOUT_SECONDS = 2
GRACE_SECONDS = 0.5


def _executor(batch_size: int) -> BatchExecutor:
    return BatchExecutor(
        batch_size=batch_size,
        max_workers=2,
        timeout=TIMEOUT_SECONDS,
        grace_seconds=GRACE_SECONDS,
        worker_target=run_hanging_when_named_hung,
    )


@pytest.mark.medium
class DescribeABatchRunWithAHungWorker:
    def it_finishes_with_one_verdict_per_gremlin(self, tmp_path: Path) -> None:
        results = _executor(batch_size=2).execute(['a', 'hung', 'b', 'c'], ['0'], str(tmp_path), None, {})

        assert {result.gremlin_id: result.status for result in results} == {
            'a': GremlinResultStatus.SURVIVED,
            'hung': GremlinResultStatus.TIMEOUT,
            'b': GremlinResultStatus.SURVIVED,
            'c': GremlinResultStatus.SURVIVED,
        }
        assert len(results) == 4

    def it_names_each_hung_gremlin_to_the_caller(self, tmp_path: Path) -> None:
        hung: list[str] = []

        list(
            _executor(batch_size=2).execute_batches(
                ['a', 'hung', 'b', 'c'], ['0'], str(tmp_path), None, {}, on_hung_gremlins=hung.extend
            )
        )

        assert hung == ['hung']
