"""Persistent worker pool that keeps worker processes alive across gremlin tasks.

This module implements a persistent worker pool that keeps worker processes
alive across multiple gremlin tests.

Workers are created once and reused, so the pool itself is not rebuilt per
task. Each gremlin's tests still run in their own subprocess, including
gremlins submitted together through ``submit_batch``.

Architecture:
- Main process creates N persistent worker processes
- Workers stay alive, waiting for work on a queue
- Main process sends (gremlin_id, test_command, env_vars) to workers
- Workers execute and return results
- Workers are reused for subsequent gremlins

Optimizations (PR #52):
- Configurable process start method (spawn/fork/forkserver)
- Worker warmup to pre-warm process pools
- Multiprocessing context support for better cross-platform behavior
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable
from concurrent.futures import (
    Future,
    InvalidStateError,
    ProcessPoolExecutor,
    wait,
)
from concurrent.futures.process import BrokenProcessPool
from dataclasses import (
    dataclass,
    field,
)
from functools import partial
import logging
import multiprocessing
import multiprocessing.connection
import multiprocessing.synchronize
import os
import subprocess
import threading
import time
from typing import Self

from pytest_gremlins import process_tree
from pytest_gremlins.instrumentation.spawn_hook import export_spawn_hook
from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    GREMLIN_COLLECTION_FAILED_EXIT_CODE,
)
from pytest_gremlins.parallel.lightweight import (
    build_lightweight_command,
    describe_runner_error,
    describe_timeout_output,
)
from pytest_gremlins.parallel.pool import (
    DEADLINE_GRACE_SECONDS,
    WorkerResult,
    abandon_executor,
    worker_pids_of,
)
from pytest_gremlins.parallel.pool_config import PoolConfig
from pytest_gremlins.parallel.worker_kill import kill_process_trees
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.xdist_options import env_without_xdist_addopts

logger = logging.getLogger(__name__)


def _warmup_noop() -> bool:  # pragma: no cover
    """No-op function for worker warmup.

    This function does nothing but return True. It's used to force
    workers to start and import necessary modules before actual work.

    Returns:
        True to indicate successful warmup.
    """
    return True


_GremlinRunner = Callable[[str, list[str], str, dict[str, str], int], WorkerResult]
"""Runs one gremlin in a worker: ``(gremlin_id, test_command, rootdir, env_vars, timeout)``."""

_ProgressReport = tuple[str, str, int, float, WorkerResult | None]
"""``(kind, gremlin_id, worker_pid, monotonic time, result)``; ``kind`` is ``start`` or ``done``."""

DRAIN_THREAD_NAME = 'pytest-gremlins-progress-drain'
DRAIN_POLL_SECONDS = 0.05
DRAIN_JOIN_SECONDS = 2.0


@dataclass
class _ProgressSender:
    """The worker end of a progress channel; sending never waits for the parent to read."""

    connection: multiprocessing.connection.Connection
    lock: multiprocessing.synchronize.Lock

    def send(self, report: _ProgressReport) -> None:
        with self.lock:
            self.connection.send(report)

    def write_raw_bytes(self, data: bytes) -> None:
        """Write bytes with no framing; only tests use it, to stand in for a worker that died mid-write."""
        with self.lock:
            os.write(self.connection.fileno(), data)


class _ProgressChannel:
    """Carries one executor generation's progress reports to the parent, drained on a daemon thread (#986).

    Workers write to a pipe; a pipe holds only a few dozen KiB, so a worker would block on a full pipe when
    nothing reads it. A caller that waits on a batch future never calls ``service``, so the channel reads on its own
    thread and keeps the reports for ``take``. :meth:`close` stops the thread, drops what it held and never waits
    on it for more than :data:`DRAIN_JOIN_SECONDS`, even when a killed worker left half a message in the pipe.
    """

    def __init__(self, mp_context: multiprocessing.context.BaseContext) -> None:
        reader, writer = mp_context.Pipe(duplex=False)
        self._reader = reader
        self.sender = _ProgressSender(connection=writer, lock=mp_context.Lock())
        self._reports: deque[_ProgressReport] = deque()
        self._closing = threading.Event()
        self._thread = threading.Thread(target=self._drain, name=DRAIN_THREAD_NAME, daemon=True)
        self._thread.start()

    def _drain(self) -> None:
        warned = False
        while not self._closing.is_set():
            try:
                if not self._reader.poll(DRAIN_POLL_SECONDS):
                    continue
                self._reports.append(self._reader.recv())
            except (EOFError, OSError):
                if not self._closing.is_set():  # workers now block on a full pipe and send no start reports
                    logger.warning(
                        'The progress report pipe closed unexpectedly; the hung-worker watchdog stops seeing reports.',
                        exc_info=True,
                    )
                return
            except Exception:  # a frame that will not unpickle must not stop the drain and refill the pipe
                if not warned:
                    warned = True
                    logger.warning('A progress report could not be read; dropping it and draining on.', exc_info=True)

    def is_draining(self) -> bool:
        return self._thread.is_alive()

    def has_reports(self) -> bool:
        return bool(self._reports)

    def take(self) -> list[_ProgressReport]:
        """Return the reports received since the last call, oldest first."""
        taken: list[_ProgressReport] = []
        while True:
            try:
                taken.append(self._reports.popleft())
            except IndexError:
                return taken

    def close(self) -> None:
        """Stop draining and discard what is left; call it once the workers that write to it are gone."""
        self._closing.set()
        self.sender.connection.close()  # a half-written message now ends at EOF instead of blocking the thread
        self._thread.join(DRAIN_JOIN_SECONDS)
        if not self._thread.is_alive():
            self._reader.close()
        self._reports.clear()


_progress_sender: _ProgressSender | None = None
"""In a worker: how it tells the parent which gremlin it started and which it finished (#986)."""


def _init_batch_worker(sender: _ProgressSender) -> None:  # pragma: no cover
    """Pool worker initializer: end test commands on SIGTERM, and remember how to report progress."""
    process_tree.install_worker_sigterm_cleanup()
    global _progress_sender  # noqa: PLW0603
    _progress_sender = sender


def _report(kind: str, gremlin_id: str, result: WorkerResult | None = None) -> None:  # pragma: no cover
    if _progress_sender is not None:
        _progress_sender.send((kind, gremlin_id, os.getpid(), time.monotonic(), result))


def _run_gremlin_batch(  # pragma: no cover
    gremlin_ids: list[str],
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],
    timeout: int,
    *,
    gremlin_runner: _GremlinRunner | None = None,
) -> list[WorkerResult]:
    """Execute tests for multiple gremlins in turn, telling the parent when each starts and finishes.

    The parent times each gremlin from its start report (#986), and keeps the results reported before a hang.

    Args:
        gremlin_ids: List of gremlin IDs to test.
        test_command: Command to run tests.
        rootdir: Root directory for test execution.
        env_vars: Additional environment variables to set.
        timeout: Timeout in seconds per gremlin test.
        gremlin_runner: Function that runs one gremlin; replaced only by tests.

    Returns:
        List of WorkerResult for each tested gremlin.
    """
    run_one = gremlin_runner if gremlin_runner is not None else _run_one_gremlin
    results: list[WorkerResult] = []
    for gremlin_id in gremlin_ids:
        _report('start', gremlin_id)
        result = run_one(gremlin_id, test_command, rootdir, env_vars, timeout)
        _report('done', gremlin_id, result)
        results.append(result)
    return results


