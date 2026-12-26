"""Private plumbing behind :func:`pytest_gremlins.api.run`.

``api.run`` registers an :class:`ApiPlugin` with the pytest run it starts. The plugin hands the mutation plugin one
callback on the gremlin session; the mutation plugin calls it once the baseline is green and the gremlins are known.
Nothing here is public API.
"""

from __future__ import annotations

from collections.abc import (
    Iterable,
    Sequence,
)
import contextlib
import reprlib
import sqlite3
from typing import (
    TYPE_CHECKING,
    TypeVar,
)

import pytest

from pytest_gremlins import api
from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    UNKNOWN_KILLING_TEST,
)
from pytest_gremlins.plugin import (
    GremlinSession,
    _cache_flusher_for,
    _cache_gremlin_result,
    _queue_terminal_notice,
    _session_for,
)
from pytest_gremlins.recording import (
    ResultRecorder,
    is_reviewable,
    rejected_result,
)

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Collection,
        Generator,
    )

    from pytest_gremlins.instrumentation.gremlin import Gremlin
    from pytest_gremlins.reporting.results import GremlinResult

_Item = TypeVar('_Item')


def _inventory_of(gremlin_session: GremlinSession) -> api.Inventory:
    return api.Inventory(
        gremlins=tuple(
            api.GremlinInfo(
                gremlin_id=gremlin.gremlin_id,
                file_path=gremlin.file_path,
                line_number=gremlin.line_number,
                operator_name=gremlin.operator_name,
                description=gremlin.description,
                pardoned=gremlin.pardoned,
                pardon_reason=gremlin.pardon_reason,
            )
            for gremlin in gremlin_session.gremlins
        ),
        skipped_files=tuple(api.SkippedFile(path, reason) for path, reason in gremlin_session.skipped_files.items()),
        tests=tuple(gremlin_session.test_node_ids),
    )


def _entries_of(returned: object) -> tuple[object, ...]:
    """Return the plan callback's entries, or raise ``PlanError`` naming a value that holds no entries."""
    if not isinstance(returned, Iterable):
        raise api.PlanError(f'the plan callback returned {returned!r}, which is not a sequence of GremlinPlan entries')
    return tuple(returned)


def _validated_plan_entries(entries: Sequence[object], gremlin_session: GremlinSession) -> tuple[api.GremlinPlan, ...]:
    """Return the entries as ``GremlinPlan`` values, or raise ``PlanError`` naming the first the run cannot honor."""
    known_gremlins = {gremlin.gremlin_id for gremlin in gremlin_session.gremlins}
    seen: set[str] = set()
    accepted: list[api.GremlinPlan] = []
    for entry in entries:
        if not isinstance(entry, api.GremlinPlan):
            raise api.PlanError(f'the plan returned {entry!r}, which is not a GremlinPlan')
        if entry.gremlin_id not in known_gremlins:
            raise api.PlanError(f'the plan names gremlin {entry.gremlin_id!r}, which is not in the inventory')
        if entry.gremlin_id in seen:
            raise api.PlanError(f'the plan names gremlin {entry.gremlin_id!r} more than once')
        seen.add(entry.gremlin_id)
        accepted.append(entry)
        if entry.tests is None:
            continue
        if not entry.tests:
            raise api.PlanError(
                f'the plan gives gremlin {entry.gremlin_id!r} an empty test list; '
                'leave tests as None to let coverage choose them'
            )
        for test_id in entry.tests:
            if test_id not in gremlin_session.test_node_ids:
                raise api.PlanError(
                    f'the plan runs gremlin {entry.gremlin_id!r} against {test_id!r}, which was not collected'
                )
    return tuple(accepted)


# Internal labels that stand in for a killing test; neither is a test node id.
_INTERNAL_KILLING_TEST_LABELS = frozenset({UNKNOWN_KILLING_TEST, COLLECTION_KILLING_TEST})


def _failure_of(phase: api.FailurePhase | None, killing_test: str | None) -> api.Failure | None:
    """Return the public failure for a recorded phase, or ``None`` when the run recorded no failure."""
    if phase is None:
        return None
    return api.Failure(test=killing_test, phase=phase)


def _outcome_of(result: GremlinResult) -> api.GremlinOutcome:
    """Map one internal result to its public outcome; the internal killer labels become ``None``."""
    killing_test = None if result.killing_test in _INTERNAL_KILLING_TEST_LABELS else result.killing_test
    return api.GremlinOutcome(
        gremlin_id=result.gremlin.gremlin_id,
        verdict=result.status.value,
        killing_test=killing_test,
        tests=tuple(result.selected_tests),
        failure=_failure_of(result.failure_phase, killing_test),
    )


def _in_run_order(results: Iterable[GremlinResult], gremlins: Sequence[Gremlin]) -> list[GremlinResult]:
    """Return ``results`` in the order of ``gremlins``; parallel runs collect them in another order."""
    run_index_by_gremlin_id = {gremlin.gremlin_id: index for index, gremlin in enumerate(gremlins)}
    return sorted(results, key=lambda result: run_index_by_gremlin_id[result.gremlin.gremlin_id])


