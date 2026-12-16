"""Wrap ``process_tree._start`` so a test can act on the child the moment it exists."""

from __future__ import annotations

from typing import (
    TYPE_CHECKING,
    ParamSpec,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    import subprocess

Arguments = ParamSpec('Arguments')


def after_start(
    real_start: Callable[Arguments, subprocess.Popen[bytes]],
    on_started: Callable[[subprocess.Popen[bytes]], None],
) -> Callable[Arguments, subprocess.Popen[bytes]]:
    """Return ``real_start`` with the same signature that calls ``on_started`` with each child before returning it."""

    def start(*args: Arguments.args, **kwargs: Arguments.kwargs) -> subprocess.Popen[bytes]:
        process = real_start(*args, **kwargs)
        on_started(process)
        return process

    return start
