"""The switch builders refuse a gremlin of the wrong kind or no gremlin at all (#1147).

``Gremlin.mutated_node`` is an expression or a statement. The expression switch can only hold expressions and the
statement switch only statements, so a mismatch is an error naming the gremlin rather than a malformed tree.
"""

from __future__ import annotations

import ast
import dataclasses
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.instrumentation.transformer import (
    build_switching_expression,
    build_switching_statement,
    collect_gremlins,
)

if TYPE_CHECKING:
    from pytest_gremlins.instrumentation.gremlin import Gremlin


def _comparison_gremlin() -> tuple[ast.expr, Gremlin]:
    gremlins, tree = collect_gremlins('age >= 18', 'example.py')
    statement = tree.body[0]
    assert isinstance(statement, ast.Expr)
    return statement.value, gremlins[0]


def _return_gremlin() -> tuple[ast.stmt, Gremlin]:
    _, gremlin = _comparison_gremlin()
    return ast.Return(value=ast.Constant(value=1)), dataclasses.replace(gremlin, mutated_node=ast.Return(value=None))


@pytest.mark.small
class DescribeSwitchBuildersGuard:
    def it_rejects_a_statement_gremlin_in_an_expression_switch(self) -> None:
        original, gremlin = _comparison_gremlin()
        statement_gremlin = dataclasses.replace(gremlin, mutated_node=ast.Pass())

        with pytest.raises(TypeError, match=gremlin.gremlin_id):
            build_switching_expression(original, [statement_gremlin])

    def it_rejects_an_expression_gremlin_in_a_statement_switch(self) -> None:
        original, gremlin = _return_gremlin()
        expression_gremlin = dataclasses.replace(gremlin, mutated_node=ast.Constant(value=0))

        with pytest.raises(TypeError, match=gremlin.gremlin_id):
            build_switching_statement(original, [expression_gremlin])

    def it_rejects_an_expression_switch_without_gremlins(self) -> None:
        original, _ = _comparison_gremlin()

        with pytest.raises(ValueError, match='at least one gremlin'):
            build_switching_expression(original, [])

    def it_rejects_a_statement_switch_without_gremlins(self) -> None:
        original, _ = _return_gremlin()

        with pytest.raises(ValueError, match='at least one gremlin'):
            build_switching_statement(original, [])