def _split_by_reviewability(
    results: Iterable[GremlinResult], cache_hit_ids: Collection[str]
) -> tuple[list[GremlinResult], list[GremlinResult]]:
    """Return the results that came from running their gremlin, then the cache hits and pardons, each in order."""
    reviewable: list[GremlinResult] = []
    unreviewable: list[GremlinResult] = []
    for result in results:
        if is_reviewable(result, cache_hit_ids):
            reviewable.append(result)
        else:
            unreviewable.append(result)
    return reviewable, unreviewable


def _wrong_count(count: int, expected_count: int) -> api.ReviewError:
    return api.ReviewError(
        f'the review callback returned {count} decisions for {expected_count} outcomes; '
        'it must return exactly one per outcome, in the same order'
    )


def checked_decisions(returned: object, expected_count: int) -> list[api.Decision]:
    """Return the decisions ``review`` gave, or raise ``ReviewError`` naming what is wrong with them.

    The length is checked before the items are read, so a sequence of the wrong length is never walked.
    """
    if isinstance(returned, str) or not isinstance(returned, Sequence):
        raise api.ReviewError(
            f'the review callback returned {reprlib.repr(returned)}, which is not a sequence of decisions'
        )
    if len(returned) != expected_count:
        raise _wrong_count(len(returned), expected_count)
    returned_decisions = tuple(returned)
    if len(returned_decisions) != expected_count:
        raise _wrong_count(len(returned_decisions), expected_count)
    decisions: list[api.Decision] = []
    for position, decision in enumerate(returned_decisions):
        if not isinstance(decision, (api.Commit, api.Reject)):
            raise api.ReviewError(
                f'the review callback returned {reprlib.repr(decision)}, which is not a Commit or a Reject'
            )
        if isinstance(decision, api.Reject) and not isinstance(decision.reason, str):
            raise api.ReviewError(
                f'the review callback returned a Reject at decision {position} whose reason '
                f'{reprlib.repr(decision.reason)} is not a string'
            )
        decisions.append(decision)
    return decisions


def _abort_notice(abort: api.AbortRun, decided_count: int, reviewed_count: int) -> str:
    """Return the terminal line that says how far the review got when the callback aborted the run."""
    notice = (
        f'pytest-gremlins: the review callback aborted the run after {decided_count} of {reviewed_count} '
        'outcomes were decided'
    )
    reason = str(abort)
    return f'{notice}: {reason}' if reason else notice


def _batches_of(results: Sequence[_Item], batch_size: int | None) -> list[Sequence[_Item]]:
    """Split ``results`` into review batches of at most ``batch_size``; ``None`` makes one batch with all of them."""
    if not results:
        return []
    size = len(results) if batch_size is None else batch_size
    return [results[start : start + size] for start in range(0, len(results), size)]


def _cache_writer_for(gremlin_session: GremlinSession) -> Callable[[Gremlin, Sequence[str], GremlinResult], None]:
    """Return the function that stores a committed result in the session cache, as a run without review would."""

    def write(gremlin: Gremlin, selected_tests: Sequence[str], result: GremlinResult) -> None:
        _cache_gremlin_result(gremlin, selected_tests, result, gremlin_session)

    return write


def _review_failure_notice(failure: Exception, batch_number: int, stored_count: int | None) -> str:
    """Return the terminal line that says a raising review callback left the run without reports.

    ``stored_count`` is how many verdicts of this review are in the cache database; ``None`` means the run has no cache.
    """
    notice = (
        f'pytest-gremlins: the review callback raised {type(failure).__name__} on batch {batch_number}; '
        'no reports written'
    )
    if stored_count is None:
        return f'{notice}.'
    outcomes = f'{stored_count} outcome' if stored_count == 1 else f'{stored_count} outcomes'
    return f'{notice}, {outcomes} committed to the cache.'


def _queue_review_failure_notice(
    gremlin_session: GremlinSession, failure: Exception, batch_number: int, flushed_before: int
) -> None:
    """Queue the review failure line with the number of verdicts of this review that are in the cache database.

    Tries one more flush first. Verdicts still waiting after it may be stored when the cache closes, so the line is held
    back until then and counts what the database holds at that point.
    """
    cache = gremlin_session.cache
    if not gremlin_session.cache_enabled or cache is None:
        _queue_terminal_notice(gremlin_session, _review_failure_notice(failure, batch_number, None))
        return
    with contextlib.suppress(sqlite3.Error, OSError):
        cache.flush()

    def notice() -> str:
        return _review_failure_notice(failure, batch_number, cache.flushed_count - flushed_before)

    if cache.pending_count:
        gremlin_session.late_notices.append(notice)
    else:
        _queue_terminal_notice(gremlin_session, notice())


def _plan_failure_notice(failure: Exception) -> str:
    """Return the terminal line that says a raising plan callback left the run without reports."""
    return f'pytest-gremlins: the plan callback raised {type(failure).__name__}; no reports written.'


