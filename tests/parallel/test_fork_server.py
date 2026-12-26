"""A pooled gremlin forked from a warm template behaves as a fresh process would, or runs in a fresh process (#1326)."""

from __future__ import annotations

import ast
from concurrent.futures import (
    Future,
    wait,
)
import contextlib
import json
import logging
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
from typing import TYPE_CHECKING

import pluggy
import pytest

from pytest_gremlins import (
    plugin,
    process_tree,
)
from pytest_gremlins.instrumentation.spawn_hook import export_spawn_hook
from pytest_gremlins.parallel import fork_server
from pytest_gremlins.parallel.pool import (
    WorkerPool,
    WorkerResult,
    _run_gremlin_test,
)
from tests.process_helpers import (
    is_gone,
    wait_for_pid,
)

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
import stat
import sys


def _describe(fd):
    # The numbers a process's own descriptors get vary from run to run, fresh runs included, so each descriptor is
    # described by what it is. A descriptor the template leaked still shows as an extra entry.
    try:
        info = os.fstat(fd)
    except OSError:
        return None  # the directory listing's own descriptor, closed once the listing ends
    if stat.S_ISCHR(info.st_mode):
        return f'char device {info.st_rdev}'
    for kind, test in (('pipe', stat.S_ISFIFO), ('socket', stat.S_ISSOCK), ('directory', stat.S_ISDIR)):
        if test(info.st_mode):
            return kind
    return 'file'


