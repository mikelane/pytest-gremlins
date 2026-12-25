"""The unmutated child of a killer control (#1109 spike, experiment 7); see ``parallel.killer_first``.

Imported by the first-failure recorder only when :data:`~pytest_gremlins.parallel.killer_first.CONTROLS_ENV_VAR` is
set, so gremlin children never load it. It imports only the standard library and pytest.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import sys
import tempfile
import threading
import time
from typing import TYPE_CHECKING
import warnings

import pytest

if TYPE_CHECKING:
    from pytest_gremlins.parallel.killer_first import ControlOutcome

FORK_UNSAFE_MODULES = frozenset({'_scproxy', 'objc', 'Foundation', 'AppKit', '_tkinter'})
"""Modules whose state does not survive a fork on macOS; with any of them imported, no control forks."""

_POLL_SECONDS = 0.005
_RERUNFAILURES_MODULE = 'pytest_rerunfailures'
_PASSED_PHASES = {'setup': 'passed', 'call': 'passed', 'teardown': 'passed'}


def fork_unsafe_reason() -> str | None:
    """Return why forking this process is unsafe, or ``None`` when it is safe."""
    if not hasattr(os, 'fork'):
        return 'no os.fork'
    imported = sorted(FORK_UNSAFE_MODULES.intersection(sys.modules))
    if imported:
        return f'imported {", ".join(imported)}'
    others = [thread for thread in threading.enumerate() if thread is not threading.current_thread()]
    if any(not _is_idle_server_thread(thread) for thread in others):
        return 'another thread runs'
    return None


def _is_idle_server_thread(thread: threading.Thread) -> bool:
    """Whether ``thread`` is pytest-rerunfailures' socket server.

    Without the xdist workers it serves, it only waits in ``accept``, so a fork cannot catch it holding a lock.
    """
    target = getattr(thread, '_target', None)
    return thread.daemon and str(getattr(target, '__module__', '')) == _RERUNFAILURES_MODULE


class _PhaseRecorder:
    """In a control fork: writes the outcome of each phase of its one test as it arrives."""

    def __init__(self, report_file: Path) -> None:
        self._report_file = report_file
        self._phases: dict[str, str] = {}

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self._phases[str(report.when)] = report.outcome
        with contextlib.suppress(OSError):
            self._report_file.write_text(json.dumps(self._phases), encoding='utf-8')


class KillerControls:
    """Runs each requested killing test alone in a fork of one collected, unmutated session."""

    def __init__(self, request_file: Path) -> None:
        request = json.loads(request_file.read_text(encoding='utf-8'))
        self._killers: list[str] = [str(killer) for killer in request['killers']]
        self._results_file = Path(request['results'])
        self._timeout = float(request['timeout'])
        self._is_fork = False

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        """Fork once per killing test after collection; the forks run their test, this process runs none."""
        by_node_id = {item.nodeid: item for item in items}
        unsafe = fork_unsafe_reason()
        outcomes: dict[str, ControlOutcome] = {}
        # Not a context manager: a fork returns from this hook inside it and would delete the directory on its way out.
        report_dir = tempfile.mkdtemp(prefix='pytest_gremlins_controls_')
        try:
            for index, killer in enumerate(self._killers):
                item = by_node_id.get(killer)
                if item is None:
                    outcomes[killer] = 'missing'
                    continue
                if unsafe is not None:
                    outcomes[killer] = 'unsafe'
                    continue
                report_file = Path(report_dir) / f'{index}.json'
                with warnings.catch_warnings():
                    # Python 3.12+ warns on a fork with other threads; a project's error filter must not raise it here.
                    warnings.simplefilter('ignore', DeprecationWarning)
                    pid = os.fork()
                if pid == 0:
                    self._become_fork(config, items, item, report_file)
                    return
                outcomes[killer] = self._outcome_of(pid, report_file)
        finally:
            if not self._is_fork:
                shutil.rmtree(report_dir, ignore_errors=True)
        items[:] = []
        with contextlib.suppress(OSError):
            self._results_file.write_text(json.dumps(outcomes), encoding='utf-8')

    def _become_fork(self, config: pytest.Config, items: list[pytest.Item], item: pytest.Item, report: Path) -> None:
        self._is_fork = True
        os.setpgid(0, 0)
        items[:] = [item]
        config.pluginmanager.register(_PhaseRecorder(report), 'gremlin-killer-control-phases')

    def _outcome_of(self, pid: int, report_file: Path) -> ControlOutcome:
        deadline = time.monotonic() + self._timeout
        while True:
            waited, status = os.waitpid(pid, os.WNOHANG)
            if waited == pid:
                break
            if time.monotonic() > deadline:
                with contextlib.suppress(OSError):
                    os.killpg(pid, signal.SIGKILL)  # the fork's own group: whatever it started goes too
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL)  # in case the fork had not made its group yet
                os.waitpid(pid, 0)
                return 'timeout'
            time.sleep(_POLL_SECONDS)
        try:
            phases = json.loads(report_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return 'failed'
        return 'passed' if os.waitstatus_to_exitcode(status) == 0 and phases == _PASSED_PHASES else 'failed'
