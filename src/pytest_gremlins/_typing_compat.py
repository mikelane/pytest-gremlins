"""Typing helpers that differ between the supported Python versions.

``typing.override`` exists from Python 3.12; the floor is 3.11 and the runtime dependencies are only ``coverage``
and ``pytest``. Type checkers read ``typing_extensions`` (a dev-only transitive dependency), and 3.11 at run time
gets an identity decorator, so nothing here needs a package beyond the standard library.
"""

from __future__ import annotations

import sys
from typing import (
    TYPE_CHECKING,
    TypeVar,
)

_Method = TypeVar('_Method')

if TYPE_CHECKING:
    from typing_extensions import override
elif sys.version_info >= (3, 12):
    from typing import override
else:

    def override(method: _Method) -> _Method:
        """Return ``method`` unchanged: ``typing.override`` is not available before Python 3.12."""
        return method


__all__ = ['override']
