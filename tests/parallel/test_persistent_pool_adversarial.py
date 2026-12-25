"""Adversarial probes of the batch pool's progress reports and hang watchdog (#986)."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import (
    Future,
    wait,
)
from pathlib import Path
import subprocess
import sys
import time

import pytest

from pytest_gremlins.parallel import persistent_pool
from pytest_gremlins.parallel.persistent_pool import PersistentWorkerPool
from pytest_gremlins.parallel.pool import WorkerResult
from pytest_gremlins.reporting.results import GremlinResultStatus
from tests.process_liveness import is_alive

HARD_DEADLINE_SECONDS = 90
BIG_BATCH = 3000


def run_instantly(
    gremlin_id: str,
    test_command: list[str],  # noqa: ARG001
    rootdir: str,  # noqa: ARG001
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Return at once, as a gremlin whose tests finish quickly would."""
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED, execution_time_ms=1.0)


@pytest.mark.medium
class DescribeABatchSubmittedWithoutServicing:
    def it_finishes_a_large_batch_when_the_caller_only_waits_on_its_future(self, tmp_path: Path) -> None:
        # docs/api/parallel.md shows `pool.submit_batch(...).result()` with no service() call.
        gremlin_ids = [f'g{n}' for n in range(BIG_BATCH)]
        with PersistentWorkerPool(max_workers=1, timeout=30, worker_target=run_instantly) as pool:
            future = pool.submit_batch(
                gremlin_ids=gremlin_ids,
                test_command=['unused'],
                rootdir=str(tmp_path),
                instrumented_dir=None,
                env_vars={},
            )
            done, _ = wait([future], timeout=HARD_DEADLINE_SECONDS)
            _drain_so_the_pool_can_exit(pool, future)

        assert future in done, f'a {BIG_BATCH}-gremlin batch did not finish in {HARD_DEADLINE_SECONDS}s'


TIMEOUT_SECONDS = 2
GRACE_SECONDS = 0.5
SHORT_GRACE_SECONDS = 0.1
SLOW_HEAD_START_SECONDS = 1.5
FIRST_SLOW = 'slow-0'
CHILD_POLL_SECONDS = 0.05


