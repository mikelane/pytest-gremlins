"""The supported way to drive pytest-gremlins from Python code.

``run`` starts a mutation run in this process. It takes the same pytest arguments the command line does, and a
``plan`` callback that picks which gremlins run, in what order, and against which tests. Everything it returns is a
frozen dataclass of plain values; nothing here exposes the plugin's internal session.

Examples:
    >>> from pytest_gremlins.api import GremlinPlan
    >>> GremlinPlan('calc_1a2b_g001', tests=('tests/test_calc.py::test_add',)).tests
    ('tests/test_calc.py::test_add',)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import (
    TYPE_CHECKING,
    Literal,
    TypeAlias,
)

import pytest

from pytest_gremlins.parallel import first_failure

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Sequence,
    )

Verdict = Literal['zapped', 'survived', 'timeout', 'error', 'pardoned']
"""What happened to one gremlin. New values may arrive in minor releases, so treat an unknown one as not zapped."""

FailurePhase = first_failure.FailurePhase
"""Where the failure that killed a gremlin happened: a test's setup, call or teardown, or collection, before any test
ran. New values may arrive in minor releases."""


class ApiError(Exception):
    """Base class for the errors ``run`` raises on its own account."""


class PlanError(ApiError):
    """Raised when the ``plan`` callback names something the run cannot honor."""


class ReviewError(ApiError):
    """Raised when the ``review`` callback returns something other than one ``Commit`` or ``Reject`` per outcome."""


class AbortRun(ApiError):  # noqa: N818 - a signal the callback raises, named for what it does
    """Raised by the ``review`` callback to end the run cleanly.

    ``run`` then returns a ``RunResult`` with exit code 2. Its outcomes cover only cache hits, pardoned gremlins and
    the batches decided before the abort.
    """


@dataclass(frozen=True)
class GremlinInfo:
    """One gremlin found in the target source.

    Attributes:
        gremlin_id: The id every other API type refers to this gremlin by.
        file_path: The source file the mutation is in.
        line_number: The line the mutation is on.
        operator_name: The operator that made it.
        description: A human-readable description of the change.
        pardoned: Whether an inline pragma pardons it, so it never runs.
        pardon_reason: The pragma's reason, or ``None`` when the gremlin is not pardoned.
    """

    gremlin_id: str
    file_path: str
    line_number: int
    operator_name: str
    description: str
    pardoned: bool = False
    pardon_reason: str | None = None


@dataclass(frozen=True)
class SkippedFile:
    """A target file the run could not instrument, and why.

    Attributes:
        path: The target file that was left out.
        reason: Why instrumenting it failed.
    """

    path: str
    reason: str


@dataclass(frozen=True)
class Inventory:
    """Everything a run found before any gremlin ran.

    Attributes:
        gremlins: Every gremlin found, in the order the command line would run them.
        skipped_files: The target files that were left out because instrumentation failed.
        tests: The node id of every collected test, which is what ``GremlinPlan.tests`` takes.
    """

    gremlins: tuple[GremlinInfo, ...]
    skipped_files: tuple[SkippedFile, ...]
    tests: tuple[str, ...]


@dataclass(frozen=True)
class GremlinPlan:
    """One entry of a plan: a gremlin to run, and optionally the exact tests to run it against.

    Attributes:
        gremlin_id: The gremlin to run; it must be in the inventory.
        tests: The node ids to run it against, in this order. ``None`` leaves the choice to coverage-guided
            selection. An empty tuple is an error: a gremlin with no tests cannot be judged.
    """

    gremlin_id: str
    tests: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Failure:
    """The first failure in a killed gremlin's run.

    Attributes:
        test: The node id of the failing test or collector, or ``None`` when the suite could not load at all.
        phase: The phase it failed in.
    """

    test: str | None
    phase: FailurePhase


@dataclass(frozen=True)
class GremlinOutcome:
    """What happened to one gremlin that was part of the run.

    Attributes:
        gremlin_id: The gremlin.
        verdict: The verdict.
        killing_test: The test that killed it when the run knows one, else ``None``.
        tests: The node ids the gremlin was run against.
        failure: The first failure of a killed gremlin's run, or ``None`` when the run recorded none (a gremlin that
            was not killed, or a verdict cached before failures were recorded).
    """

    gremlin_id: str
    verdict: Verdict
    killing_test: str | None
    tests: tuple[str, ...]
    failure: Failure | None = None


@dataclass(frozen=True)
class Commit:
    """The ``review`` decision that accepts a result: it keeps its verdict and is cached when it is cacheable."""


@dataclass(frozen=True)
class Reject:
    """The ``review`` decision that refuses a result.

    The gremlin is reported as ``error`` with the message ``pytest-gremlins: rejected by the runner: <reason>``, and the
    result is never cached.

    Attributes:
        reason: Why the result was refused.
    """

    reason: str


Decision: TypeAlias = Commit | Reject
"""What ``review`` returns for one outcome."""


@dataclass(frozen=True)
class RunResult:
    """The result of ``run``.

    Attributes:
        exit_code: The pytest exit code of the run.
        inventory: What the run found, or ``None`` when it stopped before any gremlin was found (a red baseline).
        outcomes: One entry per gremlin that took part, in run order.
    """

    exit_code: int
    inventory: Inventory | None
    outcomes: tuple[GremlinOutcome, ...]


def _checked_review_batch_size(value: object) -> None:
    """Raise ``TypeError`` or ``ValueError`` when ``value`` is neither ``None`` nor an ``int`` of at least 1."""
    if value is None:
        return
    if not isinstance(value, int) or isinstance(value, bool):
        raise TypeError(f'review_batch_size must be an int or None, got {value!r}')
    if value < 1:
        raise ValueError(f'review_batch_size must be at least 1, got {value}')


def run(
    pytest_args: Sequence[str],
    *,
    plan: Callable[[Inventory], Sequence[GremlinPlan]] | None = None,
    cache_namespace: str = '',
    plugins: Sequence[object] = (),
    review: Callable[[Sequence[GremlinOutcome]], Sequence[Decision]] | None = None,
    review_batch_size: int | None = None,
) -> RunResult:
    """Run a mutation pass in this process and return what happened to each gremlin.

    Args:
        pytest_args: The arguments to give pytest, as on the command line. ``--gremlins`` is added for you.
        plan: Called once with the ``Inventory`` after the baseline run is green. It returns the gremlins to run.
            The order of the returned entries is the run order, a gremlin left out does not run, and an entry that
            names its tests runs against exactly those. When every entry names its tests the coverage pre-scan is
            skipped. ``None`` runs every gremlin the way the command line does.
        cache_namespace: Keeps cached verdicts apart from those of another caller that uses ``--gremlin-cache`` on the
            same project. Verdicts cached under one namespace are never read under another. A run with ``review`` and no
            namespace uses a reserved namespace of its own, so it never reuses command-line verdicts. A run that
            gives the same ``cache_namespace`` but no ``review`` writes unreviewed verdicts under it: keep reviewed
            and unreviewed callers on different namespaces.
        plugins: Extra pytest plugin objects to register for the run.
        review: Deferred recording. When given, no verdict is cached while the gremlins run. After the mutation phase
            (pooled and batch confirmation included) it is called with the outcomes this run produced, in run order,
            and returns one ``Commit`` or ``Reject`` per outcome, in the same order. Cache hits and pardoned gremlins
            are not reviewed, and with nothing to review it is not called. A committed result is cached when it is
            cacheable; a rejected one is reported as ``error`` and never cached. Each batch is committed and flushed
            before the next call. ``None`` keeps the default: results are cached as they arrive.
        review_batch_size: The most outcomes one ``review`` call gets. ``None`` means one call with all of them.
            ``review`` is called only after the mutation phase ends, so the size does not limit what a killed run
            loses before then: it bounds the loss once the review phase has started.

    Returns:
        The exit code, the inventory and the outcomes.

    Raises:
        PlanError: ``plan`` returned something that is not a sequence of entries, an entry that is not a
            ``GremlinPlan``, an unknown or repeated gremlin id, an unknown test, or an empty test list.
        ReviewError: ``review`` returned a different number of decisions than outcomes, or something that is not a
            ``Commit`` or ``Reject``. Nothing from that batch or a later one is cached.
        TypeError: ``review_batch_size`` is not an ``int`` (a ``bool`` is not accepted either) and not ``None``.
        ValueError: ``review_batch_size`` is below 1.
        Exception: Whatever ``plan`` or ``review`` itself raised (``AbortRun`` aside), re-raised unchanged once the
            pytest run it cut short has ended.
    """
    _checked_review_batch_size(review_batch_size)
    # Imported here, not at the top: _api_plugin imports this module for its types, and this module stays the leaf
    # of that pair, so importing the public types never loads the mutation plugin.
    from pytest_gremlins import _api_plugin  # noqa: PLC0415

    api_plugin = _api_plugin.ApiPlugin(plan, cache_namespace, review, review_batch_size)
    try:
        exit_code = pytest.main([*pytest_args, '--gremlins'], plugins=[api_plugin, *plugins])
    except Exception:
        # An error while the run shuts down (the cache failing to close) must not hide what the callback raised.
        api_plugin.raise_callback_failure()
        raise
    api_plugin.raise_callback_failure()
    return RunResult(
        exit_code=int(exit_code),
        inventory=api_plugin.inventory,
        outcomes=api_plugin.outcomes,
    )