def _decide_batch(
    review: Callable[[Sequence[api.GremlinOutcome]], Sequence[api.Decision]],
    recorder: ResultRecorder,
    batch: Sequence[GremlinResult],
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Ask ``review`` about one batch, cache what it commits and flush before the next batch."""
    decisions = checked_decisions(review([_outcome_of(result) for result in batch]), len(batch))
    flusher = _cache_flusher_for(gremlin_session)
    write = _cache_writer_for(gremlin_session)
    decided: list[GremlinResult] = []
    for result, decision in zip(batch, decisions, strict=True):
        if isinstance(decision, api.Reject):
            recorder.drop(result.gremlin.gremlin_id)
            decided.append(rejected_result(result, decision.reason))
            continue
        recorder.commit(result, write)
        flusher.note_result()
        decided.append(result)
    flusher.flush()
    return decided


class ApiPlugin:
    """Collects the inventory and the outcomes of one ``api.run``, applies its plan and reviews its results."""

    def __init__(
        self,
        plan: Callable[[api.Inventory], Sequence[api.GremlinPlan]] | None,
        cache_namespace: str,
        review: Callable[[Sequence[api.GremlinOutcome]], Sequence[api.Decision]] | None = None,
        review_batch_size: int | None = None,
    ) -> None:
        self._plan = plan
        self._cache_namespace = cache_namespace
        self._review = review
        self._review_batch_size = review_batch_size
        self.inventory: api.Inventory | None = None
        self.outcomes: tuple[api.GremlinOutcome, ...] = ()
        self._callback_failure: Exception | None = None
        self._aborted = False

    def raise_callback_failure(self) -> None:
        """Raise what the plan or review callback raised, now that the pytest run it cut short has ended."""
        if self._callback_failure is not None:
            raise self._callback_failure

    def pytest_sessionstart(self, session: pytest.Session) -> None:
        gremlin_session = _session_for(session.config)
        if gremlin_session is not None:
            gremlin_session.selection_hook = self._apply_plan
            if self._review is not None:
                gremlin_session.recorder = ResultRecorder()
                gremlin_session.review_hook = self._review_results

    def _apply_plan(self, gremlin_session: GremlinSession) -> None:
        gremlin_session.cache_key_namespace = self._cache_namespace
        gremlin_session.reviewed_run = self._review is not None
        self.inventory = _inventory_of(gremlin_session)
        if self._plan is None:
            return
        try:
            entries = _validated_plan_entries(_entries_of(self._plan(self.inventory)), gremlin_session)
        except Exception as failure:
            self._callback_failure = failure
            gremlin_session.gremlins = []
            gremlin_session.reports_withheld = True
            _queue_terminal_notice(gremlin_session, _plan_failure_notice(failure))
            return
        gremlins_by_id = {gremlin.gremlin_id: gremlin for gremlin in gremlin_session.gremlins}
        gremlin_session.gremlins = [gremlins_by_id[entry.gremlin_id] for entry in entries]
        gremlin_session.explicit_selections = {
            entry.gremlin_id: entry.tests for entry in entries if entry.tests is not None
        }
        gremlin_session.skip_coverage_prescan = all(entry.tests is not None for entry in entries)

    def _review_results(self, gremlin_session: GremlinSession) -> None:
        """Review what the run produced, batch by batch, and leave only decided results on the session."""
        review = self._review
        recorder = gremlin_session.recorder
        # The hook is installed together with the recorder, and only when a review callback was given.
        assert review is not None  # noqa: S101
        assert recorder is not None  # noqa: S101
        ordered = _in_run_order(gremlin_session.results, gremlin_session.gremlins)
        reviewable, unreviewable = _split_by_reviewability(ordered, gremlin_session.cache_hit_ids)
        decided: list[GremlinResult] = []
        batch_number = 0
        flushed_before = 0 if gremlin_session.cache is None else gremlin_session.cache.flushed_count
        try:
            for batch in _batches_of(reviewable, self._review_batch_size):
                batch_number += 1
                decided.extend(_decide_batch(review, recorder, batch, gremlin_session))
        except api.AbortRun as abort:
            self._aborted = True
            _queue_terminal_notice(gremlin_session, _abort_notice(abort, len(decided), len(reviewable)))
        except Exception as failure:
            self._callback_failure = failure
            gremlin_session.reports_withheld = True
            _queue_review_failure_notice(gremlin_session, failure, batch_number, flushed_before)
        gremlin_session.results = _in_run_order([*unreviewable, *decided], gremlin_session.gremlins)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> Generator[None, None, None]:
        yield
        if self._aborted:
            session.exitstatus = pytest.ExitCode.INTERRUPTED
        gremlin_session = _session_for(session.config)
        if gremlin_session is None:
            return
        self.outcomes = tuple(
            _outcome_of(result) for result in _in_run_order(gremlin_session.results, gremlin_session.gremlins)
        )
