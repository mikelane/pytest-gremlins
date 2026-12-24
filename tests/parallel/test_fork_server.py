"""The fork-server spike (#1109): a gremlin forked from a warm template behaves as a spawned one, or is spawned."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
from typing import TYPE_CHECKING

import pluggy
import pytest

from pytest_gremlins import (
    plugin,
    process_tree,
)
from pytest_gremlins.instrumentation.spawn_hook import export_spawn_hook
from pytest_gremlins.parallel import fork_server
from pytest_gremlins.parallel.pool import _run_gremlin_test

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = [
    pytest.mark.medium,
    pytest.mark.skipif(not hasattr(os, 'fork'), reason='the fork server needs os.fork'),
    pytest.mark.xdist_group(name='fork_server'),
]

_PROJECT_CONFIG = """
[tool.pytest.ini_options]
python_files = ["check_*.py"]
test_categories_enforcement = "disabled"
"""

_PROBE_TEST = """
import json
import os
import signal
import sys


def test_probe():
    fd_dir = '/dev/fd' if sys.platform == 'darwin' else '/proc/self/fd'
    umask = os.umask(0)
    os.umask(umask)
    with open(os.environ['PROBE_FILE'], 'w') as out:
        out.write(json.dumps({
        'cwd': os.getcwd(),
        'argv': sys.argv,
        'orig_argv': sys.orig_argv,
        'path0': sys.path[0],
        'env': {k: v for k, v in os.environ.items() if k != 'PYTEST_CURRENT_TEST'},
        'fds': sorted(int(fd) for fd in os.listdir(fd_dir)),
        'session_leader': os.getsid(0) == os.getpid(),
        'sigint': repr(signal.getsignal(signal.SIGINT)),
        'sigpipe': repr(signal.getsignal(signal.SIGPIPE)),
        'umask': umask,
        'main': sys.modules['__main__'].__file__,
        'ppid': os.getppid(),
    }))
"""

_SLEEPY_TEST = """
import os
import subprocess
import sys
import time


def test_sleeps_with_a_grandchild():
    sleeper = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'])
    with open(os.environ['SLEEPER_PID_FILE'], 'w') as out:
        out.write(str(sleeper.pid))
    if os.path.exists(os.environ['SLEEP_MARKER']):
        time.sleep(float(open(os.environ['SLEEP_MARKER']).read()))
