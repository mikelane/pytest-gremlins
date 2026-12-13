"""Wraps a stdlib callable so a test double can forward whatever arguments it was called with."""

from __future__ import annotations

from typing import (
    TYPE_CHECKING,
    TypeVar,
)

if TYPE_CHECKING:
    from collections.abc import Callable

_Result = TypeVar('_Result')


def forwardable(function: Callable[..., _Result]) -> Callable[..., _Result]:
    """Return ``function`` typed to accept any arguments, so a spy can pass its own ``*args`` and ``**kwargs`` on."""
    return function
