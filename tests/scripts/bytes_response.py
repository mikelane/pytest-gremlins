"""A fake ``urlopen`` response: a context manager over raw bytes."""

from __future__ import annotations

import io
from typing import (
    TYPE_CHECKING,
    Self,
)

from pytest_gremlins._typing_compat import override

if TYPE_CHECKING:
    from types import TracebackType


class BytesResponse(io.BytesIO):
    """A context-manager response whose body is raw bytes, like ``urlopen`` returns."""

    @override
    def __enter__(self) -> Self:
        return self

    @override
    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        return None
