"""Instantiates operator classes that a test defines at run time, in modules the type checker cannot see."""

from __future__ import annotations

from typing import (
    TYPE_CHECKING,
    cast,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType

    from pytest_gremlins.operators.protocol import GremlinOperator


def instantiate_operator(owner: ModuleType, qualified_name: str) -> GremlinOperator:
    """Return an instance of the class at ``owner.<qualified_name>``, which the test wrote into a module at run time."""
    target: object = owner
    for part in qualified_name.split('.'):
        target = getattr(target, part)
    # cast: the module is built from test source at run time, so its attributes are untyped to the checker
    operator_class = cast('Callable[[], GremlinOperator]', target)
    return operator_class()