def run_child_and_hang_when_named_hung(
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Start a long-lived child (a stand-in test command), then hang when the id starts with ``hung``.

    Every start writes ``<rootdir>/<gremlin_id>.<child pid>.child``.
    """
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3600)'])
    Path(rootdir, f'{gremlin_id}.{child.pid}.child').write_text(str(child.pid))
    time.sleep(3600.0 if gremlin_id.startswith('hung') else float(test_command[0]))
    child.kill()
    child.wait()
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED)


def run_child_holding_first_slow_attempt(
    gremlin_id: str,
    test_command: list[str],  # noqa: ARG001
    rootdir: str,
    env_vars: dict[str, str],  # noqa: ARG001
    timeout: int,  # noqa: ARG001
) -> WorkerResult:
    """Start a long-lived child (a stand-in test command); hold it until the pool kills it, or return at once.

    ``hung*`` always holds. ``slow-0`` holds on its first attempt, which only a rebuild can end, so the rebuild
    always finds a live command to kill. Every other gremlin, and every later attempt, returns at once.
    Every start writes ``<rootdir>/<gremlin_id>.<child pid>.child``.
    """
    attempt = len(list(Path(rootdir).glob(f'{gremlin_id}.*.child'))) + 1
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3600)'])
    Path(rootdir, f'{gremlin_id}.{child.pid}.child').write_text(str(child.pid))
    if gremlin_id.startswith('hung') or (gremlin_id == FIRST_SLOW and attempt == 1):
        time.sleep(3600.0)
    child.kill()
    child.wait()
    return WorkerResult(gremlin_id=gremlin_id, status=GremlinResultStatus.SURVIVED)


WorkerTarget = Callable[[str, list[str], str, dict[str, str], int], WorkerResult]


def _watched_pool(
    worker_target: WorkerTarget = run_child_and_hang_when_named_hung, grace_seconds: float = GRACE_SECONDS
) -> PersistentWorkerPool:
    return PersistentWorkerPool(
        max_workers=2, timeout=TIMEOUT_SECONDS, grace_seconds=grace_seconds, worker_target=worker_target
    )


def _wait_until_a_child_of(gremlin_id: str, rootdir: Path) -> None:
    """Block until ``gremlin_id`` has recorded a live test command, so a rebuild cannot come before it."""
    deadline = time.monotonic() + HARD_DEADLINE_SECONDS
    while not any(rootdir.glob(f'{gremlin_id}.*.child')):
        if time.monotonic() >= deadline:
            msg = f'{gremlin_id} never started a test command within {HARD_DEADLINE_SECONDS}s'
            raise TimeoutError(msg)
        time.sleep(CHILD_POLL_SECONDS)


def _submit(
    pool: PersistentWorkerPool, gremlin_ids: list[str], seconds: str, rootdir: Path
) -> Future[list[WorkerResult]]:
    return pool.submit_batch(
        gremlin_ids=gremlin_ids, test_command=[seconds], rootdir=str(rootdir), instrumented_dir=None, env_vars={}
    )


def _child_pids(rootdir: Path) -> list[int]:
    return [int(path.read_text()) for path in rootdir.glob('*.child')]


def _all_gone(pids: list[int]) -> bool:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline and any(is_alive(pid) for pid in pids):
        time.sleep(0.1)
    return not any(is_alive(pid) for pid in pids)


@pytest.mark.medium
class DescribeAHealthyWorkerCaughtInARebuild:
    def it_leaves_no_test_command_of_any_attempt_running(self, tmp_path: Path) -> None:
        # A rebuild scores TIMEOUT every gremlin that has already run for the whole timeout, so slow-0 must not run
        # that long before the rebuild. The head start makes slow-0 start well after the hung gremlin, so it is still
        # inside its timeout when the hung one goes overdue. Nothing calls service(), the only thing that rebuilds,
        # until slow-0 has a live command, so a late start cannot miss the rebuild.
        with _watched_pool(run_child_holding_first_slow_attempt, SHORT_GRACE_SECONDS) as pool:
            hung = _submit(pool, ['hung'], '0', tmp_path)
            _wait_until_a_child_of('hung', tmp_path)
            time.sleep(SLOW_HEAD_START_SECONDS)
            slow = _submit(pool, [f'slow-{n}' for n in range(12)], '0', tmp_path)
            _wait_until_a_child_of(FIRST_SLOW, tmp_path)
            _drive(pool, [hung, slow])
            slow_results = slow.result()

        assert [result.gremlin_id for result in slow_results] == [f'slow-{n}' for n in range(12)]
        assert {result.status for result in slow_results} == {GremlinResultStatus.SURVIVED}
        assert len(list(tmp_path.glob(f'{FIRST_SLOW}.*.child'))) > 1, (
            f'{FIRST_SLOW} was not restarted: the rebuild was not exercised'
        )
        assert _all_gone(_child_pids(tmp_path)), _describe_survivors(tmp_path)


@pytest.mark.medium
class DescribeAnInterruptDuringARebuild:
    def it_kills_every_worker_on_the_way_out(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def interrupted_kill(pids: object) -> None:  # noqa: ARG001
            raise KeyboardInterrupt

        monkeypatch.setattr(persistent_pool, 'kill_process_trees', interrupted_kill)
        with pytest.raises(KeyboardInterrupt):
            _run_one_hung_batch(tmp_path)

        assert _all_gone(_child_pids(tmp_path)), 'the hung test command outlived an interrupted rebuild'


def _run_one_hung_batch(rootdir: Path) -> None:
    with _watched_pool() as pool:
        _drive(pool, [_submit(pool, ['hung'], '0', rootdir)])


def _drain_so_the_pool_can_exit(pool: PersistentWorkerPool, future: Future[list[WorkerResult]]) -> None:
    """Service the pool until the batch ends, so a blocked worker cannot hang the test session."""
    _drive(pool, [future])


def _drive(pool: PersistentWorkerPool, futures: list[Future[list[WorkerResult]]]) -> None:
    """Run the pool's watchdog until every future is done or the hard deadline passes."""
    deadline = time.monotonic() + HARD_DEADLINE_SECONDS
    while not all(future.done() for future in futures) and time.monotonic() < deadline:
        pool.service()
        wait(futures, timeout=0.2)


def _describe_survivors(rootdir: Path) -> str:
    """Name each test command still running, with its ``ps`` line, so a failure says which attempt leaked."""
    survivors = sorted(path.name for path in rootdir.glob('*.child') if is_alive(int(path.read_text())))
    listing = subprocess.run(
        ['ps', '-o', 'pid,ppid,pgid,stat,command', '-p', ','.join(name.split('.')[1] for name in survivors) or '0'],  # noqa: S607
        capture_output=True,
        text=True,
        check=False,
    )
    return f'test commands outlived the pool: {survivors}\n{listing.stdout}'
