"""The built-in mutation operators, listed once and in registry order."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pytest_gremlins.operators.arithmetic import ArithmeticOperator
from pytest_gremlins.operators.boolean import BooleanOperator
from pytest_gremlins.operators.boundary import BoundaryOperator
from pytest_gremlins.operators.comparison import ComparisonOperator
from pytest_gremlins.operators.return_value import ReturnOperator

if TYPE_CHECKING:
    from pytest_gremlins.operators.protocol import GremlinOperator

DEFAULT_OPERATORS: tuple[tuple[type[GremlinOperator], str], ...] = (
    (ComparisonOperator, 'comparison'),
    (ArithmeticOperator, 'arithmetic'),
    (BooleanOperator, 'boolean'),
    (BoundaryOperator, 'boundary'),
    (ReturnOperator, 'return'),
)
"""Each built-in operator class with its name, in the order the default registry holds them.

The names are listed so the cache key can identify the default sequence without constructing operators.
"""