def _run_one_gremlin(  # pragma: no cover
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],
    timeout: int,
) -> WorkerResult:
    """Execute tests for one gremlin, using the lightweight runner when available.

    Tries the lightweight runner first (skips full pytest startup, ~50ms per
    gremlin instead of ~950ms). Falls back to the standard subprocess approach
    if the lightweight runner is not available.
    """
    lightweight_cmd = build_lightweight_command(test_command, env_vars)
    effective_command = lightweight_cmd if lightweight_cmd is not None else test_command

    start_time = time.monotonic()

    env = env_without_xdist_addopts({**os.environ, **env_vars})
    env['ACTIVE_GREMLIN'] = gremlin_id
    env['GREMLIN_ROOTDIR'] = rootdir
    export_spawn_hook(env)

    try:
        result = process_tree.run_bounded(effective_command, cwd=rootdir, env=env, timeout=timeout)

        execution_time_ms = (time.monotonic() - start_time) * 1000

        # Only return code 1 (tests failed) should be treated as a mutation
        # being zapped. Other non-zero return codes indicate pytest errors
        # (collection/import/internal) and should not inflate the score.
        if result.returncode == 0:
            return WorkerResult(
                gremlin_id=gremlin_id,
                status=GremlinResultStatus.SURVIVED,
                execution_time_ms=execution_time_ms,
            )
        if result.returncode == 1:
            return WorkerResult(
                gremlin_id=gremlin_id,
                status=GremlinResultStatus.ZAPPED,
                killing_test='unknown',
                execution_time_ms=execution_time_ms,
            )
        if result.returncode == GREMLIN_COLLECTION_FAILED_EXIT_CODE:
            return WorkerResult(
                gremlin_id=gremlin_id,
                status=GremlinResultStatus.ZAPPED,
                killing_test=COLLECTION_KILLING_TEST,
                execution_time_ms=execution_time_ms,
            )
        return WorkerResult(
            gremlin_id=gremlin_id,
            status=GremlinResultStatus.ERROR,
            execution_time_ms=execution_time_ms,
            error_output=describe_runner_error(result.returncode, result.stderr),
        )
    except subprocess.TimeoutExpired as expired:
        return WorkerResult(
            gremlin_id=gremlin_id,
            status=GremlinResultStatus.TIMEOUT,
            execution_time_ms=(time.monotonic() - start_time) * 1000,
            error_output=describe_timeout_output(expired),
        )
    except Exception as exc:
        logger.warning('Error testing gremlin %s: %s', gremlin_id, exc)
        return WorkerResult(
            gremlin_id=gremlin_id,
            status=GremlinResultStatus.ERROR,
            execution_time_ms=(time.monotonic() - start_time) * 1000,
            error_output=str(exc)[:2000],
        )


