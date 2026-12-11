"""Kill a hung pool worker together with everything it started (#976).

A worker that hangs can still own a test command, and that command can own more processes. Ending only the
worker would leave them running, so the whole tree goes: the workers are stopped so they cannot start another
command, the descendants are listed (they are reparented the moment their parent dies), then their process groups
and every process are killed. A process that starts
its own session escapes, and so does one that left the command's group after its parent died.
"""

from __future__ import annotations

from collections.abc import (
    Callable,
    Iterable,
    Iterator,
)
from contextlib import contextmanager
from contextvars import ContextVar
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

from pytest_gremlins.notices import TERMINAL_NOTICE

logger = logging.getLogger(__name__)

_TREE_WALK_BUDGET_SECONDS = 10
"""All the time an abandon step may spend listing the process table (or running ``taskkill``), across every worker."""
_PS_COLUMNS = 2
PS_COMMAND = 'ps'
FIXED_PATH_PS_COMMAND = '/bin/ps'
PROC_ROOT = Path('/proc')
_IS_WINDOWS = sys.platform == 'win32'
_WINERROR_INVALID_PARAMETER = 87
"""What Windows ``os.kill`` raises, as a plain OSError, for a pid that has already exited."""
_TH32CS_SNAPPROCESS = 0x2
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_MAX_PATH = 260
_clock: Callable[[], float] = time.monotonic
_deadline: ContextVar[float | None] = ContextVar('worker_kill_deadline', default=None)


@contextmanager
def tree_walk_budget() -> Iterator[None]:
    """Give every process listing inside the block one shared deadline; a nested block keeps the outer one (#1094).

    A slow ``ps`` would otherwise cost its timeout once per worker, and again in a fallback, before the workers
    are killed.
    """
    if _deadline.get() is not None:
        yield
        return
    token = _deadline.set(_clock() + _TREE_WALK_BUDGET_SECONDS)
    try:
        yield
    finally:
        _deadline.reset(token)


def _current_deadline() -> float:
    deadline = _deadline.get()
    return _clock() + _TREE_WALK_BUDGET_SECONDS if deadline is None else deadline


def kill_process_trees(root_pids: Iterable[int]) -> None:
    """SIGKILL each root, its descendants and their process groups (``taskkill /T /F`` on Windows).

    Every root is stopped (SIGSTOP) first, so no worker can start a test command after the process table is read.
    Then every tree is listed before any process is killed, from one snapshot of the process table that is read
    within the shared tree-walk budget. A worker that was still running when the table was read could start a
    command the snapshot missed, and that command would outlive the run.

    Killing one pool worker breaks the executor, whose manager then terminates the other workers. A worker that
    dies that way is no longer the parent of its test command, so the command can be found only if the trees
    were listed first. A stopped worker still dies from SIGKILL; if listing raises, the roots stay stopped for the
    caller's own SIGKILL of every worker.
    """
    roots = list(root_pids)
    deadline = _current_deadline()
    if _IS_WINDOWS:
        _kill_windows_trees(roots, deadline)
        return
    _stop_each(roots)
    descendants_by_root = _descendants_by_root(roots, deadline)
    process_groups: set[int] = set()
    for root_pid, descendants in descendants_by_root.items():
        process_groups |= _groups_to_signal(root_pid, descendants)
    for group in process_groups:
        _signal_or_warn(os.killpg, group, 'process group')
    for root_pid, descendants in descendants_by_root.items():
        for pid in [*descendants, root_pid]:
            _signal_or_warn(os.kill, pid, 'process')


def _kill_windows_trees(roots: list[int], deadline: float) -> None:
    """List every tree, then ``taskkill /T /F`` each root and end each listed descendant.

    ``taskkill /T`` finds a tree only from a root that is still running, and killing one worker lets the
    executor's manager terminate the others first. Windows never reparents, so the listing taken before any kill
    still names the test commands of a worker that died that way.
    """
    descendants_by_root = _descendants_by_root(roots, deadline)
    for root_pid in roots:
        _taskkill_tree(root_pid, deadline)
    sigkill_pids(pid for descendants in descendants_by_root.values() for pid in descendants)


def _descendants_by_root(roots: list[int], deadline: float) -> dict[int, list[int]]:
    children_by_parent = _children_by_parent(deadline)
    if children_by_parent is None:
        _warn_no_process_list(roots)
        children_by_parent = {}
    return {root_pid: _descendants_in(children_by_parent, root_pid) for root_pid in roots}


def sigkill_pids(pids: Iterable[int]) -> None:
    """SIGKILL each pid on its own, with no tree walk; one already gone is fine and a refusal is logged."""
    for pid in pids:
        _signal_or_warn(os.kill, pid, 'process')


