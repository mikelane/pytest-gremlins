"""Helpers that record the SQL statements SQLite runs, so tests assert counts instead of wall-clock time."""

from __future__ import annotations

from contextlib import (
    contextmanager,
    suppress,
)
import sqlite3
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator

    import pytest

    from pytest_gremlins.cache.store import ResultStore


def record_commits(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every COMMIT statement run on connections opened after this call.

    Hooks the public ``sqlite3.connect`` entry point, so tests never reach into
    the private connection of the object under test. Commits issued while the
    object opens its database (schema creation) are recorded too; call
    ``commits.clear()`` after construction to count only later activity.

    Returns:
        A list that grows by one entry per commit.
    """
    commits: list[str] = []
    real_connect = sqlite3.connect

    def record(statement: str) -> None:
        if statement.strip().upper() == 'COMMIT':
            commits.append(statement)

    def connect_and_record(*args: object, **kwargs: object) -> sqlite3.Connection:
        connection = real_connect(*args, **kwargs)  # type: ignore[call-overload]
        connection.set_trace_callback(record)
        return connection  # type: ignore[no-any-return]

    monkeypatch.setattr(sqlite3, 'connect', connect_and_record)
    return commits


def record_statements(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every SQL statement run on connections opened after this call.

    Same hook as ``record_commits``; statements carry their bound values, so a
    recorded SELECT can be passed to ``EXPLAIN QUERY PLAN`` as-is.

    Returns:
        A list that grows by one entry per statement.
    """
    statements: list[str] = []
    real_connect = sqlite3.connect

    def connect_and_record(*args: object, **kwargs: object) -> sqlite3.Connection:
        connection = real_connect(*args, **kwargs)  # type: ignore[call-overload]
        connection.set_trace_callback(statements.append)
        return connection  # type: ignore[no-any-return]

    monkeypatch.setattr(sqlite3, 'connect', connect_and_record)
    return statements


@contextmanager
def traced_statements(store: ResultStore) -> Iterator[list[str]]:
    """Record every SQL statement an already-open store runs inside the ``with`` block.

    The one place tests reach into the store's connection, so a rename of that
    attribute breaks one helper instead of every statement-count test. Tracing
    stops on exit, whether or not the block raised. Enter the store's own ``with``
    inside this block (``with traced_statements(store) as statements, store:``) to count
    the statements ``close`` runs; a store already closed on exit is tolerated.

    Yields:
        A list that grows by one entry per statement.
    """
    statements: list[str] = []
    store._conn.set_trace_callback(statements.append)
    try:
        yield statements
    finally:
        with suppress(sqlite3.ProgrammingError):
            store._conn.set_trace_callback(None)
