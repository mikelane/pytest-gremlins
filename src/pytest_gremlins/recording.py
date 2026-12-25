"""Deferred recording: hold a run's results until the caller of :func:`pytest_gremlins.api.run` decides on them.

Every cache write in the mutation plugin goes through one function. While a review is active that function hands the
write to a :class:`ResultRecorder` instead of the cache, so nothing reaches the cache's pending list, and the
flushers and ``cache.close()`` can only ever commit rows that were approved. Nothing here is public API.
"""

from __future__ import annotations

from collections.abc import Sequence
import contextlib
from dataclasses import (
    dataclass,
    replace,
)
from typing import TYPE_CHECKING

from pytest_gremlins import api
from pytest_gremlins.reporting.results import GremlinResultStatus

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Collection,
        Generator,
    )

    from pytest_gremlins.instrumentation.gremlin import Gremlin
    from pytest_gremlins.reporting.results import GremlinResult

REJECTION_PREFIX = 'pytest-gremlins: rejected by the runner: '


@dataclass(frozen=True)
class HeldWrite:
    """A cache write the recorder kept back: the gremlin and the tests its verdict was reached against."""

    gremlin: Gremlin
    selected_tests: tuple[str, ...]


class ResultRecorder:
    """Keeps back the cache writes of a run until each result is committed or dropped."""

    def __init__(self) -> None:
        self._held: dict[str, HeldWrite] = {}
        self._releasing = False

    def hold(self, gremlin: Gremlin, selected_tests: Sequence[str]) -> bool:
        """Keep back the write for ``gremlin`` and return True, or return False while writes are being released."""
        if self._releasing:
            return False
        self._held[gremlin.gremlin_id] = HeldWrite(gremlin, tuple(selected_tests))
        return True

    def held_write(self, gremlin_id: str) -> HeldWrite | None:
        """Return the write kept back for ``gremlin_id``, or ``None`` when the run never offered one."""
        return self._held.get(gremlin_id)

    @contextlib.contextmanager
    def releasing(self) -> Generator[None]:
        """Let writes through to the cache for the duration of the block."""
        self._releasing = True
        try:
            yield
        finally:
            self._releasing = False

    def drop(self, gremlin_id: str) -> None:
        """Forget the write kept back for ``gremlin_id``; it is never cached."""
        self._held.pop(gremlin_id, None)

    def commit(
        self,
        result: GremlinResult,
        write: Callable[[Gremlin, Sequence[str], GremlinResult], None],
    ) -> None:
        """Hand the write kept back for ``result`` to ``write``, which stores it in the cache."""
        held = self._held.pop(result.gremlin.gremlin_id, None)
        if held is None:
            return
        with self.releasing():
            write(held.gremlin, held.selected_tests, result)


def rejected_result(result: GremlinResult, reason: str) -> GremlinResult:
    """Return ``result`` reported as an error that names the reviewer's reason."""
    return replace(
        result,
        status=GremlinResultStatus.ERROR,
        killing_test=None,
        failure_phase=None,
        error_output=f'{REJECTION_PREFIX}{reason}',
    )


def is_reviewable(result: GremlinResult, cache_hit_ids: Collection[str]) -> bool:
    """Return whether ``result`` came from running its gremlin: not a cache hit and not a pardon."""
    return result.status is not GremlinResultStatus.PARDONED and result.gremlin.gremlin_id not in cache_hit_ids


def checked_decisions(returned: object, expected: int) -> list[api.Commit | api.Reject]:
    """Return the decisions ``review`` gave, or raise ``ReviewError`` naming what is wrong with them."""
    if isinstance(returned, str) or not isinstance(returned, Sequence):
        raise api.ReviewError(f'the review callback returned {returned!r}, which is not a sequence of decisions')
    returned_once = tuple(returned)
    if len(returned_once) != expected:
        raise api.ReviewError(
            f'the review callback returned {len(returned_once)} decisions for {expected} outcomes; '
            'it must return exactly one per outcome, in the same order'
        )
    decisions: list[api.Commit | api.Reject] = []
    for decision in returned_once:
        if not isinstance(decision, (api.Commit, api.Reject)):
            raise api.ReviewError(f'the review callback returned {decision!r}, which is not a Commit or a Reject')
        decisions.append(decision)
    return decisions