def kill_children_of(root_pids: Iterable[int]) -> None:
    """Best effort, one root at a time: kill what ``descendants_of`` finds below it, and never raise."""
    for root_pid in root_pids:
        try:
            sigkill_pids(descendants_of(root_pid))
        except Exception:
            logger.warning(
                'Cannot list the descendants of worker %s; its test commands may outlive the run',
                root_pid,
                exc_info=True,
                extra=TERMINAL_NOTICE,
            )


def _stop_each(pids: list[int]) -> None:
    """SIGSTOP each pid so it cannot start a process; one that is gone or refuses is left to the SIGKILL after."""
    stop_signal = getattr(signal, 'SIGSTOP', None)
    if stop_signal is None:
        return
    for pid in pids:
        try:
            os.kill(pid, stop_signal)
        except OSError:
            logger.debug('Cannot stop process %s before listing its tree', pid)


def _kill_signal() -> int:
    """Return SIGKILL, or SIGTERM where there is none (Windows, where it ends the process outright)."""
    return getattr(signal, 'SIGKILL', signal.SIGTERM)


def _signal_or_warn(send: Callable[[int, int], None], target: int, kind: str) -> None:
    """SIGKILL ``target``; one already gone is fine, one this process may not signal survives and is logged."""
    try:
        send(target, _kill_signal())
    except ProcessLookupError:
        pass
    except PermissionError:
        logger.warning('Not permitted to kill %s %s; it may outlive the run.', kind, target, extra=TERMINAL_NOTICE)
    except OSError as error:
        if getattr(error, 'winerror', None) != _WINERROR_INVALID_PARAMETER:
            logger.warning(
                'Cannot kill %s %s (%s); it may outlive the run.', kind, target, error, extra=TERMINAL_NOTICE
            )


def _groups_to_signal(root_pid: int, descendants: list[int]) -> set[int]:
    """Return the process groups of the descendants, which also hold members whose parent died first.

    A test command that runs in its own process group (see #975) can leave a grandchild that outlives its
    parent: the parent links no longer reach it, but it is still in the command's group. Signalling that group
    ends it. The group of this process and the worker's own group are never signalled, so a descendant that
    shares them cannot take the parent run down.
    """
    own_groups = {os.getpgrp(), _group_of(root_pid)}
    return {group for pid in descendants if (group := _group_of(pid)) not in own_groups}


def _group_of(pid: int) -> int:
    try:
        return os.getpgid(pid)
    except (ProcessLookupError, PermissionError):
        return os.getpgrp()


def descendants_of(root_pid: int) -> list[int]:
    """Return every descendant pid of ``root_pid``, found through the parent links of the process table."""
    children_by_parent = _children_by_parent(_current_deadline())
    if children_by_parent is None:
        _warn_no_process_list([root_pid])
        return []
    return _descendants_in(children_by_parent, root_pid)


def _warn_no_process_list(root_pids: list[int]) -> None:
    logger.warning(
        'Cannot list the descendants of worker %s: neither `ps`, /proc nor the Windows process snapshot gave a '
        'process list; its test commands may outlive the run',
        ', '.join(str(root_pid) for root_pid in root_pids),
        extra=TERMINAL_NOTICE,
    )


def _descendants_in(children_by_parent: dict[int, list[int]], root_pid: int) -> list[int]:
    found: list[int] = []
    frontier = [root_pid]
    while frontier:
        children = children_by_parent.get(frontier.pop(), [])
        found.extend(children)
        frontier.extend(children)
    return found


def _children_by_parent(deadline: float) -> dict[int, list[int]] | None:
    """Map each pid to its children, from ``ps``, /proc where ``ps`` is missing, or a Windows process snapshot."""
    if _IS_WINDOWS:
        parent_links = _parent_links_from_windows_snapshot()
    else:
        parent_links = _parent_links_from_ps(deadline) or _parent_links_from_proc()
    if parent_links is None:
        return None
    children_by_parent: dict[int, list[int]] = {}
    for pid, parent in parent_links:
        children_by_parent.setdefault(parent, []).append(pid)
    return children_by_parent


