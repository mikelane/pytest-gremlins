"""Worker pool manager for parallel gremlin execution.

This module provides the WorkerPool class that manages a pool of worker processes
for running mutation tests in parallel.

Note: This module uses ProcessPoolExecutor which internally uses pickle for
inter-process communication. The data being serialized is entirely under our
control (WorkerResult dataclass with primitive types) - no untrusted external
content is ever deserialized.
"""

from __future__ import annotations

from collections import deque
from concurrent.futures import (
    Future,
    InvalidStateError,
    ProcessPoolExecutor,
)
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from functools import partial
import logging
import multiprocessing
import multiprocessing.connection
import multiprocessing.synchronize
import os
from pathlib import Path
import subprocess
import threading
import time
from typing import (
    TYPE_CHECKING,
    Self,
)

from pytest_gremlins import process_tree
from pytest_gremlins.instrumentation.spawn_hook import export_spawn_hook
from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    GREMLIN_COLLECTION_FAILED_EXIT_CODE,
    UNKNOWN_KILLING_TEST,
)
from pytest_gremlins.parallel.lightweight import (
    build_lightweight_command,
    describe_runner_error,
    describe_timeout_output,
)
from pytest_gremlins.parallel.worker_kill import (
    kill_children_of,
    kill_process_trees,
    sigkill_pids,
    tree_walk_budget,
)
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.xdist_options import env_without_xdist_addopts

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
    )

logger = logging.getLogger(__name__)

DEADLINE_GRACE_SECONDS = 10.0
"""How long past its mutant timeout a gremlin may run before the parent kills its worker (#976).

The worker enforces the mutant timeout itself and normally returns within a moment of it. The margin covers
the kill and the pipe drain after that, so a healthy timeout is never overtaken by the watchdog.
"""

WATCHDOG_TICK_SECONDS = 1.0
"""How often the loop that collects results checks the pool's per-gremlin deadlines (#976, #986)."""

_StartReport = tuple[str, int, float]
"""``(gremlin_id, worker_pid, monotonic start time)``, from a worker to the parent."""

DRAIN_THREAD_NAME = 'pytest-gremlins-start-reports'
DRAIN_POLL_SECONDS = 0.05
DRAIN_JOIN_SECONDS = 2.0

_start_reports: _ProgressSender | None = None
"""In a worker: the sender on which it tells the parent which gremlin it started and its own pid."""


@dataclass
class _ProgressSender:
    """The worker end of the start-report pipe; sending never waits for the parent to read."""

    connection: multiprocessing.connection.Connection
    lock: multiprocessing.synchronize.Lock

    def send(self, report: _StartReport) -> None:
        with self.lock:
            self.connection.send(report)


class _ProgressChannel:
    """Start reports from the workers, taken off the pipe by a daemon thread (issue #1138).

    A worker writes one report per gremlin into a pipe, and a pipe write blocks once the pipe is full.
    :meth:`WorkerPool.service` reads that pipe, but a caller that only waits on its futures never services the
    pool, so the workers blocked on the write and their gremlins never finished. The thread here is the only
    reader, and it runs until :meth:`close`, so a worker's write always finds room; ``service()`` takes the
    reports from a deque instead of the pipe. :meth:`close` stops the thread without waiting on a worker that
    was killed mid-write, by closing the parent's writer end so the reader reaches EOF.
    """

    def __init__(self) -> None:
        mp_context = multiprocessing.get_context()
        reader, writer = mp_context.Pipe(duplex=False)
        self._reader = reader
        self.sender = _ProgressSender(connection=writer, lock=mp_context.Lock())
        self._reports: deque[_StartReport] = deque()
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
                        'The start report pipe closed unexpectedly; the hung-worker watchdog stops seeing reports.',
                        exc_info=True,
                    )
                return
            except Exception:  # a frame that will not unpickle must not stop the drain and refill the pipe
                if not warned:
                    warned = True
                    logger.warning('A start report could not be read; dropping it and draining on.', exc_info=True)

    def is_draining(self) -> bool:
        """Return whether the drain thread is still running."""
        return self._thread.is_alive()

    def empty(self) -> bool:
        """Return whether no report is waiting, the same question the bare pipe answers."""
        return not self._reports

    def get(self) -> _StartReport:
        """Return the oldest report; the caller checks :meth:`empty` first, as it did on the pipe."""
        return self._reports.popleft()

    def close(self) -> None:
        """Stop the drain thread; harmless to call twice."""
        if self._closing.is_set():
            return
        self._closing.set()
        self.sender.connection.close()  # a half-written message now ends at EOF instead of blocking the thread
        self._thread.join(DRAIN_JOIN_SECONDS)
        if not self._thread.is_alive():
            self._reader.close()
        self._reports.clear()


