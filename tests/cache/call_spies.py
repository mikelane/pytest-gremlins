"""Spies that forward every call to the real callable, keeping its signature for the type checker."""

from __future__ import annotations

from typing import (
    TYPE_CHECKING,
    ParamSpec,
    TypeVar,
)

if TYPE_CHECKING:
    from collections.abc import Callable

Params = ParamSpec('Params')
Result = TypeVar('Result')


def observing_calls(real: Callable[Params, Result], observe: Callable[Params, None]) -> Callable[Params, Result]:
    """Return ``real`` wrapped so ``observe`` sees the arguments of each call before ``real`` runs."""

    def spy(*args: Params.args, **kwargs: Params.kwargs) -> Result:
        observe(*args, **kwargs)
        return real(*args, **kwargs)

    return spy


def observing_results(real: Callable[Params, Result], observe: Callable[[Result], None]) -> Callable[Params, Result]:
    """Return ``real`` wrapped so ``observe`` sees the result of each call before the caller does."""

    def spy(*args: Params.args, **kwargs: Params.kwargs) -> Result:
        result = real(*args, **kwargs)
        observe(result)
        return result

    return spy