def _parent_links_from_ps(deadline: float) -> list[tuple[int, int]] | None:
    """Read the parent links ``ps`` prints, using its output even when it exits non-zero.

    ``ps`` exits with 1 when a process ends while it lists, which happens on a busy machine; the rest of the
    listing is still good, and discarding it would leave the worker's test command running.
    """
    for ps_command in (PS_COMMAND, FIXED_PATH_PS_COMMAND):
        time_left = deadline - _clock()
        if time_left <= 0:
            break
        try:
            listing = subprocess.run(  # Intentional: lists the process table
                [ps_command, '-A', '-o', 'pid=,ppid='],
                capture_output=True,
                text=True,
                timeout=time_left,
                check=False,
            ).stdout
        except (OSError, subprocess.SubprocessError) as error:
            logger.debug('Cannot list the process table with %s: %s', ps_command, error)
            continue
        links: list[tuple[int, int]] = []
        for line in listing.splitlines():
            columns = line.split()
            if len(columns) == _PS_COLUMNS and all(column.isdigit() for column in columns):
                links.append((int(columns[0]), int(columns[1])))
        if links:
            return links
    return None


def _parent_links_from_proc() -> list[tuple[int, int]] | None:
    if not PROC_ROOT.is_dir():
        return None
    links: list[tuple[int, int]] = []
    for entry in PROC_ROOT.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat_line = (entry / 'stat').read_bytes()
        except OSError:
            continue
        # "pid (comm) state ppid ...": comm is any bytes, even spaces, parentheses and non-UTF-8, so split after the
        # last ")" and decode only the numeric fields.
        fields_after_comm = stat_line.rpartition(b')')[2].split()
        if len(fields_after_comm) > 1 and fields_after_comm[1].isdigit():
            links.append((int(entry.name), int(fields_after_comm[1])))
    return links


def _taskkill_tree(root_pid: int, deadline: float) -> None:
    time_left = deadline - _clock()
    if time_left <= 0:
        logger.warning(
            'No time left to run taskkill on worker %s; its test command may outlive it.',
            root_pid,
            extra=TERMINAL_NOTICE,
        )
        return
    try:
        subprocess.run(  # Intentional: ends a Windows process tree
            ['taskkill', '/PID', str(root_pid), '/T', '/F'],  # noqa: S607  # nosec B607
            capture_output=True,
            timeout=time_left,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        logger.warning(
            'Cannot run taskkill on worker %s; its test command may outlive it.',
            root_pid,
            exc_info=True,
            extra=TERMINAL_NOTICE,
        )


def _parent_links_from_windows_snapshot() -> list[tuple[int, int]] | None:
    """Read the parent links of a Windows process snapshot; ``None`` when it cannot be read, never an exception."""
    try:
        return _read_windows_parent_links()
    except Exception:
        logger.debug('Cannot read a snapshot of the Windows process table', exc_info=True)
        return None


def links_no_older_than_parent(
    parent_links: Iterable[tuple[int, int]], created_at: dict[int, int]
) -> list[tuple[int, int]]:
    """Keep only the links whose child started no earlier than its parent, both start times known.

    Windows never reparents and reuses pids, so a process whose parent died long ago can name a pid that a newer,
    unrelated process now holds. A real child cannot be older than its parent, so such a stale link is dropped,
    and the links left cannot form a cycle.
    """
    return [
        (pid, parent)
        for pid, parent in parent_links
        if pid in created_at and parent in created_at and created_at[pid] >= created_at[parent]
    ]


def _read_windows_parent_links() -> list[tuple[int, int]]:  # pragma: win32 cover
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    class ProcessEntry(ctypes.Structure):
        _fields_ = (
            ('dwSize', wintypes.DWORD),
            ('cntUsage', wintypes.DWORD),
            ('th32ProcessID', wintypes.DWORD),
            ('th32DefaultHeapID', ctypes.c_size_t),
            ('th32ModuleID', wintypes.DWORD),
            ('cntThreads', wintypes.DWORD),
            ('th32ParentProcessID', wintypes.DWORD),
            ('pcPriClassBase', wintypes.LONG),
            ('dwFlags', wintypes.DWORD),
            ('szExeFile', wintypes.WCHAR * _MAX_PATH),
        )

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)  # type: ignore[attr-defined,unused-ignore]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    kernel32.Process32FirstW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
    kernel32.Process32NextW.argtypes = (wintypes.HANDLE, ctypes.POINTER(ProcessEntry))
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot in (None, ctypes.c_void_p(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined,unused-ignore]
    links: list[tuple[int, int]] = []
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            links.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    created_at = {pid: started for pid, _ in links if (started := _windows_start_time(kernel32, pid)) is not None}
    return links_no_older_than_parent(links, created_at)


def _windows_start_time(kernel32: object, pid: int) -> int | None:  # pragma: win32 cover
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)  # type: ignore[attr-defined]
    if not handle:
        return None
    try:
        created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(  # type: ignore[attr-defined]
            handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel_time), ctypes.byref(user_time)
        ):
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)  # type: ignore[attr-defined]