@dataclass(frozen=True)
class WorkerResult:
    """Result from a worker process.

    This is a simplified result that can be passed between processes.
    Unlike GremlinResult, it doesn't contain AST nodes which cannot be
    serialized for multiprocessing.

    Attributes:
        gremlin_id: The ID of the gremlin that was tested.
        status: The outcome of testing the gremlin.
        killing_test: Name of test that killed the gremlin (if any).
        execution_time_ms: Time taken to test this gremlin.
        error_output: Captured stderr or exception message when status is ERROR.
    """

    gremlin_id: str
    status: GremlinResultStatus
    killing_test: str | None = None
    execution_time_ms: float | None = None
    error_output: str = ''


def _init_worker(report_sender: _ProgressSender) -> None:  # pragma: no cover
    """Pool worker initializer: end this worker's test commands on SIGTERM, and remember its start-report sender."""
    process_tree.install_worker_sigterm_cleanup()
    global _start_reports  # noqa: PLW0603
    _start_reports = report_sender


def _report_start_then_run(  # pragma: no cover
    target: Callable[[str, list[str], str, dict[str, str], int], WorkerResult],
    arguments: tuple[str, list[str], str, dict[str, str], int],
) -> WorkerResult:
    """Tell the parent this gremlin started here, then run it; the parent times it from that report."""
    assert _start_reports is not None  # noqa: S101  # set by _init_worker in every pool worker
    _start_reports.send((arguments[0], os.getpid(), time.monotonic()))
    return target(*arguments)


def _run_gremlin_test(  # pragma: no cover
    gremlin_id: str,
    test_command: list[str],
    rootdir: str,
    env_vars: dict[str, str],
    timeout: int,
) -> WorkerResult:
    """Execute tests for a single gremlin in a worker process.

    This function runs in a separate process and executes the test command
    with the ACTIVE_GREMLIN environment variable set.

    Args:
        gremlin_id: The ID of the gremlin to test.
        test_command: Command to run tests.
        rootdir: Root directory for test execution.
        env_vars: Additional environment variables to set.
        timeout: Timeout in seconds.

    Returns:
        WorkerResult with the outcome of testing.
    """
    start_time = time.monotonic()

    env = env_without_xdist_addopts({**os.environ, **env_vars})
    env['ACTIVE_GREMLIN'] = gremlin_id
    env['GREMLIN_ROOTDIR'] = rootdir
    export_spawn_hook(env)

    # Use lightweight runner if available (skips full pytest startup)
    lightweight_cmd = build_lightweight_command(test_command, env_vars)
    effective_command = lightweight_cmd if lightweight_cmd is not None else test_command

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
                killing_test=UNKNOWN_KILLING_TEST,
                execution_time_ms=execution_time_ms,
            )
        if result.returncode == GREMLIN_COLLECTION_FAILED_EXIT_CODE:
            return WorkerResult(
                gremlin_id=gremlin_id,
                status=GremlinResultStatus.ZAPPED,
                killing_test=COLLECTION_KILLING_TEST,
                execution_time_ms=execution_time_ms,
            )
        error_output = describe_runner_error(result.returncode, result.stderr)
        return WorkerResult(
            gremlin_id=gremlin_id,
            status=GremlinResultStatus.ERROR,
            execution_time_ms=execution_time_ms,
            error_output=error_output,
        )
    except subprocess.TimeoutExpired as expired:
        execution_time_ms = (time.monotonic() - start_time) * 1000
        return WorkerResult(
            gremlin_id=gremlin_id,
            status=GremlinResultStatus.TIMEOUT,
            execution_time_ms=execution_time_ms,
            error_output=describe_timeout_output(expired),
        )
    except Exception as exc:
        logger.warning('Error testing gremlin %s: %s', gremlin_id, exc)
        execution_time_ms = (time.monotonic() - start_time) * 1000
        return WorkerResult(
            gremlin_id=gremlin_id,
            status=GremlinResultStatus.ERROR,
            execution_time_ms=execution_time_ms,
            error_output=str(exc)[:2000],
        )


