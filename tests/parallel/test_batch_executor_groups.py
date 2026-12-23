"""BatchExecutor runs gremlins with different test commands on one worker pool (#1296)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.parallel.batch_executor import (
    BatchExecutor,
    CommandGroup,
)
from pytest_gremlins.parallel.persistent_pool import PersistentWorkerPool
from pytest_gremlins.parallel.pool import WorkerResult
from pytest_gremlins.reporting.results import GremlinResultStatus

if TYPE_CHECKING:
    from pathlib import Path

ADD_COMMAND = ['pytest', 'test_add']
ADULT_COMMAND = ['pytest', 'test_is_adult']


def echo_test_command(
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,  # noqa: ARG001
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Report the command the worker was handed as the killing test, so a test can see which command ran."""
    return WorkerResult(
        gremlin_id=gremlin_id,
        status=GremlinResultStatus.ZAPPED,
        killing_test=' '.join(test_command),
        execution_time_ms=1.0,
    )


@pytest.fixture
def pool_starts(monkeypatch: pytest.MonkeyPatch) -> list[PersistentWorkerPool]:
    """Record every pool that starts its workers, then let it start them as usual."""
    starts: list[PersistentWorkerPool] = []
    start_workers = PersistentWorkerPool._start

    def record_and_start(pool: PersistentWorkerPool) -> None:
        starts.append(pool)
        start_workers(pool)

    monkeypatch.setattr(PersistentWorkerPool, '_start', record_and_start)
    return starts


def _executor(batch_size: int) -> BatchExecutor:
    return BatchExecutor(batch_size=batch_size, max_workers=2, worker_target=echo_test_command)


def _two_groups() -> list[CommandGroup]:
    return [CommandGroup(['g001', 'g002', 'g003'], ADD_COMMAND), CommandGroup(['g004'], ADULT_COMMAND)]


@pytest.mark.medium
class DescribeExecutingCommandGroups:
    def it_runs_each_gremlin_with_the_command_of_its_own_group(self, tmp_path: Path) -> None:
        batches = _executor(batch_size=2).execute_command_groups(_two_groups(), str(tmp_path), None, {})

        commands = {result.gremlin_id: result.killing_test for batch in batches for result in batch}

        assert commands == {
            'g001': 'pytest test_add',
            'g002': 'pytest test_add',
            'g003': 'pytest test_add',
            'g004': 'pytest test_is_adult',
        }

    def it_never_puts_gremlins_of_two_groups_in_one_batch(self, tmp_path: Path) -> None:
        batches = _executor(batch_size=10).execute_command_groups(_two_groups(), str(tmp_path), None, {})

        batch_ids = sorted(sorted(result.gremlin_id for result in batch) for batch in batches)

        assert batch_ids == [['g001', 'g002', 'g003'], ['g004']]

    def it_starts_one_pool_for_every_group(self, tmp_path: Path, pool_starts: list[PersistentWorkerPool]) -> None:
        list(_executor(batch_size=1).execute_command_groups(_two_groups(), str(tmp_path), None, {}))

        assert len(pool_starts) == 1

    def it_starts_no_pool_when_no_group_has_a_gremlin(self, pool_starts: list[PersistentWorkerPool]) -> None:
        batches = list(_executor(batch_size=1).execute_command_groups([CommandGroup([], ADD_COMMAND)], '.', None, {}))

        assert (batches, pool_starts) == ([], [])
