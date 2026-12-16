"""The sharded pre-scan ends its shards' whole process trees like every other test command (#983)."""

from __future__ import annotations

from collections.abc import Callable
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time

import pytest

from pytest_gremlins import process_tree
from pytest_gremlins.coverage.sharded_prescan import run_prescan_shards

_PIDS_ENV = 'GREMLINS_TEST_PIDS_DIR'
_PAUSE_FOREVER = 'import time; time.sleep(60)'

# A shard that starts a grandchild, records both pids and then hangs. Pid files are named after the node id.
_TREE_SHARD = f"""
import json, os, pathlib, subprocess, sys, time
option = next(a for a in sys.argv[1:] if a.startswith('--gremlins-node-ids-file='))
name = json.loads(pathlib.Path(option.split('=', 1)[1]).read_text(encoding='utf-8'))[0]
grandchild = subprocess.Popen([sys.executable, '-c', {_PAUSE_FOREVER!r}])
pids = pathlib.Path(os.environ['{_PIDS_ENV}'])
(pids / (name + '.grandchild')).write_text(str(grandchild.pid))
(pids / (name + '.shard')).write_text(str(os.getpid()))
time.sleep(60)
"""

_SIGTERMED_RUN = """
import os, sys
from pathlib import Path
from pytest_gremlins import process_tree
from pytest_gremlins.coverage.sharded_prescan import run_sharded_prescan

root = Path(sys.argv[1])
with process_tree.sigterm_cleanup():
    run_sharded_prescan(
        [sys.executable, '-c', sys.argv[2]],
        ['a', 'b'],
        worker_count=2,
        cwd=root,
        timeout=60,
        env=dict(os.environ),
        combined=root / 'combined.data',
    )
"""

_POLL_SECONDS = 0.05
_WAIT_SECONDS = 20


def _is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _wait_until(condition: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + _WAIT_SECONDS
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(_POLL_SECONDS)
    return False


def _pids_written(pids_dir: Path, count: int) -> bool:
    return len(list(pids_dir.glob('*.shard'))) == count and len(list(pids_dir.glob('*.grandchild'))) == count


def _recorded_pids(pids_dir: Path) -> list[int]:
    return [int(path.read_text()) for path in sorted(pids_dir.glob('*.*'))]


@pytest.fixture
def pids_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    directory = tmp_path / 'pids'
    directory.mkdir()
    monkeypatch.setenv(_PIDS_ENV, str(directory))
    return directory


def _scan(tmp_path: Path, names: list[str], *, timeout: float) -> list[Path] | None:
    scratch = tmp_path / 'scratch'
    scratch.mkdir(exist_ok=True)
    return run_prescan_shards(
        [sys.executable, '-c', _TREE_SHARD],
        [[name] for name in names],
        cwd=tmp_path,
        timeout=timeout,
        env=dict(os.environ),
        scratch_dir=scratch,
    )


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='pid files and SIGTERM are POSIX; Windows uses taskkill')
class DescribeShardProcessTrees:
    def it_kills_a_hung_shard_together_with_its_grandchild(self, tmp_path: Path, pids_dir: Path) -> None:
        with pytest.raises(subprocess.TimeoutExpired):
            _scan(tmp_path, ['a', 'b'], timeout=3)

        pids = _recorded_pids(pids_dir)
        assert len(pids) == 4
        assert _wait_until(lambda: not any(_is_running(pid) for pid in pids))

    def it_registers_each_running_shard_with_the_live_commands(self, tmp_path: Path, pids_dir: Path) -> None:
        observed: list[int] = []

        def observe_then_end_the_shards() -> None:
            _wait_until(lambda: _pids_written(pids_dir, 2))
            observed.append(process_tree.live_command_count())
            process_tree.kill_live_commands()

        watcher = threading.Thread(target=observe_then_end_the_shards)
        watcher.start()
        outcome = _scan(tmp_path, ['a', 'b'], timeout=30)
        watcher.join()

        assert (observed, outcome) == ([2], None)

    @pytest.mark.usefixtures('pids_dir')
    def it_unregisters_the_shards_once_the_scan_returns(self, tmp_path: Path) -> None:
        with pytest.raises(subprocess.TimeoutExpired):
            _scan(tmp_path, ['a'], timeout=2)

        assert process_tree.live_command_count() == 0

    def it_kills_the_shards_and_their_grandchildren_when_main_gets_sigterm(
        self, tmp_path: Path, pids_dir: Path
    ) -> None:
        main_process = subprocess.Popen([sys.executable, '-c', _SIGTERMED_RUN, str(tmp_path), _TREE_SHARD])
        try:
            assert _wait_until(lambda: _pids_written(pids_dir, 2))
            pids = _recorded_pids(pids_dir)

            main_process.send_signal(signal.SIGTERM)
            main_process.wait(timeout=_WAIT_SECONDS)

            assert main_process.returncode == -signal.SIGTERM
            assert _wait_until(lambda: not any(_is_running(pid) for pid in pids))
        finally:
            if main_process.poll() is None:
                main_process.kill()
                main_process.wait()
            for pid in _recorded_pids(pids_dir):
                if _is_running(pid):
                    os.kill(pid, signal.SIGKILL)
