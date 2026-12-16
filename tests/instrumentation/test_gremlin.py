"""Tests for the Gremlin dataclass that represents a mutation."""

from __future__ import annotations

import ast

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin


@pytest.fixture
def sample_gremlin() -> Gremlin:
    return Gremlin(
        gremlin_id='g001',
        file_path='example.py',
        line_number=10,
        original_node=ast.parse('a < b', mode='eval').body,
        mutated_node=ast.parse('a <= b', mode='eval').body,
        operator_name='comparison',
        description='< to <=',
    )


def _set_attribute(target: object, name: str, value: object) -> None:
    setattr(target, name, value)


@pytest.mark.small
class DescribeGremlinCreation:
    """Test Gremlin dataclass creation and attributes."""

    def it_stores_id(self, sample_gremlin: Gremlin) -> None:
        assert sample_gremlin.gremlin_id == 'g001'

    def it_stores_file_path(self, sample_gremlin: Gremlin) -> None:
        assert sample_gremlin.file_path == 'example.py'

    def it_stores_line_number(self, sample_gremlin: Gremlin) -> None:
        assert sample_gremlin.line_number == 10

    def it_stores_operator_name(self, sample_gremlin: Gremlin) -> None:
        assert sample_gremlin.operator_name == 'comparison'

    def it_stores_description(self, sample_gremlin: Gremlin) -> None:
        assert sample_gremlin.description == '< to <='

    def it_rejects_assignment_to_a_field(self, sample_gremlin: Gremlin) -> None:
        with pytest.raises(AttributeError):
            _set_attribute(sample_gremlin, 'gremlin_id', 'g002')
