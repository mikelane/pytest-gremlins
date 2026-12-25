"""Turn one gremlin subprocess into a verdict: the single exit-code mapping every execution path shares.

The serial path (``verdicts.py``), the parallel pool and the batch pool all run a gremlin's tests through
:func:`run_and_score`, so a killed gremlin names its first failing test, and the phase it failed in, the same way
everywhere.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import shutil
import tempfile
from typing import (
    TYPE_CHECKING,
    Protocol,
)

from pytest_gremlins import process_tree
from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    GREMLIN_COLLECTION_FAILED_EXIT_CODE,
    UNKNOWN_KILLING_TEST,
)
from pytest_gremlins.parallel.first_failure import (
    COLLECTION_PHASE,
    FIRST_FAILURE_FILE_ENV_VAR,
    FailurePhase,
    RecordedFailure,
    read_first_failure,
)
from pytest_gremlins.parallel.lightweight import describe_runner_error
from pytest_gremlins.parallel.run_temp import private_basetemp
from pytest_gremlins.reporting.results import GremlinResultStatus

if TYPE_CHECKING:
    from collections.abc import (
        Mapping,
        Sequence,
    )
    import subprocess

logger = logging.getLogger(__name__)

_PYTEST_TESTS_FAILED_EXIT_CODE = 1
_RECORD_FILE_NAME = 'first_failure.json'


class BoundedRunner(Protocol):
    """Runs one gremlin's test command the way :func:`process_tree.run_bounded` does."""

    def __call__(
        self, command: Sequence[str], *, cwd: str, env: Mapping[str, str], timeout: float
    ) -> subprocess.CompletedProcess[bytes]:
        """Run ``command`` and return it completed; raise ``subprocess.TimeoutExpired`` past ``timeout``."""
        ...


@dataclass(frozen=True)
class ScoredRun:
    """The verdict of one finished gremlin subprocess.

    Attributes:
        status: The verdict.
        killing_test: The first failing test's node id, ``'<collection>'`` for a mutant that stopped the suite from
            loading, ``'unknown'`` for a kill whose failing test was not recorded, else ``None``.
        failure_phase: The phase the first failure happened in (``setup``, ``call``, ``teardown`` or
            ``collection``), or ``None`` when no failure was recorded.
        error_output: The explanation of an ERROR verdict, else ``''``.
        returncode: The exit code of an ERROR verdict, for diagnostics, else ``None``.
    """

    status: GremlinResultStatus
    killing_test: str | None = None
    failure_phase: FailurePhase | None = None
    error_output: str = ''
    returncode: int | None = None


def score_returncode(returncode: int, stderr: bytes | None, recorded_failure: RecordedFailure | None) -> ScoredRun:
    """Return the verdict of a gremlin subprocess from its exit code and the failure it recorded.

    Only exit code 1 (tests ran and failed) and the bootstrap's collection-failed code are kills. Every other
    non-zero code is a pytest or harness error and must not raise the score. The recorded failure is trusted only
    for a kill. On exit code 1 it may be a collection failure the suite continued past
    (``--continue-on-collection-errors``), which names the failing collector.

    Args:
        returncode: The subprocess's exit code.
        stderr: The subprocess's standard error, used to explain an ERROR.
        recorded_failure: The first failure the child recorded, or ``None``.

    Returns:
        The scored run.

    Examples:
        >>> score_returncode(0, b'', None).status.value
        'survived'
    """
    if returncode == 0:
        return ScoredRun(status=GremlinResultStatus.SURVIVED)
    if returncode == _PYTEST_TESTS_FAILED_EXIT_CODE:
        if recorded_failure is None:
            logger.debug('A gremlin run failed but recorded no failure; its killing test is unknown')
            return ScoredRun(status=GremlinResultStatus.ZAPPED, killing_test=UNKNOWN_KILLING_TEST)
        return ScoredRun(
            status=GremlinResultStatus.ZAPPED,
            killing_test=recorded_failure.node_id,
            failure_phase=recorded_failure.phase,
        )
    if returncode == GREMLIN_COLLECTION_FAILED_EXIT_CODE:
        return ScoredRun(
            status=GremlinResultStatus.ZAPPED, killing_test=COLLECTION_KILLING_TEST, failure_phase=COLLECTION_PHASE
        )
    return ScoredRun(
        status=GremlinResultStatus.ERROR,
        error_output=describe_runner_error(returncode, stderr),
        returncode=returncode,
    )


def run_and_score(
    command: Sequence[str],
    *,
    cwd: str,
    env: Mapping[str, str],
    timeout: float,
    runner: BoundedRunner | None = None,
) -> ScoredRun:
    """Run a gremlin's test command and score it, giving the child a fresh file to record its first failure in.

    Args:
        command: The gremlin's test command.
        cwd: The directory to run it in.
        env: The environment for the child; the record file's variable is added to a copy. When it names a run root
            (see :mod:`pytest_gremlins.parallel.run_temp`), the child gets its own ``--basetemp`` under it.
        timeout: Seconds the command may run.
        runner: Runs the command; :func:`process_tree.run_bounded`, looked up at call time, when ``None``.

    Returns:
        The scored run.

    Raises:
        subprocess.TimeoutExpired: If the command outlasted ``timeout`` (see :func:`process_tree.run_bounded`).
    """
    # Not TemporaryDirectory: on CPython 3.11 its cleanup recurses without end when rmdir raises PermissionError and
    # unlink of a directory raises IsADirectoryError (Linux), and a directory that cannot be removed (a file still
    # held on Windows) must not replace the verdict.
    record_dir = tempfile.mkdtemp(prefix='pytest_gremlins_failure_')
    try:
        record_file = Path(record_dir) / _RECORD_FILE_NAME
        with private_basetemp(command, {**env, FIRST_FAILURE_FILE_ENV_VAR: str(record_file)}) as (
            run_command,
            run_env,
        ):
            completed = (runner or process_tree.run_bounded)(run_command, cwd=cwd, env=run_env, timeout=timeout)
        return score_returncode(completed.returncode, completed.stderr, read_first_failure(record_file))
    finally:
        shutil.rmtree(record_dir, ignore_errors=True)