def _sigkill_each_despite_interrupts(pids: set[int]) -> None:
    """SIGKILL every pid, even when an interrupt lands mid-way; the first interrupt is re-raised after the last kill.

    Stopping at a second Ctrl-C would leave the remaining workers running their gremlins, and the executor's exit
    hook would then wait for them (#980).
    """
    first_error: BaseException | None = None
    for pid in pids:
        try:
            sigkill_pids([pid])
        except BaseException as error:
            first_error = first_error or error
    if first_error is not None:
        raise first_error


def kill_workers_and_their_trees(worker_pids: set[int]) -> None:
    """End every worker and, best effort, the test commands below it; shared by both pools.

    The tree kill goes first. If it fails, the descendants are killed on their own, within the same time budget for
    listing the process table (#1094). Whatever happens, every worker is then SIGKILLed, even when a second
    interrupt lands mid-way (#980).
    """
    try:
        with tree_walk_budget():
            try:
                kill_process_trees(worker_pids)
            except Exception:
                logger.warning('Cannot end the process trees of the pool workers; killing descendants.', exc_info=True)
                kill_children_of(worker_pids)
    finally:
        _sigkill_each_despite_interrupts(worker_pids)


def worker_pids_of(executor: ProcessPoolExecutor) -> set[int]:
    """Return the pids of the workers ``executor`` has started."""
    worker_processes = getattr(executor, '_processes', None) or {}
    return {int(pid) for pid in worker_processes}


def abandon_executor(
    executor: ProcessPoolExecutor, worker_pids_of_executor: Callable[[ProcessPoolExecutor], set[int]]
) -> None:
    """Kill ``executor``'s workers and cancel its queue without waiting on either; shared by both pools.

    The queue is cancelled even if anything below is interrupted, or the executor's exit hook would run every
    queued gremlin (#980). Once the pids are known, the kill runs even if a second Ctrl-C hits the warning (#1092).
    """
    try:
        worker_pids = worker_pids_of_executor(executor)
        try:
            logger.warning(
                'The run is ending on an error: killing %d pool worker(s) (pids %s) and their test commands '
                'instead of waiting for them.',
                len(worker_pids),
                sorted(worker_pids),
            )
        finally:
            kill_workers_and_their_trees(worker_pids)
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


@dataclass
class _Job:
    """One submitted gremlin: what to run again if its executor is replaced, and where it stands."""

    gremlin_id: str
    arguments: tuple[str, list[str], str, dict[str, str], int]
    caller_future: Future[WorkerResult]
    pid: int | None = None
    started_at: float | None = None

    def settle(self, outcome: WorkerResult | BaseException) -> bool:
        """Resolve the future the caller holds, once; return whether this call did it (a later attempt is ignored)."""
        try:
            if isinstance(outcome, BaseException):
                self.caller_future.set_exception(outcome)
            else:
                self.caller_future.set_result(outcome)
        except InvalidStateError:
            return False
        return True


