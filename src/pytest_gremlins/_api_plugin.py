"""Private plumbing behind :func:`pytest_gremlins.api.run`.

``api.run`` registers an :class:`ApiPlugin` with the pytest run it starts. The plugin hands the mutation plugin one
callback on the gremlin session; the mutation plugin calls it once the baseline is green and the gremlins are known.
Nothing here is public API.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins import api
from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    UNKNOWN_KILLING_TEST,
)
from pytest_gremlins.plugin import (
    GremlinSession,
    _session_for,
)

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Generator,
        Sequence,
    )

    from pytest_gremlins.reporting.results import GremlinResult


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


# The internal results carry the phase as the child recorded it; this is the one place it becomes the public type.
_PUBLIC_FAILURE_PHASES: dict[str, api.FailurePhase] = {
    'setup': 'setup',
    'call': 'call',
    'teardown': 'teardown',
    'collection': 'collection',
}


def _failure_of(phase: str | None, killing_test: str | None) -> api.Failure | None:
    """Return the public failure for a recorded phase, or ``None`` when the run recorded no failure."""
    public_phase = _PUBLIC_FAILURE_PHASES.get(phase or '')
    if public_phase is None:
        return None
    return api.Failure(test=killing_test, phase=public_phase)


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


def _in_run_order(gremlin_session: GremlinSession) -> list[GremlinResult]:
    """Return the session's results in the order of its gremlins; parallel runs collect them in another order."""
    position = {gremlin.gremlin_id: index for index, gremlin in enumerate(gremlin_session.gremlins)}
    return sorted(gremlin_session.results, key=lambda result: position[result.gremlin.gremlin_id])


class ApiPlugin:
    """Collects the inventory and the outcomes of one ``api.run`` and applies its plan."""

    def __init__(
        self,
        plan: Callable[[api.Inventory], Sequence[api.GremlinPlan]] | None,
        cache_namespace: str,
    ) -> None:
        self._plan = plan
        self._cache_namespace = cache_namespace
        self.inventory: api.Inventory | None = None
        self.outcomes: tuple[api.GremlinOutcome, ...] = ()
        self._plan_failure: Exception | None = None

    def raise_plan_failure(self) -> None:
        """Raise what the plan callback raised, now that the pytest run it cut short has ended."""
        if self._plan_failure is not None:
            raise self._plan_failure

    def pytest_sessionstart(self, session: pytest.Session) -> None:
        gremlin_session = _session_for(session.config)
        if gremlin_session is not None:
            gremlin_session.selection_hook = self._apply_plan

    def _apply_plan(self, gremlin_session: GremlinSession) -> None:
        gremlin_session.cache_key_namespace = self._cache_namespace
        self.inventory = _inventory_of(gremlin_session)
        if self._plan is None:
            return
        try:
            entries = _validated_plan_entries(_entries_of(self._plan(self.inventory)), gremlin_session)
        except Exception as failure:
            self._plan_failure = failure
            gremlin_session.gremlins = []
            return
        gremlins_by_id = {gremlin.gremlin_id: gremlin for gremlin in gremlin_session.gremlins}
        gremlin_session.gremlins = [gremlins_by_id[entry.gremlin_id] for entry in entries]
        gremlin_session.explicit_selections = {
            entry.gremlin_id: entry.tests for entry in entries if entry.tests is not None
        }
        gremlin_session.skip_coverage_prescan = all(entry.tests is not None for entry in entries)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> Generator[None, None, None]:
        yield
        gremlin_session = _session_for(session.config)
        if gremlin_session is None:
            return
        self.outcomes = tuple(_outcome_of(result) for result in _in_run_order(gremlin_session))
