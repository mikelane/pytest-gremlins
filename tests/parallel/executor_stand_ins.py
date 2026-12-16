"""A ProcessPoolExecutor that starts nothing, for tests that hand a pool a set of worker pids to kill."""

from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from multiprocessing import Process
from typing import TYPE_CHECKING

from pytest_gremlins._typing_compat import override

if TYPE_CHECKING:
    from collections.abc import Iterable


class StandInExecutor(ProcessPoolExecutor):
    """Reports ``worker_pids`` as its workers and records every ``shutdown`` as ``(wait, cancel_futures)``.

    ``__init__`` does not call the base class: that would create the queues and semaphores of a real executor.
    """

    def __init__(self, worker_pids: Iterable[int] = ()) -> None:
        self._processes = {pid: Process() for pid in worker_pids}  # unstarted: the pool reads only the pids
        self.shutdowns: list[tuple[bool, bool]] = []

    @override
    def shutdown(self, wait: bool = True, *, cancel_futures: bool = False) -> None:
        self.shutdowns.append((wait, cancel_futures))
