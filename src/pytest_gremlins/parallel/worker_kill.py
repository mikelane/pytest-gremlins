"""Kill a hung pool worker together with everything it started (#976).

A worker that hangs can still own a test command, and that command can own more processes. Ending only the
worker would leave them running, so the whole tree goes: the workers are stopped so they cannot start another
command, the descendants are listed (they are reparented the moment their parent dies), then their process groups
and every process are killed. A process that starts
its own session escapes, and so does one that left the command's group after its parent died. On Windows the listed
workers are suspended first, the listed descendants are ended, children before their parents, and then
``taskkill /T /F`` ends each worker's tree.
"""

from __future__ import annotations

from collections.abc import (
    Callable,
    Generator,
    Iterable,
    Sequence,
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
from typing import (
    TYPE_CHECKING,
    Protocol,
)

from pytest_gremlins.notices import TERMINAL_NOTICE

if TYPE_CHECKING:
    import ctypes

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
_PROCESS_SUSPEND_RESUME = 0x0800
_MAX_PATH = 260
_FILETIME_FIELDS_OF_GET_PROCESS_TIMES = 4
_TASKKILL_PROCESS_NOT_FOUND = 128
_NTSTATUS_MASK = 0xFFFFFFFF
KERNEL32_FUNCTIONS = (
    'CreateToolhelp32Snapshot',
    'Process32FirstW',
    'Process32NextW',
    'OpenProcess',
    'GetProcessTimes',
    'CloseHandle',
)


class _Kernel32(Protocol):
    """The kernel32 functions this module calls, as the loaded ``ctypes.WinDLL`` offers them."""

    def CreateToolhelp32Snapshot(self, flags: int, pid: int) -> int: ...  # noqa: N802
    def Process32FirstW(self, snapshot: int, entry: object) -> bool: ...  # noqa: N802
    def Process32NextW(self, snapshot: int, entry: object) -> bool: ...  # noqa: N802
    def OpenProcess(self, access: int, inherit: bool, pid: int) -> int: ...  # noqa: N802
    def GetProcessTimes(self, handle: int, *times: object) -> bool: ...  # noqa: N802
    def CloseHandle(self, handle: int) -> bool: ...  # noqa: N802


class _Ntdll(Protocol):
    """The one ntdll function this module calls, as the loaded ``ctypes.WinDLL`` offers it."""

    def NtSuspendProcess(self, handle: int) -> int: ...  # noqa: N802


_clock: Callable[[], float] = time.monotonic
_deadline: ContextVar[float | None] = ContextVar('worker_kill_deadline', default=None)


@contextmanager
def tree_walk_budget() -> Generator[None, None, None]:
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
    """SIGKILL each root, its descendants and their process groups (on Windows, see ``_kill_windows_trees``).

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
    """Freeze each root, list every tree, end each listed descendant, children first, then ``taskkill /T /F`` each root.

    The roots are suspended first, as ``kill_process_trees`` stops them with SIGSTOP elsewhere: a running worker
    can start its next test command after the listing, and once the executor's manager has ended it, ``taskkill /T``
    cannot reach that command (#1174).

    ``taskkill /T`` finds a tree only from a root that is still running, and killing one worker lets the
    executor's manager terminate the others first. Windows never reparents, so the listing taken before any kill
    still names the test commands of a worker that died that way.

    Nothing holds a handle to a listed pid, so once its process exits Windows may give the pid to an unrelated
    process, and ``os.kill`` (TerminateProcess) would end that one. The listed descendants are therefore ended
    before any ``taskkill`` ends a tree, and a child before its parent, whose death could make the child exit; the
    ``taskkill`` after still catches what a worker started after the listing.

    The ``taskkill`` of every root runs even when the suspend or the listing raises. A suspended root must never
    outlive this call, because it would hang the pool's ``shutdown(wait=True)``, so a root that ``taskkill`` could
    not end is terminated directly.
    """
    try:
        for root_pid in roots:
            _suspend_windows_process(root_pid)
        descendants_by_root = _descendants_by_root(roots, deadline)
        sigkill_pids(pid for descendants in descendants_by_root.values() for pid in reversed(descendants))
    finally:
        _end_roots(roots, deadline)


def _end_roots(roots: list[int], deadline: float) -> None:
    """End every root, however an earlier one fared; re-raise the first unexpected failure once all were tried."""
    first_failure: Exception | None = None
    for root_pid in roots:
        try:
            _end_root(root_pid, deadline)
        except Exception as failure:
            first_failure = first_failure or failure
    if first_failure is not None:
        raise first_failure


def _end_root(root_pid: int, deadline: float) -> None:
    if not _taskkill_tree(root_pid, deadline):
        logger.debug('Terminating worker %s directly after taskkill did not end it', root_pid)
        sigkill_pids([root_pid])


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


def _suspend_windows_process(pid: int) -> None:  # pragma: win32 cover
    """Suspend every thread of ``pid`` (the Windows SIGSTOP); one that is gone or refuses is left to the kill after."""
    import ctypes  # noqa: PLC0415

    # ctypes raises OSError when a library cannot be loaded, AttributeError when an export is missing and
    # ArgumentError for a handle it cannot pass; anything else is a bug and must surface.
    try:
        kernel32, ntdll = _load_windows_dlls()
        _suspend_with(kernel32, ntdll, pid, _windows_last_error_code)
    except (OSError, AttributeError, ctypes.ArgumentError):
        logger.debug('Cannot suspend process %s before listing its tree', pid, exc_info=True)


def _load_windows_dlls() -> tuple[_Kernel32, _Ntdll]:  # pragma: win32 cover
    import ctypes  # noqa: PLC0415

    if sys.platform != 'win32':
        raise OSError('The Windows libraries load only on Windows')
    return ctypes.WinDLL('kernel32', use_last_error=True), ctypes.WinDLL('ntdll')


def _windows_last_error_code() -> int:  # pragma: win32 cover
    import ctypes  # noqa: PLC0415

    if sys.platform != 'win32':
        raise OSError('The Windows last error exists only on Windows')
    return int(ctypes.get_last_error())


def _suspend_with(kernel32: _Kernel32, ntdll: _Ntdll, pid: int, last_error: Callable[[], int]) -> None:
    """Suspend ``pid`` through the given libraries, logging (not raising) a refusal; the handle is always closed."""
    declare_suspend_signatures(kernel32, ntdll)
    handle = kernel32.OpenProcess(_PROCESS_SUSPEND_RESUME, False, pid)
    if not handle:
        logger.debug('Cannot open process %s to suspend it before listing its tree (error %s)', pid, last_error())
        return
    try:
        status = ntdll.NtSuspendProcess(handle)
        if status != 0:
            logger.debug('NtSuspendProcess failed for process %s with status %#x', pid, status & _NTSTATUS_MASK)
    finally:
        kernel32.CloseHandle(handle)


def _kill_signal() -> int:
    """Return SIGKILL, or SIGTERM where there is none (Windows, where it ends the process outright)."""
    return int(getattr(signal, 'SIGKILL', signal.SIGTERM))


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
    """Return each descendant once, every parent before its children; a cycle in the links is walked once."""
    seen = {root_pid}
    found: list[int] = []
    frontier = [root_pid]
    while frontier:
        children = [child for child in children_by_parent.get(frontier.pop(), []) if child not in seen]
        seen.update(children)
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


def _taskkill_tree(root_pid: int, deadline: float) -> bool:
    """Run ``taskkill /T /F`` on the root; ``False`` when it did not run or failed, so the root may still be alive."""
    time_left = deadline - _clock()
    if time_left <= 0:
        logger.warning(
            'No time left to run taskkill on worker %s; its test command may outlive it.',
            root_pid,
            extra=TERMINAL_NOTICE,
        )
        return False
    try:
        result = subprocess.run(  # Intentional: ends a Windows process tree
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
        return False
    if result.returncode in (0, _TASKKILL_PROCESS_NOT_FOUND):
        return True
    logger.debug(
        'taskkill /PID %s exited %s: %s',
        root_pid,
        result.returncode,
        (result.stderr or b'').decode(errors='replace').strip(),
    )
    return False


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
    unrelated process now holds. A real child cannot be older than its parent, so such a stale link is dropped.
    Two processes that started in the same clock tick can still name each other, so the links left may hold a
    cycle; ``_descendants_in`` walks one only once.
    """
    return [
        (pid, parent)
        for pid, parent in parent_links
        if pid in created_at and parent in created_at and created_at[pid] >= created_at[parent]
    ]


def parent_links_with_start_times(
    parent_links: list[tuple[int, int]], start_time_of: Callable[[int], int | None]
) -> list[tuple[int, int]] | None:
    """Keep the links ``links_no_older_than_parent`` keeps; ``None`` when the snapshot or every start time is missing.

    A protected process always refuses to give its start time, so one unknown start time is normal. No process
    at all, or no start time at all, means the listing failed, and the caller warns that it cannot list.
    """
    created_at = {pid: started for pid, _ in parent_links if (started := start_time_of(pid)) is not None}
    if not created_at:
        return None
    return links_no_older_than_parent(parent_links, created_at)


def _process_handle_signatures() -> dict[str, tuple[Sequence[object], object]]:
    from ctypes import wintypes  # noqa: PLC0415

    return {
        'OpenProcess': ((wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE),
        'CloseHandle': ((wintypes.HANDLE,), wintypes.BOOL),
    }


def _ntdll_signatures() -> dict[str, tuple[Sequence[object], object]]:
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    return {'NtSuspendProcess': ((wintypes.HANDLE,), ctypes.c_long)}


def declare_suspend_signatures(kernel32: object, ntdll: object) -> None:
    """Declare the types of the calls that suspend a process, so no 64-bit HANDLE is cut to 32 bits."""
    for name, (argtypes, restype) in _process_handle_signatures().items():
        function = getattr(kernel32, name)
        function.argtypes, function.restype = argtypes, restype
    for name, (argtypes, restype) in _ntdll_signatures().items():
        function = getattr(ntdll, name)
        function.argtypes, function.restype = argtypes, restype


def declare_kernel32_signatures(kernel32: object, process_entry_type: type[ctypes.Structure]) -> None:
    """Declare the argument and result types of each kernel32 function used, so no 64-bit HANDLE is cut to 32 bits."""
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    entry_pointer: object = ctypes.POINTER(process_entry_type)
    filetime_pointers = (ctypes.POINTER(wintypes.FILETIME),) * _FILETIME_FIELDS_OF_GET_PROCESS_TIMES
    signatures: dict[str, tuple[Sequence[object], object]] = {
        'CreateToolhelp32Snapshot': ((wintypes.DWORD, wintypes.DWORD), wintypes.HANDLE),
        'Process32FirstW': ((wintypes.HANDLE, entry_pointer), wintypes.BOOL),
        'Process32NextW': ((wintypes.HANDLE, entry_pointer), wintypes.BOOL),
        'GetProcessTimes': ((wintypes.HANDLE, *filetime_pointers), wintypes.BOOL),
        **_process_handle_signatures(),
    }
    for name in KERNEL32_FUNCTIONS:
        function = getattr(kernel32, name)
        function.argtypes, function.restype = signatures[name]


def _last_windows_error() -> OSError:  # pragma: win32 cover
    import ctypes  # noqa: PLC0415

    return ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined,no-any-return,unused-ignore]  # ty: ignore[missing-attribute, unsound-return]  # typed only on Windows


def _read_windows_parent_links() -> list[tuple[int, int]] | None:  # pragma: win32 cover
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

    kernel32: _Kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)  # type: ignore[attr-defined,unused-ignore]  # ty: ignore[missing-attribute, unsound-assignment]  # typed only on Windows
    declare_kernel32_signatures(kernel32, ProcessEntry)
    snapshot = kernel32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if snapshot in (None, ctypes.c_void_p(-1).value):
        raise _last_windows_error()
    links: list[tuple[int, int]] = []
    try:
        entry = ProcessEntry()
        entry.dwSize = ctypes.sizeof(ProcessEntry)
        if not kernel32.Process32FirstW(snapshot, ctypes.byref(entry)):
            raise _last_windows_error()
        more = True
        while more:
            links.append((int(entry.th32ProcessID), int(entry.th32ParentProcessID)))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return parent_links_with_start_times(links, lambda pid: _windows_start_time(kernel32, pid))


def _windows_start_time(kernel32: _Kernel32, pid: int) -> int | None:  # pragma: win32 cover
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return None
    try:
        created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
        if not kernel32.GetProcessTimes(
            handle, ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel_time), ctypes.byref(user_time)
        ):
            return None
        return (created.dwHighDateTime << 32) | created.dwLowDateTime
    finally:
        kernel32.CloseHandle(handle)