class WorkerPool:
    """Manages a pool of worker processes for parallel mutation testing.

    The worker pool wraps a ProcessPoolExecutor and provides lifecycle management
    for parallel gremlin execution. Workers are isolated processes that each set
    their own ACTIVE_GREMLIN environment variable.

    A worker enforces the mutant timeout itself, but a worker that hangs outside that call would hold the run
    for ever (#976). Each worker reports when it starts a gremlin, and :meth:`service` (called by the loop that
    collects results) gives a gremlin that runs ``timeout + grace_seconds`` past its start a TIMEOUT verdict,
    kills the worker with everything it started, and replaces the executor. Gremlins that were queued or in
    flight on the other workers are run again on the new executor, so their verdicts are unaffected.

    Attributes:
        max_workers: Maximum number of worker processes.
        timeout: Timeout in seconds for individual gremlin tests.

    Example:
        >>> with WorkerPool(max_workers=4) as pool:
        ...     # Submit work to pool
        ...     pass
    """

    def __init__(
        self,
        max_workers: int | None = None,
        timeout: int = 30,
        grace_seconds: float = DEADLINE_GRACE_SECONDS,
        worker_target: Callable[[str, list[str], str, dict[str, str], int], WorkerResult] | None = None,
    ) -> None:
        """Initialize the worker pool.

        Args:
            max_workers: Maximum number of worker processes. Defaults to CPU count.
            timeout: Timeout in seconds for individual tests. Defaults to 30.
            grace_seconds: Time past ``timeout`` before a gremlin's worker is killed. Defaults to
                :data:`DEADLINE_GRACE_SECONDS`.
            worker_target: Function a worker runs for one gremlin; replaced only by tests.
        """
        self._max_workers = max_workers if max_workers is not None else (os.cpu_count() or 4)
        self._timeout = timeout
        self._grace_seconds = grace_seconds
        self._worker_target = worker_target if worker_target is not None else _run_gremlin_test
        self._executor: ProcessPoolExecutor | None = None
        self._reports: _ProgressChannel | None = None
        self._generation = 0
        self._breaking_generation = -1
        self._jobs: dict[str, _Job] = {}
        self._settled_ids: deque[str] = deque()
        self._shutdown_called = False

    @property
    def max_workers(self) -> int:
        """Return the maximum number of workers."""
        return self._max_workers

    @property
    def timeout(self) -> int:
        """Return the timeout in seconds."""
        return self._timeout

    def __enter__(self) -> Self:
        """Enter the context manager, starting the worker pool."""
        self._start_executor()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: object,
    ) -> None:
        """Exit the context manager, shutting down the pool.

        Leaving on an error means the collecting loop stopped, so a worker that is hung would never finish and
        waiting for it is the hang the watchdog exists to end: the workers are abandoned instead.
        """
        if exc_type is not None:
            try:
                self._abandon_workers()
            except Exception:
                logger.warning('Cannot kill the pool workers; the error that ended the run is raised.', exc_info=True)
        self.shutdown(wait=True)

    def shutdown(self, wait: bool = True) -> None:
        """Shutdown the worker pool.

        Args:
            wait: If True, wait for pending work to complete. If False, cancel
                  pending work immediately.
        """
        if self._shutdown_called:
            return

        self._shutdown_called = True
        if self._executor is not None:
            self._executor.shutdown(wait=wait, cancel_futures=not wait)
            self._executor = None
        if self._reports is not None:
            self._reports.close()
            self._reports = None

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
            RuntimeError: If the pool is not active (not in context).
        """
        if self._executor is None:
            msg = 'WorkerPool is not active. Use as context manager.'
            raise RuntimeError(msg)

        # Add instrumented dir to env vars if provided
        all_env_vars = dict(env_vars)
        if instrumented_dir is not None:
            all_env_vars['PYTEST_GREMLINS_SOURCES_FILE'] = str(Path(instrumented_dir) / 'sources.json')

        # Suppress subprocess coverage tracking: sitecustomize.py fires at Python startup
        # before --no-cov takes effect, so we explicitly clear the env var here.
        all_env_vars['COVERAGE_PROCESS_START'] = ''

        job = _Job(
            gremlin_id=gremlin_id,
            arguments=(gremlin_id, test_command, rootdir, all_env_vars, self._timeout),
            caller_future=Future(),
        )
        self._jobs[gremlin_id] = job
        # The callback must not refer to the pool: the pool holds the job, so that would be a reference cycle, and the
        # semaphores of the start-report queue would wait for the cyclic garbage collector (#1262).
        settled_ids = self._settled_ids
        job.caller_future.add_done_callback(lambda _settled_future: settled_ids.append(gremlin_id))
        self._dispatch(job)
        return job.caller_future

    def service(self) -> list[str]:
        """Enforce the per-gremlin deadline; call it regularly from the thread that collects results.

        A gremlin is overdue ``timeout + grace_seconds`` after its worker reported starting it. Overdue
        gremlins get a TIMEOUT verdict, and the executor is replaced as described in the class docstring.

        Returns:
            The ids of the gremlins scored TIMEOUT by this call.
        """
        if self._executor is None:
            return []
        try:
            return self._score_overdue_gremlins()
        except Exception:
            logger.warning('The worker watchdog failed; the pool kills its workers on exit.', exc_info=True)
            raise

    def _score_overdue_gremlins(self) -> list[str]:
        self._forget_settled_jobs()
        self._read_start_reports()
        now = time.monotonic()
        overdue = [job for job in self._unfinished_jobs() if self._is_overdue(job, now)]
        if not overdue:
            return []
        return [job.gremlin_id for job in self._replace_executor_after_hang(overdue, now)]

    def _abandon_workers(self) -> None:
        """End every worker and drop the executor without waiting on it; harmless to call twice.

        The workers' process trees go first, on a best-effort basis, so a hung gremlin's test command does not
        outlive the run. Whether or not that works, every worker is then killed directly. The queued gremlins are
        cancelled even if a second Ctrl-C cuts this short at any point after the executor is detached (#980);
        otherwise the executor's exit hook would run every one of them before the interpreter could exit.
        """
        executor, self._executor = self._executor, None
        if executor is None:
            return
        abandon_executor(executor, self._worker_pids)
        if self._reports is not None:
            self._reports.close()
            self._reports = None

    def _start_executor(self) -> None:
        context = multiprocessing.get_context()
        if self._reports is not None:
            self._reports.close()
        self._reports = _ProgressChannel()
        self._generation += 1
        self._executor = ProcessPoolExecutor(
            max_workers=self._max_workers,
            mp_context=context,
            initializer=_init_worker,
            initargs=(self._reports.sender,),
        )

    def _dispatch(self, job: _Job) -> None:
        assert self._executor is not None  # noqa: S101
        job.pid = None
        job.started_at = None
        executor_future = self._executor.submit(_report_start_then_run, self._worker_target, job.arguments)
        executor_future.add_done_callback(partial(self._relay_to_caller_future, job, self._generation))

    def _relay_to_caller_future(self, job: _Job, generation: int, executor_future: Future[WorkerResult]) -> None:
        """Hand an executor future's outcome to the caller's future (runs on an executor thread)."""
        if generation != self._generation or executor_future.cancelled():
            return
        error = executor_future.exception()
        if error is None:
            job.settle(executor_future.result())
        elif isinstance(error, BrokenProcessPool) and generation == self._breaking_generation:
            return  # the watchdog broke this executor on purpose and is about to run the job again
        else:
            job.settle(error)

    def _read_start_reports(self) -> None:
        assert self._reports is not None  # noqa: S101  # created with the executor, which service() checked
        while not self._reports.empty():
            gremlin_id, pid, started_at = self._reports.get()
            job = self._jobs.get(gremlin_id)
            if job is not None and job.pid is None:
                job.pid, job.started_at = pid, started_at

    def _forget_settled_jobs(self) -> None:
        """Drop jobs whose future is settled, so each call scans only the gremlins still in flight."""
        while self._settled_ids:
            self._jobs.pop(self._settled_ids.popleft(), None)

    def _unfinished_jobs(self) -> list[_Job]:
        return [job for job in self._jobs.values() if not job.caller_future.done()]

    def _is_overdue(self, job: _Job, now: float) -> bool:
        return job.started_at is not None and now - job.started_at > self._timeout + self._grace_seconds

    def _replace_executor_after_hang(self, overdue: list[_Job], now: float) -> list[_Job]:
        """Score the hung gremlins TIMEOUT, rebuild the executor, and return every gremlin scored.

        Also scored are the gremlins in flight on other workers that have already run for their whole mutant
        timeout: the timeout their own test run enforces has passed, so they would be scored TIMEOUT anyway, and
        a fresh start would give them a second full deadline. Only gremlins still within their timeout restart,
        so a healthy gremlin waits less than one timeout before the rebuild and at most one timeout plus the
        grace margin after it.
        """
        old_executor = self._executor
        assert old_executor is not None  # noqa: S101
        worker_pids = self._worker_pids(old_executor)
        past_their_timeout = [
            job
            for job in self._unfinished_jobs()
            if job not in overdue and job.started_at is not None and now - job.started_at >= self._timeout
        ]
        scored = [job for job in [*overdue, *past_their_timeout] if job.settle(self._timeout_result(job, now))]
        self._warn_about_hung_gremlins(
            [job for job in overdue if job in scored], [job for job in past_their_timeout if job in scored], now
        )
        self._breaking_generation = self._generation
        kill_process_trees(worker_pids)
        old_executor.shutdown(wait=True, cancel_futures=True)
        self._start_executor()
        restarted = self._unfinished_jobs()
        for job in restarted:
            self._dispatch(job)
        logger.warning(
            'Replaced the worker pool after a hang: killed worker pid(s) %s, scored %d gremlin(s) TIMEOUT, '
            'resubmitted %d unfinished gremlin(s) to the new pool.',
            sorted(worker_pids),
            len(scored),
            len(restarted),
        )
        return scored

    def _warn_about_hung_gremlins(self, overdue: list[_Job], past_their_timeout: list[_Job], now: float) -> None:
        for job in overdue:
            logger.warning(
                'Gremlin %s has run for %.0fs, past its %ss mutant timeout plus %ss grace, so its worker '
                '(pid %s) is treated as hung and killed. The pooled result is TIMEOUT; the gremlin is re-run '
                'alone to settle its verdict.',
                job.gremlin_id,
                now - (job.started_at or now),
                self._timeout,
                self._grace_seconds,
                job.pid,
            )
        for job in past_their_timeout:
            logger.warning(
                'Gremlin %s had run for %.0fs, past its %ss mutant timeout, when the worker pool was replaced '
                'after another gremlin hung. The pooled result is TIMEOUT instead of a restart; the gremlin is '
                're-run alone to settle its verdict.',
                job.gremlin_id,
                now - (job.started_at or now),
                self._timeout,
            )

    @staticmethod
    def _timeout_result(job: _Job, now: float) -> WorkerResult:
        return WorkerResult(
            gremlin_id=job.gremlin_id,
            status=GremlinResultStatus.TIMEOUT,
            execution_time_ms=(now - (job.started_at or now)) * 1000,
        )

    def _worker_pids(self, executor: ProcessPoolExecutor) -> set[int]:
        """Return the pids of every worker of ``executor``, including ones whose start report is not read yet."""
        return worker_pids_of(executor) | {job.pid for job in self._unfinished_jobs() if job.pid is not None}