def test_probe():
    fd_dir = '/dev/fd' if sys.platform == 'darwin' else '/proc/self/fd'
    umask = os.umask(0)
    os.umask(umask)
    stdin = os.fstat(0)
    with open(os.environ['PROBE_FILE'], 'w') as out:
        out.write(json.dumps({
        'cwd': os.getcwd(),
        'argv': sys.argv,
        'orig_argv': sys.orig_argv,
        'path': sys.path,
        'env': {k: v for k, v in os.environ.items() if k != 'PYTEST_CURRENT_TEST'},
        'stdin': [stdin.st_dev, stdin.st_ino],
        'fds': sorted(filter(None, (_describe(int(fd)) for fd in os.listdir(fd_dir)))),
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

_PASSING_TEST = 'def test_ok():\n    pass\n'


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
    env = {
        **{name: value for name, value in os.environ.items() if name != 'COVERAGE_PROCESS_START'},
        'PYTEST_GREMLINS_SOURCES_FILE': str(instrumented_dir / 'sources.json'),
        'ACTIVE_GREMLIN': 'g1',
    }
    export_spawn_hook(env)
    return instrumented_dir / 'gremlin_bootstrap.py', env


def _project(tmp_path: Path, test_source: str, name: str = 'project') -> Path:
    project = tmp_path / name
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


def _with_startup_module(env: dict[str, str], tmp_path: Path, sitecustomize: str) -> dict[str, str]:
    """Put a ``sitecustomize`` after the spawn hook on ``PYTHONPATH``; the hook runs it at interpreter startup."""
    startup_dir = tmp_path / 'startup'
    startup_dir.mkdir()
    (startup_dir / 'sitecustomize.py').write_text(sitecustomize)
    return {**env, 'PYTHONPATH': os.pathsep.join([env['PYTHONPATH'], str(startup_dir)])}


class DescribeAForkedGremlinProcess:
    def it_sees_the_same_process_state_as_a_fresh_one(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PROBE_TEST)
        command = _command(bootstrap, project)
        probe_file = tmp_path / 'probe.json'
        env['PROBE_FILE'] = str(probe_file)

        fresh = process_tree.run_bounded(command, cwd=str(project), env=env, timeout=60)
        fresh_state = _probe(probe_file)
        forked = fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        assert (forked.returncode, _probe(probe_file)) == (fresh.returncode, fresh_state)

    def it_runs_as_a_child_of_the_template(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PROBE_TEST)
        probe_file = tmp_path / 'probe.json'
        env['PROBE_FILE'] = str(probe_file)

        fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        assert fork_server._template is not None
        assert json.loads(probe_file.read_text())['ppid'] == fork_server._template.process.pid

    def it_forks_every_gremlin_from_one_template(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PROBE_TEST)
        command = _command(bootstrap, project)
        probe_file = tmp_path / 'probe.json'
        parents = []

        for gremlin in ('g1', 'g2', 'g3'):
            env.update(PROBE_FILE=str(probe_file), ACTIVE_GREMLIN=gremlin)
            fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)
            parents.append(json.loads(probe_file.read_text())['ppid'])

        assert fork_server._template is not None
        assert parents == [fork_server._template.process.pid] * 3

    def it_kills_the_whole_tree_on_a_timeout(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _SLEEPY_TEST)
        pid_file = tmp_path / 'sleeper.pid'
        sleep_marker = tmp_path / 'sleep'
        env.update(SLEEPER_PID_FILE=str(pid_file), SLEEP_MARKER=str(sleep_marker))
        fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)  # warm template
        os.kill(int(pid_file.read_text()), signal.SIGKILL)
        pid_file.unlink()
        sleep_marker.write_text('600')

        with pytest.raises(subprocess.TimeoutExpired):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=3)

        assert is_gone(wait_for_pid(pid_file))

    def it_hands_a_signal_death_to_a_fresh_process_and_keeps_the_template(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        crashing_test = 'import os, signal\n\ndef test_dies():\n    os.kill(os.getpid(), signal.SIGSEGV)\n'
        project = _project(tmp_path, crashing_test)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        assert (fork_server._disabled, fork_server._template is not None and fork_server._template.usable) == (
            False,
            True,
        )


class DescribeFallingBackToAFreshProcess:
    def it_gives_up_when_the_switch_is_off(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(fork_server.FORK_SERVER_ENV_VAR, '0')
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PASSING_TEST)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

    @pytest.mark.parametrize('missing', [(os, 'fork'), (fork_server.socket, 'send_fds')])
    def it_gives_up_without_fork_support(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missing: tuple[object, str]
    ) -> None:
        monkeypatch.delattr(*missing)
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PASSING_TEST)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

    def it_gives_up_when_the_environment_differs_from_the_template(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PASSING_TEST)
        command = _command(bootstrap, project)
        fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(command, cwd=str(project), env={**env, 'PYTHONHASHSEED': '7'}, timeout=60)

    def it_gives_up_when_the_working_directory_differs_from_the_template(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PASSING_TEST)
        other = _project(tmp_path, _PASSING_TEST, name='other')
        fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, other), cwd=str(other), env=env, timeout=60)

    def it_gives_up_when_the_template_imported_an_instrumented_module(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG, logger=fork_server.__name__)
        pluggy_init = Path(pluggy.__file__)
        bootstrap, env = _bootstrap(tmp_path, {str(pluggy_init): ast.parse(pluggy_init.read_text())})
        project = _project(tmp_path, _PASSING_TEST)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        assert 'imported an instrumented module' in caplog.text

    def it_gives_up_when_interpreter_startup_imported_an_instrumented_module(
        self, tmp_path: Path, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG, logger=fork_server.__name__)
        startup_target = tmp_path / 'startup_target.py'
        startup_target.write_text('VALUE = 1\n')
        bootstrap, env = _bootstrap(tmp_path, {str(startup_target): ast.parse(startup_target.read_text())})
        env = _with_startup_module(
            env, tmp_path, f'import sys\nsys.path.insert(0, {str(tmp_path)!r})\nimport startup_target\n'
        )
        project = _project(tmp_path, _PASSING_TEST)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        assert 'imported an instrumented module' in caplog.text

    def it_gives_up_when_the_template_has_another_thread(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        env = _with_startup_module(
            env,
            tmp_path,
            'import threading, time\nthreading.Thread(target=time.sleep, args=(600,), daemon=True).start()\n',
        )
        project = _project(tmp_path, _PASSING_TEST)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        assert fork_server._template is not None
        assert fork_server._template.usable

    def it_gives_up_when_the_template_fails_to_start(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PASSING_TEST)
        env['PYTEST_GREMLINS_SOURCES_FILE'] = str(tmp_path / 'missing.json')

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        assert fork_server._disabled

    def it_gives_up_when_the_template_is_not_ready_in_time(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(fork_server, 'TEMPLATE_START_SECONDS', 0.001)
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _PASSING_TEST)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(_command(bootstrap, project), cwd=str(project), env=env, timeout=60)

        assert (fork_server._disabled, fork_server._template) == (True, None)

    def it_gives_no_verdict_when_the_forked_process_fails_before_the_gremlin_runs(self, tmp_path: Path) -> None:
        # The forked child cannot enter the gremlin's working directory, so it never runs a test. An exit status from
        # that child would be scored like a test failure (a false kill).
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, 'def test_passes():\n    pass\n')
        command = _command(bootstrap, project)
        fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)
        shutil.rmtree(project)

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        assert fork_server._template is not None
        assert (fork_server._template.usable, fork_server._disabled) == (True, False)

    def it_stops_forking_when_a_timed_out_gremlins_exit_status_never_arrived(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        # The template is stopped while its gremlin times out, so the gremlin's exit status is still unread when the
        # timeout is scored. Once the template continues it sends that status, which the next fork would read as
        # its pid.
        monkeypatch.setattr(process_tree, 'PIPE_DRAIN_SECONDS', 0.5)
        caplog.set_level(logging.DEBUG, logger=fork_server.__name__)
        bootstrap, env = _bootstrap(tmp_path)
        sleep_marker = tmp_path / 'sleep'
        project = _project(
            tmp_path,
            f'import os, time\n\ndef test_passes():\n    if os.path.exists({str(sleep_marker)!r}):\n'
            '        time.sleep(30)\n',
        )
        command = _command(bootstrap, project)
        fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)
        template = fork_server._template
        assert template is not None
        sleep_marker.write_text('')
        stopper = threading.Timer(1.0, os.kill, (template.process.pid, signal.SIGSTOP))
        stopper.start()
        with pytest.raises(subprocess.TimeoutExpired):
            fork_server.run_bounded(command, cwd=str(project), env=env, timeout=2)
        stopper.join()
        with contextlib.suppress(ProcessLookupError):  # gone once the template is discarded
            os.kill(template.process.pid, signal.SIGCONT)
        sleep_marker.unlink()

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        assert (fork_server._disabled, 'exit status never arrived' in caplog.text) == (True, True)

    def it_gives_no_verdict_when_the_template_dies_mid_run(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        project = _project(tmp_path, _SLEEPY_TEST)
        pid_file = tmp_path / 'sleeper.pid'
        sleep_marker = tmp_path / 'sleep'
        env.update(SLEEPER_PID_FILE=str(pid_file), SLEEP_MARKER=str(sleep_marker))
        command = _command(bootstrap, project)
        fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)
        os.kill(int(pid_file.read_text()), signal.SIGKILL)
        pid_file.unlink()
        sleep_marker.write_text('5')
        template = fork_server._template
        assert template is not None
        killer = threading.Timer(1.5, os.kill, (template.process.pid, signal.SIGKILL))
        killer.start()

        with pytest.raises(fork_server.ForkUnavailableError):
            fork_server.run_bounded(command, cwd=str(project), env=env, timeout=60)

        killer.join()
        assert (fork_server._disabled, is_gone(wait_for_pid(pid_file))) == (True, True)


