"""Tests for the GremlinOperator protocol."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.operators.protocol import GremlinOperator

if TYPE_CHECKING:
    import ast


@pytest.mark.small
class DescribeGremlinOperatorProtocol:
    """Test the GremlinOperator protocol interface."""

    def it_protocol_defines_name_property(self) -> None:
        assert hasattr(GremlinOperator, 'name')

    def it_protocol_defines_description_property(self) -> None:
        assert hasattr(GremlinOperator, 'description')

    def it_protocol_defines_can_mutate_method(self) -> None:
        assert hasattr(GremlinOperator, 'can_mutate')

    def it_protocol_defines_mutate_method(self) -> None:
        assert hasattr(GremlinOperator, 'mutate')

    def it_protocol_is_runtime_checkable(self) -> None:
        class DummyOperator:
            @property
            def name(self) -> str:
                return 'dummy'

            @property
            def description(self) -> str:
                return 'A dummy operator'

            def can_mutate(self, node: ast.AST) -> bool:  # noqa: ARG002
                return False

            def mutate(self, node: ast.AST) -> list[ast.AST]:  # noqa: ARG002
                return []

        assert isinstance(DummyOperator(), GremlinOperator)