def _run_gremlin_test(  # pragma: no cover
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],
    timeout: int,
) -> WorkerResult:
    """Execute tests for a single gremlin.

    Runs outside the progress reports, so a single submission needs no servicing.

    Args:
        gremlin_id: The ID of the gremlin to test.
        test_command: Command to run tests.
        rootdir: Root directory for test execution.
        env_vars: Additional environment variables to set.
        timeout: Timeout in seconds.

    Returns:
        WorkerResult with the outcome of testing.
    """
    return _run_one_gremlin(gremlin_id, test_command, rootdir, env_vars, timeout)


@dataclass
class _BatchJob:
    """One submitted batch: what to run again if its executor is replaced, and where each gremlin stands (#986)."""

    gremlin_ids: list[str]
    test_command: list[str]
    rootdir: str
    env_vars: dict[str, str]
    caller_future: Future[list[WorkerResult]]
    finished: dict[str, WorkerResult] = field(default_factory=dict)
    running: dict[str, tuple[int, float]] = field(default_factory=dict)

    def unfinished_ids(self) -> list[str]:
        return [gremlin_id for gremlin_id in self.gremlin_ids if gremlin_id not in self.finished]

    def results_with(self, returned: list[WorkerResult]) -> list[WorkerResult]:
        """Return a result per gremlin, in submission order: those finished earlier plus ``returned``."""
        merged = {**self.finished, **{result.gremlin_id: result for result in returned}}
        return [merged[gremlin_id] for gremlin_id in self.gremlin_ids]

    def settle(self, outcome: list[WorkerResult] | BaseException) -> None:
        """Resolve the future the caller holds, once; a later attempt is ignored."""
        try:
            if isinstance(outcome, BaseException):
                self.caller_future.set_exception(outcome)
            else:
                self.caller_future.set_result(outcome)
        except InvalidStateError:
            pass


