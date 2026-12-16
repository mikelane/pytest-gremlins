"""Shared fixtures for reporting tests.

Provides factory fixtures for creating test gremlins and results,
eliminating duplication across reporting test modules.
"""

from __future__ import annotations

import ast
import dataclasses
import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)

if TYPE_CHECKING:
    from tests.reporting.factories import (
        FailHistoryWrite,
        MakeGremlinFactory,
        MakeResultFactory,
    )


@pytest.fixture
def make_gremlin() -> MakeGremlinFactory:
    """Factory fixture for creating test gremlins.

    Supports all parameters needed across reporting tests:
    file_path, line_number, column_offset, end_line_number,
    end_column_offset, operator_name, and description.
    """
    counter = 0

    def _make_gremlin(
        file_path: str = 'test.py',
        line_number: int = 1,
        *,
        column_offset: int = 0,
        end_line_number: int | None = None,
        end_column_offset: int | None = None,
        operator_name: str = 'comparison',
        description: str = '>= to >',
    ) -> Gremlin:
        nonlocal counter
        counter += 1
        node = ast.parse('x >= 0', mode='eval').body
        node.lineno = line_number
        node.col_offset = column_offset
        node.end_lineno = end_line_number or line_number
        node.end_col_offset = end_column_offset or (column_offset + 6)
        return Gremlin(
            gremlin_id=f'g{counter:03d}',
            file_path=file_path,
            line_number=line_number,
            original_node=node,
            mutated_node=ast.parse('x > 0', mode='eval').body,
            operator_name=operator_name,
            description=description,
        )

    return _make_gremlin


@pytest.fixture
def make_result(make_gremlin: MakeGremlinFactory) -> MakeResultFactory:
    """Factory fixture for creating test results.

    Supports all parameters needed across reporting tests:
    status, file_path, line_number, operator_name, description,
    killing_test, execution_time_ms, and selected_tests.
    """

    def _make_result(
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
        gremlin = make_gremlin(
            file_path=file_path,
            line_number=line_number,
            operator_name=operator_name,
            description=description,
        )
        if status == GremlinResultStatus.PARDONED:
            gremlin = dataclasses.replace(
                gremlin,
                pardoned=True,
                pardon_reason=pardon_reason or 'equivalent: default test reason',
            )
        return GremlinResult(
            gremlin=gremlin,
            status=status,
            killing_test=killing_test,
            execution_time_ms=execution_time_ms,
            error_output=error_output,
            selected_tests=selected_tests if selected_tests is not None else [],
        )

    return _make_result


@pytest.fixture
def failing_history_write(monkeypatch: pytest.MonkeyPatch) -> FailHistoryWrite:
    """Make writes to one history file raise, while every other write keeps working.

    Call it with the history path and the error to raise. A write to the history file itself fails, and so does
    a write to its temporary sibling (``.<name>.*.tmp`` next to the symlink-resolved file). ``leave_content`` is
    written to the file being written first, to mimic a write that fails after it already truncated or clobbered
    that file.
    """

    def _fail(history_path: Path, error: OSError, *, leave_content: str | None = None) -> None:
        original_write_text = Path.write_text
        real_history_path = Path(os.path.realpath(history_path))

        def _is_history_write(path: Path) -> bool:
            if path == history_path:
                return True
            return (
                path.parent == real_history_path.parent
                and path.name.startswith(f'.{real_history_path.name}.')
                and path.name.endswith('.tmp')
            )

        def _write_text(
            self: Path, data: str, encoding: str | None = None, errors: str | None = None, newline: str | None = None
        ) -> int:
            if _is_history_write(self):
                if leave_content is not None:
                    original_write_text(self, leave_content, encoding='utf-8')
                raise error
            return original_write_text(self, data, encoding=encoding, errors=errors, newline=newline)

        monkeypatch.setattr(Path, 'write_text', _write_text)

    return _fail