"""


@pytest.fixture(autouse=True)
def fresh_template(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.delenv(fork_server.FORK_SERVER_ENV_VAR, raising=False)
    monkeypatch.setattr(fork_server, '_template', None)
    monkeypatch.setattr(fork_server, '_disabled', False)
    yield
    template = fork_server._template
    if template is not None:
        template.discard()


def _bootstrap(tmp_path: Path, instrumented: dict[str, ast.Module] | None = None) -> tuple[Path, dict[str, str]]:
    instrumented_dir = plugin._write_instrumented_sources(instrumented or {}, tmp_path)
    env = {**os.environ, 'PYTEST_GREMLINS_SOURCES_FILE': str(instrumented_dir / 'sources.json'), 'ACTIVE_GREMLIN': 'g1'}
    export_spawn_hook(env)
    return instrumented_dir / 'gremlin_bootstrap.py', env


def _project(tmp_path: Path, test_source: str) -> Path:
    project = tmp_path / 'project'
    project.mkdir()
    (project / 'pyproject.toml').write_text(_PROJECT_CONFIG)
    (project / 'check_it.py').write_text(test_source)
    return project


def _command(bootstrap: Path, project: Path) -> list[str]:
    return [
        sys.executable,
        str(bootstrap),
        '-q',
        '-p',
        'no:cacheprovider',
        '-p',
        'no:randomly',
        '-p',
        'pytest_gremlins.parallel.first_failure',
        '-c',
        str(project / 'pyproject.toml'),
        f'--rootdir={project}',
        'check_it.py',
    ]


def _probe(probe_file: Path) -> dict[str, object]:
    state: object = json.loads(probe_file.read_text())
    assert isinstance(state, dict)
    return {str(key): value for key, value in state.items() if key != 'ppid'}


def _is_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class DescribeAForkedGremlinProcess:
    def it_sees_the_same_process_state_as_a_spawned_one(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PROBE_TEST)
        command = _command(bootstrap, project)
        probe_file = tmp_path / 'probe.json'
        env['PROBE_FILE'] = str(probe_file)

        spawned = process_tree.run_bounded(command, cwd=str(project), env=env, timeout=60)
        spawned_state = _probe(probe_file)
        forked = fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        assert (forked.returncode, _probe(probe_file)) == (spawned.returncode, spawned_state)

    def it_runs_as_a_child_of_the_template(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PROBE_TEST)
        probe_file = tmp_path / 'probe.json'
        env['PROBE_FILE'] = str(probe_file)

        fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        assert fork_server._template is not None
        assert json.loads(probe_file.read_text())['ppid'] == fork_server._template.process.pid

    def it_kills_the_whole_tree_on_a_timeout(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _SLEEPY_TEST)
        pid_file = tmp_path / 'sleeper.pid'
        sleep_marker = tmp_path / 'sleep'
        env.update(SLEEPER_PID_FILE=str(pid_file), SLEEP_MARKER=str(sleep_marker))
        fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)  # warm template
        os.kill(int(pid_file.read_text()), signal.SIGKILL)
        sleep_marker.write_text('600')

        with pytest.raises(subprocess.TimeoutExpired):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=3)

        time.sleep(0.5)
        assert not _is_alive(int(pid_file.read_text()))

    def it_reports_a_signal_death_as_a_negative_returncode(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        crashing_test = 'import os, signal\n\ndef test_dies():\n    os.kill(os.getpid(), signal.SIGSEGV)\n'
        project = _project(tmp_path, crashing_test)
        command = _command(bootstrap, project)

        spawned = process_tree.run_bounded(command, cwd=str(project), env=env, timeout=60)
        forked = fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        assert forked.returncode == spawned.returncode == -signal.SIGSEGV


class DescribeFallingBackToSpawn:
    def it_gives_up_when_the_switch_is_off(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(fork_server.FORK_SERVER_ENV_VAR, '0')
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, 'def test_ok():\n    pass\n')

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

    def it_gives_up_when_the_environment_differs_from_the_template(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, 'def test_ok():\n    pass\n')
        command = _command(bootstrap, project)
        fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(command, cwd=str(project), env={**env, 'PYTHONHASHSEED': '7'}, timeout=60)

    def it_gives_up_when_the_template_imported_an_instrumented_module(self, tmp_path: Path) -> None:
        pluggy_init = Path(pluggy.__file__)
        bootstrap, env = _bootstrap(tmp_path, {str(pluggy_init): ast.parse(pluggy_init.read_text())})
        project = _project(tmp_path, 'def test_ok():\n    pass\n')

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

    def it_gives_no_verdict_when_the_template_dies_mid_run(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _SLEEPY_TEST)
        pid_file = tmp_path / 'sleeper.pid'
        sleep_marker = tmp_path / 'sleep'
        env.update(SLEEPER_PID_FILE=str(pid_file), SLEEP_MARKER=str(sleep_marker))
        command = _command(bootstrap, project)
        fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)
        os.kill(int(pid_file.read_text()), signal.SIGKILL)
        sleep_marker.write_text('3')
        template = fork_server._template
        assert template is not None
        killer = threading.Timer(1.0, os.kill, (template.process.pid, signal.SIGKILL))
        killer.start()

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        killer.join()
        time.sleep(0.5)  # a SIGKILLed orphan stays a zombie until launchd or init reaps it
        assert (fork_server._disabled, _is_alive(int(pid_file.read_text()))) == (True, False)

    def it_scores_the_spawned_rerun_after_the_template_died(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        marker = tmp_path / 'slow'
        project = _project(
            tmp_path,
            f'import os, time\n\ndef test_fails():\n    if os.path.exists({str(marker)!r}):\n'
            '        time.sleep(2)\n    assert False\n',
        )
        command = _command(bootstrap, project)
        extra_env = {'PYTEST_GREMLINS_SOURCES_FILE': env['PYTEST_GREMLINS_SOURCES_FILE']}
        _run_gremlin_test('g1', command, str(project), extra_env, 60)
        template = fork_server._template
        assert template is not None
        marker.write_text('')
        killer = threading.Timer(0.5, os.kill, (template.process.pid, signal.SIGKILL))
        killer.start()

        result = _run_gremlin_test('g1', command, str(project), extra_env, 60)

        killer.join()
        assert (result.status.value, result.killing_test, fork_server._disabled) == (
            'zapped',
            'check_it.py::test_fails',
            True,
        )


@pytest.fixture(autouse=True)
def _no_leftover_template_dirs(tmp_path: Path) -> Iterator[None]:
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)
