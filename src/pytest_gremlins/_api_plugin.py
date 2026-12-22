"""Private plumbing behind :func:`pytest_gremlins.api.run`.

``api.run`` registers an :class:`ApiPlugin` with the pytest run it starts. The plugin hands the mutation plugin one
callback on the gremlin session; the mutation plugin calls it once the baseline is green and the gremlins are known.
Nothing here is public API.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins import api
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
        test_ids=tuple(gremlin_session.test_node_ids),
    )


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

    def pytest_sessionstart(self, session: pytest.Session) -> None:
        gremlin_session = _session_for(session.config)
        if gremlin_session is not None:
            gremlin_session.selection_hook = self._record_inventory

    def _record_inventory(self, gremlin_session: GremlinSession) -> None:
        self.inventory = _inventory_of(gremlin_session)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> Generator[None, None, None]:
        yield
        gremlin_session = _session_for(session.config)
        if gremlin_session is None:
            return
        self.outcomes = tuple(
            api.GremlinOutcome(
                gremlin_id=result.gremlin.gremlin_id,
                verdict=result.status.value,
                killing_test=result.killing_test,
                tests=tuple(result.selected_tests),
            )
            for result in gremlin_session.results
        )
