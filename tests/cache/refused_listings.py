"""Make the operating system refuse to list a directory, for any user on any platform (#1329)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    import pytest


def refuse_to_list(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    """Make listing ``directory`` fail the way a missing read permission does; everything else still lists."""

    def _unless_refused(function: Callable[..., object]) -> Callable[..., object]:
        def _listing(path: int | str | os.PathLike[str] = '.') -> object:
            if not isinstance(path, int) and os.fspath(path) == str(directory):
                raise PermissionError(13, 'Permission denied', str(directory))
            return function(path)

        return _listing

    monkeypatch.setattr(os, 'scandir', _unless_refused(os.scandir))
    monkeypatch.setattr(os, 'listdir', _unless_refused(os.listdir))
