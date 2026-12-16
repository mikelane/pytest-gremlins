"""Tests for the single list of built-in operators."""

from __future__ import annotations

import pytest

from pytest_gremlins.instrumentation.transformer import get_default_registry
from pytest_gremlins.operators import (
    ArithmeticOperator,
    BooleanOperator,
    BoundaryOperator,
    ComparisonOperator,
    ReturnOperator,
)
from pytest_gremlins.operators.defaults import DEFAULT_OPERATORS


@pytest.mark.small
class DescribeDefaultOperators:
    def it_lists_the_built_in_operators_in_registry_order(self) -> None:
        expected = (
            (ComparisonOperator, 'comparison'),
            (ArithmeticOperator, 'arithmetic'),
            (BooleanOperator, 'boolean'),
            (BoundaryOperator, 'boundary'),
            (ReturnOperator, 'return'),
        )

        assert expected == DEFAULT_OPERATORS

    def it_names_each_operator_as_the_operator_reports_itself(self) -> None:
        reported_names = tuple((operator_class, operator_class().name) for operator_class, _ in DEFAULT_OPERATORS)

        assert reported_names == DEFAULT_OPERATORS

    def it_builds_the_default_registry_from_the_list(self) -> None:
        registered = tuple((type(operator), operator.name) for operator in get_default_registry().get_all())

        assert registered == DEFAULT_OPERATORS
