"""Call signatures of the reporting factory fixtures.

Each protocol mirrors the inner function its fixture in ``tests/reporting/conftest.py`` returns, so a misspelled or
mistyped keyword at a call site fails the type check instead of reaching the factory.
"""

from __future__ import annotations

from typing import (
    TYPE_CHECKING,
    Protocol,
)

from pytest_gremlins.reporting.results import GremlinResultStatus

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_gremlins.instrumentation.gremlin import Gremlin
    from pytest_gremlins.reporting.results import GremlinResult


class MakeGremlinFactory(Protocol):
    """Builds a ``Gremlin`` for ``x >= 0`` at the given position."""

    def __call__(
        self,
        file_path: str = 'test.py',
        line_number: int = 1,
        *,
        column_offset: int = 0,
        end_line_number: int | None = None,
        end_column_offset: int | None = None,
        operator_name: str = 'comparison',
        description: str = '>= to >',
    ) -> Gremlin:
        """Return a new gremlin with a unique id."""
        ...


class MakeResultFactory(Protocol):
    """Builds a ``GremlinResult`` around a fresh gremlin."""

    def __call__(
        self,
        status: GremlinResultStatus = GremlinResultStatus.ZAPPED,
        *,
        file_path: str = 'test.py',
        line_number: int = 1,
        operator_name: str = 'comparison',
        description: str = '>= to >',
        killing_test: str | None = None,
        execution_time_ms: float | None = None,
        pardon_reason: str | None = None,
        error_output: str = '',
        selected_tests: list[str] | None = None,
    ) -> GremlinResult:
        """Return a result with ``status``; a pardoned status also pardons its gremlin."""
        ...


class FailHistoryWrite(Protocol):
    """Makes writes to one history file raise ``error``."""

    def __call__(self, history_path: Path, error: OSError, *, leave_content: str | None = None) -> None:
        """Patch ``Path.write_text`` so writes to ``history_path`` (and its temporary sibling) fail."""
        ...
