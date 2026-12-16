"""Finding descendants of a hung worker when ``ps`` is missing (issue #976)."""

from __future__ import annotations

from collections.abc import Iterable
import ctypes
from ctypes import wintypes
import logging
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from typing import (
    Generic,
    TypeVar,
)

import pytest

from pytest_gremlins.parallel import worker_kill

_Result = TypeVar('_Result')


def _fake_proc(root: Path, processes: dict[int, tuple[str, int]]) -> None:
    for pid, (command, parent) in processes.items():
        (root / str(pid)).mkdir()
        (root / str(pid) / 'stat').write_text(f'{pid} ({command}) S {parent} {pid} {pid} 0 -1 4194560\n')
    (root / 'self').mkdir()


@pytest.fixture
def no_ps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(worker_kill, 'PS_COMMAND', '/nonexistent/ps')
    monkeypatch.setattr(worker_kill, 'FIXED_PATH_PS_COMMAND', '/nonexistent/ps')


@pytest.mark.medium
@pytest.mark.usefixtures('posix_listing')
class DescribeDescendantsFromProc:
    @pytest.mark.usefixtures('no_ps')
    def it_walks_the_parent_links_in_proc(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _fake_proc(tmp_path, {10: ('python', 1), 11: ('pytest', 10), 12: ('sleep', 11), 99: ('other', 1)})
        monkeypatch.setattr(worker_kill, 'PROC_ROOT', tmp_path)

        assert sorted(worker_kill.descendants_of(10)) == [11, 12]

    @pytest.mark.usefixtures('no_ps')
    def it_reads_a_command_name_with_spaces_and_parentheses(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_proc(tmp_path, {10: ('python', 1), 11: ('my (odd) cmd', 10)})
        monkeypatch.setattr(worker_kill, 'PROC_ROOT', tmp_path)

        assert worker_kill.descendants_of(10) == [11]

    @pytest.mark.usefixtures('no_ps')
    def it_skips_entries_whose_stat_is_missing_or_malformed(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _fake_proc(tmp_path, {10: ('python', 1), 11: ('pytest', 10)})
        (tmp_path / '12').mkdir()  # the process exited between the listing and the read
        (tmp_path / '13').mkdir()
        (tmp_path / '13' / 'stat').write_text('13 (truncated)\n')
        monkeypatch.setattr(worker_kill, 'PROC_ROOT', tmp_path)

        assert worker_kill.descendants_of(10) == [11]

    @pytest.mark.usefixtures('no_ps')
    def it_returns_nothing_and_warns_when_neither_ps_nor_proc_exists(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(worker_kill, 'PROC_ROOT', tmp_path / 'missing')

        assert worker_kill.descendants_of(10) == []
        assert 'Cannot list the descendants of worker 10' in caplog.text


@pytest.mark.medium
@pytest.mark.usefixtures('posix_listing')
class DescribeDescendantsFromPs:
    def it_uses_the_listing_when_ps_exits_nonzero_because_a_process_ended_meanwhile(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def busy_machine_ps(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(command, returncode=1, stdout='  10     1\n  11    10\n  12    11\n')

        monkeypatch.setattr(subprocess, 'run', busy_machine_ps)

        assert sorted(worker_kill.descendants_of(10)) == [11, 12]

    def it_falls_back_to_the_fixed_path_ps_when_ps_is_not_on_path(self, monkeypatch: pytest.MonkeyPatch) -> None:
        called: list[str] = []

        def ps_only_at_fixed_path(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            called.append(command[0])
            if command[0] != worker_kill.FIXED_PATH_PS_COMMAND:
                raise FileNotFoundError(command[0])
            return subprocess.CompletedProcess(command, returncode=0, stdout='  10     1\n  11    10\n')

        monkeypatch.setattr(subprocess, 'run', ps_only_at_fixed_path)

        assert worker_kill.descendants_of(10) == [11]
        assert called == [worker_kill.PS_COMMAND, worker_kill.FIXED_PATH_PS_COMMAND]

    def it_skips_lines_that_are_not_two_pids(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def ps_with_noise(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
            listing = '  PID  PPID\n  11    10\n  12\n  13 10 extra\n  x1    10\n  14    11\n'
            return subprocess.CompletedProcess(command, returncode=0, stdout=listing)

        monkeypatch.setattr(subprocess, 'run', ps_with_noise)

        assert sorted(worker_kill.descendants_of(10)) == [11, 14]


@pytest.mark.medium  # monkeypatching subprocess.run in a small test would restore the category plugin's blocker
class DescribeKillingOnWindows:
    def it_lists_every_tree_before_it_runs_taskkill_on_each_worker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Killing one worker breaks the executor, whose manager then terminates the others; taskkill /T cannot
        # find the tree of a worker that is already gone, so the listing has to come first.
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[(100, 1), (200, 1)])

        worker_kill.kill_process_trees([100, 200])

        assert events == ['list', 'taskkill 100', 'taskkill 200']

    def it_kills_every_listed_test_command_before_it_runs_taskkill_on_any_worker(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A taskkill that reaches a worker ends its tree, and nothing holds a handle to those pids, so Windows can
        # hand one to an unrelated process; the listed pids are ended while they are still known to be alive.
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[(100, 1), (101, 100), (200, 1), (201, 200), (202, 201)])

        worker_kill.kill_process_trees([100, 200])

        assert sorted(events[1:4]) == ['kill 101', 'kill 201', 'kill 202']
        assert events[4:] == ['taskkill 100', 'taskkill 200']

    def it_freezes_every_worker_before_it_lists_any_tree(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Windows has no SIGSTOP in os.kill. A worker left running can start its next test command after the
        # listing, and by then taskkill /T cannot find it: the executor's manager has already ended the worker (#1174).
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[(100, 1), (101, 100), (200, 1)])
        monkeypatch.setattr(worker_kill, '_suspend_windows_process', lambda pid: events.append(f'suspend {pid}'))

        worker_kill.kill_process_trees([100, 200])

        assert events == ['suspend 100', 'suspend 200', 'list', 'kill 101', 'taskkill 100', 'taskkill 200']

    def it_still_lists_and_runs_taskkill_on_every_worker_when_a_suspend_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events: list[str] = []
        real_suspend = worker_kill._suspend_windows_process
        _record_windows_kills(monkeypatch, events, links=[(100, 1), (200, 1)])
        monkeypatch.setattr(worker_kill, '_suspend_windows_process', real_suspend)

        def kernel32_missing() -> None:
            raise OSError('kernel32 cannot be loaded')

        monkeypatch.setattr(worker_kill, '_load_windows_dlls', kernel32_missing)

        worker_kill.kill_process_trees([100, 200])

        assert events == ['list', 'taskkill 100', 'taskkill 200']

    def it_runs_taskkill_on_every_worker_even_when_listing_the_trees_raises(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[])

        def listing_blows_up(_roots: list[int], _deadline: float) -> dict[int, list[int]]:
            raise RuntimeError('listing failed')

        monkeypatch.setattr(worker_kill, '_descendants_by_root', listing_blows_up)

        with pytest.raises(RuntimeError, match='listing failed'):
            worker_kill.kill_process_trees([100, 200])

        assert events == ['taskkill 100', 'taskkill 200']

    @pytest.mark.parametrize('failure', [FileNotFoundError('taskkill'), subprocess.TimeoutExpired('taskkill', 1)])
    def it_terminates_a_worker_directly_when_taskkill_cannot_run(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failure: Exception
    ) -> None:
        # A suspended worker that outlives the call would hang the executor's shutdown(wait=True).
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[(100, 1)])

        def taskkill_failing(_command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
            raise failure

        monkeypatch.setattr(subprocess, 'run', taskkill_failing)

        worker_kill.kill_process_trees([100])

        assert events == ['list', 'kill 100']
        assert 'Cannot run taskkill on worker 100' in caplog.text

    def it_terminates_a_worker_directly_when_taskkill_fails_to_end_it(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG, logger=worker_kill.logger.name)
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[(100, 1)])

        def taskkill_denied(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
            events.append(f'taskkill {command[2]}')
            return subprocess.CompletedProcess(command, returncode=1, stderr=b'ERROR: Access is denied.\r\n')

        monkeypatch.setattr(subprocess, 'run', taskkill_denied)

        worker_kill.kill_process_trees([100])

        assert events == ['list', 'taskkill 100', 'kill 100']
        assert 'taskkill /PID 100 exited 1: ERROR: Access is denied.' in caplog.text
        assert 'Terminating worker 100 directly' in caplog.text

    def it_terminates_a_worker_directly_when_the_tree_walk_deadline_is_spent(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[(100, 1)])
        monkeypatch.setattr(worker_kill, '_clock', lambda: 1000.0)

        worker_kill._kill_windows_trees([100], deadline=0.0)

        assert events == ['list', 'kill 100']

    def it_ends_every_worker_even_when_terminating_one_directly_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        terminated: list[int] = []

        def terminate(pids: Iterable[int]) -> None:
            for pid in pids:
                terminated.append(pid)
                if pid == 100:
                    raise RuntimeError('cannot terminate 100')

        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', True)
        monkeypatch.setattr(worker_kill, '_suspend_windows_process', lambda _pid: None)
        monkeypatch.setattr(worker_kill, '_parent_links_from_windows_snapshot', list)
        monkeypatch.setattr(worker_kill, '_taskkill_tree', lambda _pid, _deadline: False)
        monkeypatch.setattr(worker_kill, 'sigkill_pids', terminate)

        with pytest.raises(RuntimeError, match='cannot terminate 100'):
            worker_kill._kill_windows_trees([100, 200], deadline=1e12)

        assert terminated == [100, 200]

    def it_leaves_a_worker_alone_when_taskkill_reports_it_already_gone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Exit 128 is "not found"; the pid may already belong to an unrelated process, so it is not terminated.
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[(100, 1)])

        def taskkill_not_found(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
            events.append(f'taskkill {command[2]}')
            return subprocess.CompletedProcess(command, returncode=128)

        monkeypatch.setattr(subprocess, 'run', taskkill_not_found)

        worker_kill.kill_process_trees([100])

        assert events == ['list', 'taskkill 100']

    def it_kills_the_children_of_a_test_command_before_the_test_command(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Ending a test command first can make its own child exit, and that child's pid would then be ended after
        # its process may be gone.
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=[(100, 1), (101, 100), (102, 101)])

        worker_kill.kill_process_trees([100])

        assert events == ['list', 'kill 102', 'kill 101', 'taskkill 100']

    def it_signals_no_listed_descendant_after_any_taskkill(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # taskkill /T /F 100 succeeds (exit 0) and ends 101 with it; worker 200 was already gone (exit 128, "not
        # found"). os.kill on Windows is TerminateProcess, so a pid ended by taskkill must not be signalled again.
        events: list[str] = []
        exit_codes = {'100': 0, '200': 128}

        def record_taskkill(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
            events.append(f'taskkill {command[2]}')
            return subprocess.CompletedProcess(command, returncode=exit_codes[command[2]])

        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', True)
        monkeypatch.setattr(
            worker_kill, '_parent_links_from_windows_snapshot', lambda: [(100, 1), (101, 100), (200, 1), (201, 200)]
        )
        monkeypatch.setattr(subprocess, 'run', record_taskkill)
        monkeypatch.setattr(os, 'kill', lambda pid, _sent: events.append(f'kill {pid}'))

        worker_kill.kill_process_trees([100, 200])

        assert [event for event in events[events.index('taskkill 100') :] if event.startswith('kill')] == []

    def it_still_runs_taskkill_on_each_worker_and_warns_when_the_listing_fails(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        events: list[str] = []
        _record_windows_kills(monkeypatch, events, links=None)

        worker_kill.kill_process_trees([100, 200])

        assert events == ['list', 'taskkill 100', 'taskkill 200']
        assert 'Cannot list the descendants of worker 100, 200' in caplog.text

    def it_warns_instead_of_raising_when_taskkill_is_missing(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def missing_taskkill(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
            raise FileNotFoundError(command[0])

        # With taskkill missing the root is terminated directly (#1174), so os.kill is stubbed: pid 100 must never be
        # a real process on the host.
        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', True)
        monkeypatch.setattr(worker_kill, '_suspend_windows_process', lambda _pid: None)
        monkeypatch.setattr(worker_kill, '_parent_links_from_windows_snapshot', lambda: [(100, 1)])
        monkeypatch.setattr(subprocess, 'run', missing_taskkill)
        monkeypatch.setattr(os, 'kill', lambda _pid, _sent: None)

        worker_kill.kill_process_trees([100])

        assert [record.levelno for record in caplog.records] == [logging.WARNING]
        assert 'taskkill' in caplog.records[0].getMessage()
        assert '100' in caplog.records[0].getMessage()


@pytest.mark.small
class DescribeKillingAProcessThisRunMayNotSignal:
    def it_warns_and_still_kills_the_rest_of_the_tree(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        killed: list[int] = []

        def kill_refusing_101(pid: int, sent: int) -> None:
            if pid == 101:
                raise PermissionError(pid)
            if sent == worker_kill._kill_signal():
                killed.append(pid)

        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', False)
        monkeypatch.setattr(worker_kill, '_children_by_parent', lambda _deadline: {100: [101, 102]})
        monkeypatch.setattr(worker_kill, '_groups_to_signal', lambda _root, _descendants: set())
        monkeypatch.setattr(os, 'kill', kill_refusing_101)

        worker_kill.kill_process_trees([100])

        assert killed == [102, 100]
        assert [record.levelno for record in caplog.records] == [logging.WARNING]
        assert '101' in caplog.records[0].getMessage()

    def it_stays_quiet_about_a_process_that_already_exited(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        killed: list[int] = []

        def kill_with_101_gone(pid: int, sent: int) -> None:
            if pid == 101:
                raise ProcessLookupError(pid)
            if sent == worker_kill._kill_signal():
                killed.append(pid)

        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', False)
        monkeypatch.setattr(worker_kill, '_children_by_parent', lambda _deadline: {100: [101, 102]})
        monkeypatch.setattr(worker_kill, '_groups_to_signal', lambda _root, _descendants: set())
        monkeypatch.setattr(os, 'kill', kill_with_101_gone)

        worker_kill.kill_process_trees([100])

        assert killed == [102, 100]
        assert caplog.records == []


@pytest.mark.small
class DescribeKillingSeveralWorkers:
    def it_lists_every_workers_descendants_before_it_kills_anything(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # Killing one worker breaks the executor, whose manager then terminates the others; a worker that dies
        # that way can no longer be walked, and its test command would be left running.
        events: list[str] = []

        def list_process_table(_deadline: float) -> dict[int, list[int]]:
            events.append('list')
            return {100: [101], 200: [201]}

        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', False)
        monkeypatch.setattr(worker_kill, '_children_by_parent', list_process_table)
        monkeypatch.setattr(worker_kill, '_groups_to_signal', lambda _root, _descendants: set())
        monkeypatch.setattr(os, 'kill', lambda pid, sent: events.append(_describe(sent, pid)))

        worker_kill.kill_process_trees([100, 200])

        assert sorted(events[events.index('list') + 1 :]) == ['kill 100', 'kill 101', 'kill 200', 'kill 201']

    @pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no SIGSTOP')
    def it_stops_every_worker_before_it_lists_the_process_table(self, monkeypatch: pytest.MonkeyPatch) -> None:
        # A worker still running while the table is read can start a test command the listing misses; once its
        # parent is killed, that command is orphaned in the run's own process group and outlives the run.
        events: list[str] = []

        def list_process_table(_deadline: float) -> dict[int, list[int]]:
            events.append('list')
            return {100: [101], 200: [201]}

        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', False)
        monkeypatch.setattr(worker_kill, '_children_by_parent', list_process_table)
        monkeypatch.setattr(worker_kill, '_groups_to_signal', lambda _root, _descendants: set())
        monkeypatch.setattr(os, 'kill', lambda pid, sent: events.append(_describe(sent, pid)))

        worker_kill.kill_process_trees([100, 200])

        assert events[: events.index('list') + 1] == ['stop 100', 'stop 200', 'list']

    @pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no SIGSTOP')
    def it_still_lists_and_kills_when_a_worker_cannot_be_stopped(self, monkeypatch: pytest.MonkeyPatch) -> None:
        killed: list[int] = []

        def kill_with_100_gone(pid: int, sent: int) -> None:
            if pid == 100:
                raise ProcessLookupError(pid)
            if sent == worker_kill._kill_signal():
                killed.append(pid)

        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', False)
        monkeypatch.setattr(worker_kill, '_children_by_parent', lambda _deadline: {100: [101], 200: [201]})
        monkeypatch.setattr(worker_kill, '_groups_to_signal', lambda _root, _descendants: set())
        monkeypatch.setattr(os, 'kill', kill_with_100_gone)

        worker_kill.kill_process_trees([100, 200])

        assert sorted(killed) == [101, 200, 201]


@pytest.mark.small
class DescribeWindowsParentLinks:
    def it_drops_a_link_to_a_parent_that_started_after_the_child(self) -> None:
        # Windows never reparents and reuses pids: 50 names a parent that died, and 100 now holds that pid.
        links = [(101, 100), (50, 100)]

        kept = worker_kill.links_no_older_than_parent(links, {100: 20, 101: 30, 50: 10})

        assert kept == [(101, 100)]

    def it_keeps_a_child_that_started_in_the_same_tick_as_its_parent(self) -> None:
        assert worker_kill.links_no_older_than_parent([(101, 100)], {100: 20, 101: 20}) == [(101, 100)]

    def it_drops_a_link_when_either_start_time_is_unknown(self) -> None:
        links = [(101, 100), (201, 200)]

        assert worker_kill.links_no_older_than_parent(links, {100: 20, 201: 30}) == []

    def it_gives_no_links_instead_of_raising_when_the_snapshot_cannot_be_read(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def unreadable_snapshot() -> list[tuple[int, int]]:
            raise OSError(5, 'Access is denied')

        monkeypatch.setattr(worker_kill, '_read_windows_parent_links', unreadable_snapshot)

        assert worker_kill._parent_links_from_windows_snapshot() is None

    def it_passes_the_snapshot_links_through(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(worker_kill, '_read_windows_parent_links', lambda: [(101, 100)])

        assert worker_kill._parent_links_from_windows_snapshot() == [(101, 100)]

    def it_reports_no_listing_when_the_snapshot_holds_no_process(self) -> None:
        assert worker_kill.parent_links_with_start_times([], lambda _pid: 20) is None

    def it_reports_no_listing_when_no_start_time_can_be_read(self) -> None:
        assert worker_kill.parent_links_with_start_times([(101, 100)], lambda _pid: None) is None

    def it_keeps_the_links_it_can_date_when_some_start_times_cannot_be_read(self) -> None:
        # A protected process always refuses OpenProcess, so one unknown start time is normal, not a failed listing.
        start_times = {100: 20, 101: 30}

        kept = worker_kill.parent_links_with_start_times([(100, 1), (101, 100), (5, 4)], start_times.get)

        assert kept == [(101, 100)]

    def it_warns_that_it_cannot_list_descendants_when_the_snapshot_gives_no_links(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', True)
        monkeypatch.setattr(worker_kill, '_read_windows_parent_links', lambda: None)

        assert worker_kill.descendants_of(100) == []
        assert 'Cannot list the descendants of worker 100' in caplog.text


@pytest.mark.small
class DescribeWindowsParentLinkCycles:
    def it_lists_each_descendant_once_when_two_processes_started_in_the_same_tick_name_each_other(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Equal start ticks keep both links of a pid-reuse cycle; the walk must still end, inside the watchdog.
        kept = worker_kill.links_no_older_than_parent([(1, 2), (2, 1)], {1: 20, 2: 20})
        monkeypatch.setattr(worker_kill, '_IS_WINDOWS', True)
        monkeypatch.setattr(worker_kill, '_parent_links_from_windows_snapshot', lambda: kept)

        assert worker_kill.descendants_of(1) == [2]


class _ProcessEntryStandIn(ctypes.Structure):
    _fields_ = (('dwSize', wintypes.DWORD),)


@pytest.mark.small
class DescribeDeclaringKernel32Signatures:
    @pytest.mark.parametrize(
        ('function_name', 'argtypes', 'restype'),
        [
            ('CreateToolhelp32Snapshot', (wintypes.DWORD, wintypes.DWORD), wintypes.HANDLE),
            ('Process32FirstW', (wintypes.HANDLE, ctypes.POINTER(_ProcessEntryStandIn)), wintypes.BOOL),
            ('Process32NextW', (wintypes.HANDLE, ctypes.POINTER(_ProcessEntryStandIn)), wintypes.BOOL),
            ('OpenProcess', (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD), wintypes.HANDLE),
            ('GetProcessTimes', (wintypes.HANDLE, *[ctypes.POINTER(wintypes.FILETIME)] * 4), wintypes.BOOL),
            ('CloseHandle', (wintypes.HANDLE,), wintypes.BOOL),
        ],
    )
    def it_declares_the_full_width_signature_of_each_kernel32_function(
        self, function_name: str, argtypes: tuple[object, ...], restype: object
    ) -> None:
        kernel32 = SimpleNamespace(**{name: SimpleNamespace() for name in worker_kill.KERNEL32_FUNCTIONS})

        worker_kill.declare_kernel32_signatures(kernel32, _ProcessEntryStandIn)

        assert getattr(kernel32, function_name).argtypes == argtypes
        assert getattr(kernel32, function_name).restype is restype


class _FakeFunction(Generic[_Result]):
    def __init__(self, result: _Result | BaseException, events: list[str] | None = None, name: str = '') -> None:
        self._result = result
        self._events = events
        self._name = name
        self.argtypes: object = None
        self.restype: object = None

    def __call__(self, *args: object, **_keywords: object) -> _Result:
        if self._events is not None:
            self._events.append(
                ' '.join([self._name, *map(str, args[-1:])]) if self._name == 'CloseHandle' else self._name
            )
        if isinstance(self._result, BaseException):
            raise self._result
        return self._result


class _FakeKernel32:
    """The kernel32 surface ``_suspend_with`` touches; the process-listing calls it never makes just report failure."""

    OpenProcess: _FakeFunction[int]
    CloseHandle: _FakeFunction[bool]
    CreateToolhelp32Snapshot: _FakeFunction[int]
    Process32FirstW: _FakeFunction[bool]
    Process32NextW: _FakeFunction[bool]
    GetProcessTimes: _FakeFunction[bool]

    def __init__(self, events: list[str], handle: int) -> None:
        self.OpenProcess = _FakeFunction(handle, events, 'OpenProcess')
        self.CloseHandle = _FakeFunction(True, events, 'CloseHandle')
        self.CreateToolhelp32Snapshot = _FakeFunction(0)
        self.Process32FirstW = _FakeFunction(False)
        self.Process32NextW = _FakeFunction(False)
        self.GetProcessTimes = _FakeFunction(False)


class _FakeNtdll:
    NtSuspendProcess: _FakeFunction[int]

    def __init__(self, events: list[str], status: int | BaseException) -> None:
        self.NtSuspendProcess = _FakeFunction(status, events, 'NtSuspendProcess')


def _fake_dlls(events: list[str], *, handle: int, status: int | BaseException = 0) -> tuple[_FakeKernel32, _FakeNtdll]:
    return _FakeKernel32(events, handle), _FakeNtdll(events, status)


@pytest.mark.small
class DescribeSuspendingAWindowsProcess:
    def it_suspends_the_process_and_closes_its_handle(self) -> None:
        events: list[str] = []
        kernel32, ntdll = _fake_dlls(events, handle=77)

        worker_kill._suspend_with(kernel32, ntdll, 100, lambda: 0)

        assert events == ['OpenProcess', 'NtSuspendProcess', 'CloseHandle 77']

    def it_logs_the_last_error_and_returns_when_the_process_cannot_be_opened(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG, logger=worker_kill.logger.name)
        events: list[str] = []
        kernel32, ntdll = _fake_dlls(events, handle=0)

        worker_kill._suspend_with(kernel32, ntdll, 100, lambda: 5)

        assert events == ['OpenProcess']
        assert 'Cannot open process 100' in caplog.text
        assert 'error 5' in caplog.text

    def it_logs_a_nonzero_status_and_still_closes_the_handle(self, caplog: pytest.LogCaptureFixture) -> None:
        caplog.set_level(logging.DEBUG, logger=worker_kill.logger.name)
        events: list[str] = []
        kernel32, ntdll = _fake_dlls(events, handle=77, status=-1073741790)

        worker_kill._suspend_with(kernel32, ntdll, 100, lambda: 0)

        assert 'NtSuspendProcess' in caplog.text
        assert '0xc0000022' in caplog.text
        assert events[-1] == 'CloseHandle 77'

    def it_closes_the_handle_when_the_suspend_call_raises(self) -> None:
        events: list[str] = []
        kernel32, ntdll = _fake_dlls(events, handle=77, status=OSError('boom'))

        with pytest.raises(OSError, match='boom'):
            worker_kill._suspend_with(kernel32, ntdll, 100, lambda: 0)

        assert events[-1] == 'CloseHandle 77'

    def it_declares_the_handle_and_status_types_it_calls_with(self) -> None:
        kernel32, ntdll = _fake_dlls([], handle=77)

        worker_kill._suspend_with(kernel32, ntdll, 100, lambda: 0)

        assert kernel32.OpenProcess.argtypes == (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        assert kernel32.OpenProcess.restype is wintypes.HANDLE
        assert kernel32.CloseHandle.argtypes == (wintypes.HANDLE,)
        assert ntdll.NtSuspendProcess.argtypes == (wintypes.HANDLE,)
        assert ntdll.NtSuspendProcess.restype is ctypes.c_long

    @pytest.mark.parametrize('failure', [OSError('no ntdll'), AttributeError('no NtSuspendProcess')])
    def it_logs_and_returns_when_the_libraries_cannot_be_used(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, failure: Exception
    ) -> None:
        caplog.set_level(logging.DEBUG, logger=worker_kill.logger.name)

        def failing_load() -> None:
            raise failure

        monkeypatch.setattr(worker_kill, '_load_windows_dlls', failing_load)

        worker_kill._suspend_windows_process(100)

        assert 'Cannot suspend process 100' in caplog.text


def _record_windows_kills(
    monkeypatch: pytest.MonkeyPatch, events: list[str], links: list[tuple[int, int]] | None
) -> None:
    def list_snapshot() -> list[tuple[int, int]] | None:
        events.append('list')
        return links

    def record_taskkill(command: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        events.append(f'taskkill {command[2]}')
        return subprocess.CompletedProcess(command, returncode=0)

    monkeypatch.setattr(worker_kill, '_IS_WINDOWS', True)
    # The real suspend needs kernel32; tests that exercise it replace this stub.
    monkeypatch.setattr(worker_kill, '_suspend_windows_process', lambda _pid: None)
    monkeypatch.setattr(worker_kill, '_parent_links_from_windows_snapshot', list_snapshot)
    monkeypatch.setattr(subprocess, 'run', record_taskkill)
    monkeypatch.setattr(os, 'kill', lambda pid, _sent: events.append(f'kill {pid}'))


def _describe(sent: int, pid: int) -> str:
    return f'{"kill" if sent == worker_kill._kill_signal() else "stop"} {pid}'


@pytest.mark.small
class DescribeKillingPidsDirectly:
    def it_warns_about_a_pid_it_may_not_signal_and_still_kills_the_rest(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        killed: list[int] = []

        def kill_refusing_101(pid: int, _signal: int) -> None:
            if pid == 101:
                raise PermissionError(pid)
            killed.append(pid)

        monkeypatch.setattr(os, 'kill', kill_refusing_101)

        worker_kill.sigkill_pids([100, 101, 102])

        assert killed == [100, 102]
        assert [record.levelno for record in caplog.records] == [logging.WARNING]
        assert '101' in caplog.records[0].getMessage()


@pytest.mark.small
class DescribeKillingTheChildrenOfWorkers:
    def it_kills_what_it_finds_under_each_worker(self, monkeypatch: pytest.MonkeyPatch) -> None:
        killed: list[int] = []
        monkeypatch.setattr(worker_kill, 'descendants_of', lambda root: [root + 1, root + 2])
        monkeypatch.setattr(os, 'kill', lambda pid, _signal: killed.append(pid))

        worker_kill.kill_children_of([100, 200])

        assert sorted(killed) == [101, 102, 201, 202]

    def it_warns_and_goes_on_when_it_cannot_list_one_workers_descendants(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        killed: list[int] = []

        def list_failing_for_100(root: int) -> list[int]:
            if root == 100:
                raise RuntimeError('unreadable')
            return [root + 1]

        monkeypatch.setattr(worker_kill, 'descendants_of', list_failing_for_100)
        monkeypatch.setattr(os, 'kill', lambda pid, _signal: killed.append(pid))

        worker_kill.kill_children_of([100, 200])

        assert killed == [201]
        assert 'Cannot list the descendants of worker 100' in caplog.text


class _WindowsInvalidParameterError(OSError):
    """What ``os.kill`` raises on Windows for a pid that exited: a plain OSError with winerror 87."""

    winerror = 87


@pytest.mark.small
class DescribeKillingAPidThatExitedOnWindows:
    def it_treats_winerror_87_as_already_gone(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        def kill_exited(_pid: int, _signal: int) -> None:
            raise _WindowsInvalidParameterError(22, 'The parameter is incorrect')

        monkeypatch.setattr(os, 'kill', kill_exited)

        worker_kill.sigkill_pids([100])

        assert caplog.records == []

    def it_still_warns_about_any_other_os_error_and_goes_on(
        self, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        killed: list[int] = []

        def kill_failing_for_100(pid: int, _signal: int) -> None:
            if pid == 100:
                raise OSError(5, 'Access is denied')
            killed.append(pid)

        monkeypatch.setattr(os, 'kill', kill_failing_for_100)

        worker_kill.sigkill_pids([100, 101])

        assert killed == [101]
        assert [record.levelno for record in caplog.records] == [logging.WARNING]
        assert '100' in caplog.records[0].getMessage()