class DescribeAPooledGremlinRun:
    def it_reports_the_fresh_rerun_after_the_template_died(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        marker = tmp_path / 'slow'
        project = _project(
            tmp_path,
            f'import os, time\n\ndef test_fails():\n    if os.path.exists({str(marker)!r}):\n'
            '        time.sleep(3)\n    assert False\n',
        )
        command = _command(bootstrap, project)
        extra_env = {'PYTEST_GREMLINS_SOURCES_FILE': env['PYTEST_GREMLINS_SOURCES_FILE']}
        _run_gremlin_test('g1', command, str(project), extra_env, 60)
        template = fork_server._template
        assert template is not None
        marker.write_text('')
        killer = threading.Timer(1.0, os.kill, (template.process.pid, signal.SIGKILL))
        killer.start()

        result = _run_gremlin_test('g1', command, str(project), extra_env, 60)

        killer.join()
        assert (result.status.value, result.killing_test, fork_server._disabled) == (
            'zapped',
            'check_it.py::test_fails',
            True,
        )

    def it_reports_the_fresh_rerun_after_a_forked_gremlin_died_by_a_signal(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        crashed_once = tmp_path / 'crashed-once'
        project = _project(
            tmp_path,
            'import os, signal\n\n'
            'def test_fails():\n'
            f'    if not os.path.exists({str(crashed_once)!r}):\n'
            f'        open({str(crashed_once)!r}, "w").close()\n'
            '        os.kill(os.getpid(), signal.SIGSEGV)\n'
            '    assert False\n',
        )
        extra_env = {'PYTEST_GREMLINS_SOURCES_FILE': env['PYTEST_GREMLINS_SOURCES_FILE']}

        result = _run_gremlin_test('g1', _command(bootstrap, project), str(project), extra_env, 60)

        assert (result.status.value, result.killing_test, crashed_once.exists()) == (
            'zapped',
            'check_it.py::test_fails',
            True,
        )

    def it_runs_forked_from_the_template(self, tmp_path: Path) -> None:
        bootstrap, env = _bootstrap(tmp_path)
        probe_file = tmp_path / 'probe.json'
        project = _project(tmp_path, _PROBE_TEST)
        extra_env = {'PYTEST_GREMLINS_SOURCES_FILE': env['PYTEST_GREMLINS_SOURCES_FILE'], 'PROBE_FILE': str(probe_file)}

        _run_gremlin_test('g1', _command(bootstrap, project), str(project), extra_env, 60)

        assert fork_server._template is not None
        assert json.loads(probe_file.read_text())['ppid'] == fork_server._template.process.pid


LATE_CRASH_TIMEOUT_SECONDS = 14
LATE_CRASH_SLEEP_SECONDS = 8
"""Each attempt sleeps this long, so the two together (16 s) outlast the timeout plus the 1 s grace (15 s), while the
fresh rerun still has 6 s of its own limit to start pytest on a loaded runner."""


def _serviced_result(pool: WorkerPool, future: Future[WorkerResult]) -> WorkerResult:
    """Run the pool's watchdog, as the plugin does, until the gremlin's result arrives."""
    while not wait([future], timeout=0.1).done:
        pool.service()
    return future.result()


class DescribeAPooledGremlinThatCrashesLate:
    def it_gets_a_full_time_limit_for_its_fresh_rerun(self, tmp_path: Path) -> None:
        # The forked attempt crashes after most of its limit, and the fresh rerun needs most of its own. Timed from the
        # first start, the pair overruns timeout + grace and the pool would score a TIMEOUT.
        bootstrap, env = _bootstrap(tmp_path)
        crashed_once = tmp_path / 'crashed-once'
        project = _project(
            tmp_path,
            'import os, signal, time\n\n'
            'def test_fails():\n'
            f'    time.sleep({LATE_CRASH_SLEEP_SECONDS})\n'
            f'    if not os.path.exists({str(crashed_once)!r}):\n'
            f'        open({str(crashed_once)!r}, "w").close()\n'
            '        os.kill(os.getpid(), signal.SIGSEGV)\n'
            '    assert False\n',
        )
        pool = WorkerPool(max_workers=1, timeout=LATE_CRASH_TIMEOUT_SECONDS, grace_seconds=1)

        with pool:
            future = pool.submit(
                gremlin_id='g1',
                test_command=_command(bootstrap, project),
                rootdir=str(project),
                instrumented_dir=None,
                env_vars={'PYTEST_GREMLINS_SOURCES_FILE': env['PYTEST_GREMLINS_SOURCES_FILE']},
            )
            result = _serviced_result(pool, future)

        assert (result.status.value, result.killing_test, crashed_once.exists()) == (
            'zapped',
            'check_it.py::test_fails',
            True,
        )


SLOW_TEMPLATE_START_SECONDS = 4
SLOW_START_TIMEOUT_SECONDS = 4
SLOW_START_TEST_SECONDS = 2
START_PAST_THE_DEADLINE_SECONDS = 7
"""Longer than SLOW_START_TIMEOUT_SECONDS plus the pool's 1 s grace, so the start alone outlasts the deadline."""


def _run_with_slow_template(tmp_path: Path, template_start: str) -> WorkerResult:
    """Run one failing gremlin in a pool whose fork template runs ``template_start`` while it starts."""
    bootstrap, env = _bootstrap(tmp_path)
    startup_dir = tmp_path / 'startup'
    startup_dir.mkdir()
    (startup_dir / 'sitecustomize.py').write_text(
        f'import os, sys, time\nif {fork_server.FORK_SERVER_FLAG!r} in sys.argv:\n    {template_start}\n'
    )
    project = _project(
        tmp_path, f'import time\n\ndef test_fails():\n    time.sleep({SLOW_START_TEST_SECONDS})\n    assert False\n'
    )
    pool = WorkerPool(max_workers=1, timeout=SLOW_START_TIMEOUT_SECONDS, grace_seconds=1)
    with pool:
        future = pool.submit(
            gremlin_id='g1',
            test_command=_command(bootstrap, project),
            rootdir=str(project),
            instrumented_dir=None,
            env_vars={
                'PYTEST_GREMLINS_SOURCES_FILE': env['PYTEST_GREMLINS_SOURCES_FILE'],
                'PYTHONPATH': str(startup_dir),
            },
        )
        return _serviced_result(pool, future)


class DescribeAPooledGremlinWhoseTemplateStartsSlowly:
    def it_starts_the_fresh_runs_time_once_the_template_failed_to_start(self, tmp_path: Path) -> None:
        result = _run_with_slow_template(tmp_path, f'time.sleep({SLOW_TEMPLATE_START_SECONDS}); os._exit(1)')

        assert (result.status.value, result.killing_test) == ('zapped', 'check_it.py::test_fails')

    def it_starts_the_gremlins_time_once_the_template_is_ready(self, tmp_path: Path) -> None:
        # Only the template sleeps while it starts; the gremlin fits its own limit. Timed from before the template
        # started, the pair overruns timeout + grace and the pool would score a TIMEOUT.
        result = _run_with_slow_template(tmp_path, f'time.sleep({SLOW_TEMPLATE_START_SECONDS})')

        assert (result.status.value, result.killing_test) == ('zapped', 'check_it.py::test_fails')

    def it_lets_a_template_start_longer_than_the_deadline_finish(self, tmp_path: Path) -> None:
        result = _run_with_slow_template(tmp_path, f'time.sleep({START_PAST_THE_DEADLINE_SECONDS})')

        assert (result.status.value, result.killing_test) == ('zapped', 'check_it.py::test_fails')

    def it_runs_the_gremlin_fresh_after_a_template_start_longer_than_the_deadline_fails(self, tmp_path: Path) -> None:
        result = _run_with_slow_template(tmp_path, f'time.sleep({START_PAST_THE_DEADLINE_SECONDS}); os._exit(1)')

        assert (result.status.value, result.killing_test) == ('zapped', 'check_it.py::test_fails')