class PersistentWorkerPool:
    """Manages a pool of persistent worker processes for mutation testing.

    This pool keeps worker processes alive and reuses them across tasks.
    It does not reduce the number of test subprocesses: each gremlin still
    runs in its own subprocess.

    Supports configurable process start method and worker warmup via PoolConfig.

    A batch worker could hang outside its bounded test command and hold the run for ever (#986). Workers report
    when they start and finish each gremlin of a batch, and :meth:`service` (called by the loop that collects
    results) scores a gremlin that runs ``timeout + grace_seconds`` past its start TIMEOUT, kills the workers with
    everything they started, and replaces the executor. Gremlins a batch had already finished keep their results,
    and the gremlins that had not started, or that were still inside their timeout on other workers, run again
    on the new executor. Only :meth:`submit_batch` is watched; do not mix :meth:`submit` into a serviced run.

    The reports are read on a daemon thread the pool owns (one per executor, stopped when the executor is replaced
    or the pool exits), so a worker never waits for them. A caller that only waits on the batch future, without
    calling :meth:`service`, still gets its results; it just gets no deadline enforcement.

    Attributes:
        max_workers: Maximum number of worker processes.
        timeout: Timeout in seconds for individual gremlin tests.
        config: The PoolConfig used to configure this pool.
        is_warmed_up: Whether workers have been pre-warmed.
        warmup_completed_count: Number of workers that completed warmup.

    Example:
        >>> config = PoolConfig(max_workers=4, warmup=True)  # doctest: +SKIP
        >>> pool = PersistentWorkerPool.from_config(config)  # doctest: +SKIP
        >>> with pool:  # doctest: +SKIP
        ...     future = pool.submit('g001', ['pytest'], '.', None, {})  # doctest: +SKIP
        ...     result = future.result()  # doctest: +SKIP
    """

    def __init__(
        self,
        max_workers: int | None = None,
        timeout: int = 30,
        *,
        config: PoolConfig | None = None,
        grace_seconds: float = DEADLINE_GRACE_SECONDS,
        worker_target: _GremlinRunner | None = None,
    ) -> None:
        """Initialize the persistent worker pool.

        Args:
            max_workers: Maximum number of worker processes. Defaults to CPU count.
            timeout: Timeout in seconds for individual tests. Defaults to 30.
            config: Optional PoolConfig. If provided, max_workers and timeout
                are taken from it (unless explicitly provided).
            grace_seconds: Time past ``timeout`` before a batch gremlin's worker is killed. Defaults to
                :data:`~pytest_gremlins.parallel.pool.DEADLINE_GRACE_SECONDS`.
            worker_target: Function a worker runs for one batch gremlin; replaced only by tests.
        """
        if config is not None:
            self._config = config
            # Use config values, but allow explicit overrides
            self._max_workers = max_workers if max_workers is not None else config.max_workers
            self._timeout = timeout if timeout != 30 else config.timeout  # noqa: PLR2004
        else:
            # Create a default config
            effective_max_workers = max_workers if max_workers is not None else (os.cpu_count() or 4)
            self._config = PoolConfig(max_workers=effective_max_workers, timeout=timeout)
            self._max_workers = effective_max_workers
            self._timeout = timeout

        self._grace_seconds = grace_seconds
        self._worker_target = worker_target
        self._running = False
        self._executor: ProcessPoolExecutor | None = None
        self._channel: _ProgressChannel | None = None
        self._generation = 0
        self._breaking_generation = -1
        self._jobs: list[_BatchJob] = []
        self._mp_context: multiprocessing.context.BaseContext = self._config.get_mp_context()
        self._is_warmed_up = False
        self._warmup_completed_count = 0

    @classmethod
    def from_config(cls, config: PoolConfig) -> Self:
        """Create a PersistentWorkerPool from a PoolConfig.

        This is the preferred way to create a pool with custom settings.

        Args:
            config: The configuration to use.

        Returns:
            A new PersistentWorkerPool configured with the given settings.

        Example:
            >>> config = PoolConfig(max_workers=4, start_method='forkserver')
            >>> pool = PersistentWorkerPool.from_config(config)
            >>> pool.max_workers
            4
        """
        return cls(config=config)

    @property
    def is_running(self) -> bool:
        """Return whether the pool is currently running."""
        return self._running

    @property
    def max_workers(self) -> int:
        """Return the maximum number of workers."""
        return self._max_workers

    @property
    def timeout(self) -> int:
        """Return the timeout in seconds."""
        return self._timeout

    @property
    def config(self) -> PoolConfig:
        """Return the PoolConfig used by this pool."""
        return self._config

    @property
    def is_warmed_up(self) -> bool:
        """Return whether workers have been pre-warmed."""
        return self._is_warmed_up

    @property
    def warmup_completed_count(self) -> int:
        """Return the number of workers that completed warmup."""
        return self._warmup_completed_count

    def __enter__(self) -> Self:
        """Enter context manager, starting workers."""
        self._start()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        """Exit context manager, shutting down workers.

        Leaving on an error (``KeyboardInterrupt``, or ``GeneratorExit`` from a closed generator) means the
        collector stopped, so the queue is cancelled and the workers are killed with their test commands instead
        of being waited for (#1092).
        """
        if exc_type is not None:
            self._abandon_workers()
        self._shutdown()

    def _abandon_workers(self) -> None:
        """Kill every worker and its process tree, and cancel the queued batches, without waiting on either.

        The executor is detached first; the queue is cancelled even if a kill is interrupted, or the executor's
        exit hook would run every queued batch.
        """
        executor, self._executor = self._executor, None
        if executor is None:
            return
        abandon_executor(executor, worker_pids_of)

    def _start(self) -> None:
        """Start the worker processes.

        Creates the ProcessPoolExecutor with the configured multiprocessing context
        and optionally warms up workers by submitting no-op tasks.
        """
        self._start_executor()
        self._running = True

        # Warmup workers if enabled
        if self._config.warmup:
            self._warmup_workers()

    def _start_executor(self) -> None:
        self._channel = _ProgressChannel(self._mp_context)
        self._generation += 1
        self._executor = ProcessPoolExecutor(
            max_workers=self._max_workers,
            mp_context=self._mp_context,
            initializer=_init_batch_worker,
            initargs=(self._channel.sender,),
        )

    def _close_channel(self) -> None:
        channel, self._channel = self._channel, None
        if channel is not None:
            channel.close()

    def _warmup_workers(self) -> None:
        """Pre-warm workers by submitting no-op tasks.

        This forces all workers to start and import necessary modules
        before actual work arrives, reducing latency on the first batch.
        """
        if self._executor is None:  # pragma: no cover
            return

        # Submit a no-op to each worker
        warmup_futures = [self._executor.submit(_warmup_noop) for _ in range(self._max_workers)]

        # Wait for all warmups to complete (with a reasonable timeout)
        completed, _ = wait(warmup_futures, timeout=30)
        self._warmup_completed_count = len(completed)
        self._is_warmed_up = self._warmup_completed_count == self._max_workers

    def _shutdown(self) -> None:
        """Shutdown the worker processes."""
        if self._executor is not None:
            self._executor.shutdown(wait=True)
            self._executor = None
        self._close_channel()
        self._running = False
        self._is_warmed_up = False
        self._warmup_completed_count = 0

    def submit(
        self,
        gremlin_id: str,
        test_command: list[str],
        rootdir: str,
        instrumented_dir: str | None,
        env_vars: dict[str, str],
    ) -> Future[WorkerResult]:
        """Submit a gremlin test for execution.

        Args:
            gremlin_id: The ID of the gremlin to test.
            test_command: Command to run tests.
            rootdir: Root directory for test execution.
            instrumented_dir: Directory with instrumented sources (or None).
            env_vars: Additional environment variables to set.

        Returns:
            Future that will contain the WorkerResult when complete.

        Raises:
            RuntimeError: If the pool is not running.
        """
        if not self._running or self._executor is None:
            msg = 'PersistentWorkerPool is not running. Use as context manager.'
            raise RuntimeError(msg)

        all_env_vars = dict(env_vars)
        if instrumented_dir is not None:
            all_env_vars['PYTEST_GREMLINS_SOURCES_FILE'] = f'{instrumented_dir}/sources.json'

        return self._executor.submit(
            _run_gremlin_test,
            gremlin_id,
            test_command,
            rootdir,
            all_env_vars,
            self._timeout,
        )

    def submit_batch(
        self,
        gremlin_ids: list[str],
        test_command: list[str],
        rootdir: str,
        instrumented_dir: str | None,
        env_vars: dict[str, str],
    ) -> Future[list[WorkerResult]]:
        """Submit a batch of gremlin tests as one worker task.

        Batching groups gremlins into a single task for a worker. It does not
        reduce subprocesses. Tests all gremlins in the batch independently.

        Args:
            gremlin_ids: List of gremlin IDs to test.
            test_command: Command to run tests.
            rootdir: Root directory for test execution.
            instrumented_dir: Directory with instrumented sources (or None).
            env_vars: Additional environment variables to set.

        Returns:
            Future that will contain list of WorkerResult for each tested gremlin.

        Raises:
            RuntimeError: If the pool is not running.
        """
        if not self._running or self._executor is None:
            msg = 'PersistentWorkerPool is not running. Use as context manager.'
            raise RuntimeError(msg)

        all_env_vars = dict(env_vars)
        if instrumented_dir is not None:
            all_env_vars['PYTEST_GREMLINS_SOURCES_FILE'] = f'{instrumented_dir}/sources.json'

        job = _BatchJob(
            gremlin_ids=list(gremlin_ids),
            test_command=test_command,
            rootdir=rootdir,
            env_vars=all_env_vars,
            caller_future=Future(),
        )
        self._jobs.append(job)
        self._dispatch(job, job.gremlin_ids)
        return job.caller_future

    def service(self) -> list[str]:
        """Enforce the per-gremlin deadline of submitted batches; call it regularly from the collecting thread.

        A gremlin is overdue ``timeout + grace_seconds`` after its worker reported starting it. Overdue gremlins
        get a TIMEOUT verdict, and the executor is replaced as described in the class docstring.

        Returns:
            The ids of the gremlins scored TIMEOUT by this call.
        """
        if self._executor is None:
            return []
        try:
            return self._score_overdue_gremlins()
        except Exception:
            logger.warning('The batch watchdog failed; the pool kills its workers on exit.', exc_info=True)
            raise

    def _dispatch(self, job: _BatchJob, gremlin_ids: list[str]) -> None:
        assert self._executor is not None  # noqa: S101
        executor_future = self._executor.submit(
            _run_gremlin_batch,
            gremlin_ids,
            job.test_command,
            job.rootdir,
            job.env_vars,
            self._timeout,
            gremlin_runner=self._worker_target,
        )
        executor_future.add_done_callback(partial(self._relay_to_caller_future, job, self._generation))

    def _relay_to_caller_future(
        self, job: _BatchJob, generation: int, executor_future: Future[list[WorkerResult]]
    ) -> None:
        """Hand an executor future's outcome to the caller's future (runs on an executor thread)."""
        if generation != self._generation or executor_future.cancelled():
            return
        error = executor_future.exception()
        if error is None:
            job.settle(job.results_with(executor_future.result()))
        elif isinstance(error, BrokenProcessPool) and generation == self._breaking_generation:
            return  # the watchdog broke this executor on purpose and is about to run the batch again
        else:
            job.settle(error)

    def _unsettled_jobs(self) -> list[_BatchJob]:
        self._jobs = [job for job in self._jobs if not job.caller_future.done()]
        return self._jobs

    def _score_overdue_gremlins(self) -> list[str]:
        jobs = self._unsettled_jobs()
        self._read_reports(jobs)
        now = time.monotonic()
        limit = self._timeout + self._grace_seconds
        if not any(now - started_at > limit for job in jobs for _, started_at in job.running.values()):
            return []
        return self._replace_executor_after_hang(jobs, now)

    def _read_reports(self, jobs: list[_BatchJob]) -> None:
        assert self._channel is not None  # noqa: S101  # created with the executor, which service() checked
        job_by_gremlin = {gremlin_id: job for job in jobs for gremlin_id in job.gremlin_ids}
        for kind, gremlin_id, pid, reported_at, result in self._channel.take():
            job = job_by_gremlin.get(gremlin_id)
            if job is None:
                continue
            if kind == 'start':
                job.running[gremlin_id] = (pid, reported_at)
            elif result is not None:
                job.running.pop(gremlin_id, None)
                job.finished[gremlin_id] = result

    def _replace_executor_after_hang(self, jobs: list[_BatchJob], now: float) -> list[str]:
        """Score the hung gremlins TIMEOUT, rebuild the executor, and return the ids scored.

        Also scored are gremlins in flight on other workers that have already run for their whole mutant timeout:
        their own test run would have scored them TIMEOUT anyway, and a fresh start would give them a second full
        deadline. Only gremlins still within their timeout start again.
        """
        old_executor = self._executor
        assert old_executor is not None  # noqa: S101
        worker_pids = worker_pids_of(old_executor) | {pid for job in jobs for pid, _ in job.running.values()}
        scored = self._score_timeouts(jobs, now)
        self._breaking_generation = self._generation
        kill_process_trees(worker_pids)
        old_executor.shutdown(wait=True, cancel_futures=True)
        self._close_channel()
        self._start_executor()
        restarted = 0
        for job in self._unsettled_jobs():
            job.running.clear()
            remaining = job.unfinished_ids()
            if remaining:
                restarted += len(remaining)
                self._dispatch(job, remaining)
            else:
                job.settle(job.results_with([]))
        logger.warning(
            'Replaced the batch worker pool after a hang: killed worker pid(s) %s, scored %d gremlin(s) TIMEOUT, '
            'resubmitted %d unfinished gremlin(s) to the new pool.',
            sorted(worker_pids),
            len(scored),
            restarted,
        )
        return scored

    def _score_timeouts(self, jobs: list[_BatchJob], now: float) -> list[str]:
        scored: list[str] = []
        for job in jobs:
            for gremlin_id, (pid, started_at) in list(job.running.items()):
                elapsed = now - started_at
                if elapsed < self._timeout:
                    continue
                if elapsed > self._timeout + self._grace_seconds:
                    logger.warning(
                        'Gremlin %s has run for %.0fs, past its %ss mutant timeout plus %ss grace, so its worker '
                        '(pid %s) is treated as hung and killed. The pooled result is TIMEOUT; the gremlin is '
                        're-run alone to settle its verdict.',
                        gremlin_id,
                        elapsed,
                        self._timeout,
                        self._grace_seconds,
                        pid,
                    )
                job.finished[gremlin_id] = WorkerResult(
                    gremlin_id=gremlin_id,
                    status=GremlinResultStatus.TIMEOUT,
                    execution_time_ms=elapsed * 1000,
                )
                del job.running[gremlin_id]
                scored.append(gremlin_id)
        return scored
