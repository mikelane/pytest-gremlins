"""Start a pooled gremlin by forking a warm template process instead of starting a fresh interpreter (#1326).

A fresh gremlin process pays for interpreter start, the ``sources.json`` decode and ``import pytest`` before pytest
does any work. Each pool worker keeps one template process instead: the gremlin bootstrap, started with the same
interpreter, script, working directory and environment as a gremlin, which runs the bootstrap's ``prepare()`` (load
the sources, install the origin finder, import pytest) and then waits. The template never imports project code: the
gremlin's own process still imports the project, its conftest files and pytest's plugins.

For each gremlin the worker sends the command line, environment and working directory, with its own stdin and two
fresh pipe write ends, over a socket. The template forks; the child leads its own session, puts the descriptors on
0, 1 and 2, closes every other one, replaces its environment and ``sys.argv`` and runs the bootstrap's ``run()``
exactly as a fresh bootstrap does after ``prepare()``. The template reports the child's pid and later its raw wait
status, which :class:`ForkedProcess` hands to :func:`process_tree._wait_for`, so registration, the watchdog, the
timeout kill of the whole process group and the pipe drain behave as for a fresh process.

The gremlin runs in a fresh process instead (:class:`ForkUnavailableError`) when ``GREMLIN_FORK_SERVER=0``, when
``os.fork`` or ``socket.send_fds`` is missing (Windows), when the command is not ``[executable,
.../gremlin_bootstrap.py, ...]``, when the environment or working directory differs from the template's in anything
but the per-gremlin variables, when the template imported an instrumented module while starting, when it has more
than one thread, or when it failed to start or to report ready within :data:`TEMPLATE_START_SECONDS`. A forked
attempt never decides a verdict when its template died while it ran (the worker then forks nothing more) or when it
was ended by a signal it was not sent by the time limit: the gremlin runs again in a fresh process, and that verdict
counts.

The template is registered with :func:`process_tree.register_helper`, so it is ended with the worker's test commands
on SIGTERM, at exit, and by the watchdog when the worker is killed.

Known differences from a fresh process: the parent process id is the template's; with ``PYTHONHASHSEED`` unset, the
gremlins forked from one template share its hash seed; and interpreter startup hooks (``.pth`` files,
``sitecustomize``) run once, in the template, without ``ACTIVE_GREMLIN``.
"""

from __future__ import annotations

import contextlib
import enum
import json
import logging
import os
from pathlib import Path
import socket
import struct
import subprocess
import threading
from typing import TYPE_CHECKING

from pytest_gremlins import process_tree
from pytest_gremlins.parallel.first_failure import FIRST_FAILURE_FILE_ENV_VAR

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Mapping,
        Sequence,
    )
    from typing import IO

logger = logging.getLogger(__name__)

FORK_SERVER_ENV_VAR = 'GREMLIN_FORK_SERVER'
"""Set to ``0`` to run every pooled gremlin in a fresh process."""

FORK_SERVER_FLAG = '--pytest-gremlins-fork-server'
"""The bootstrap argument that makes it a template; the next argument is its socket's descriptor."""

BOOTSTRAP_NAME = 'gremlin_bootstrap.py'

PER_GREMLIN_ENV_VARS = frozenset({'ACTIVE_GREMLIN', FIRST_FAILURE_FILE_ENV_VAR})
"""The only variables a gremlin's environment may differ in from its template's; nothing reads them at startup."""

TEMPLATE_START_SECONDS = 60.0
"""How long a template may take to report ready before the worker gives up on forking."""

_READY = 0
_TAINTED = 1
_REFUSED_PID = -1
_INT = struct.Struct('!q')
_SIGKILL_WAIT_STATUS = 9
"""The raw wait status of a process killed by SIGKILL (signal 9 on every POSIX system): return code -9."""

_MIN_BOOTSTRAP_COMMAND_LENGTH = 2

_TEMPLATE_SERVER_TEMPLATE = """
FORK_SERVER_FLAG = __FLAG__


def _recv_exactly(sock, size):
    data = b''
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise EOFError
        data += chunk
    return data


def _served_instrumented_modules():
    names = []
    for name, module in list(sys.modules.items()):
        spec = getattr(module, '__spec__', None)
        if type(getattr(spec, 'loader', None)).__name__ == 'GremlinLoader':
            names.append(name)
    return names


def _close_descriptors_above_stderr(keep):
    listing = '/proc/self/fd' if os.path.isdir('/proc/self/fd') else '/dev/fd'
    for name in os.listdir(listing):
        fd = int(name)
        if fd > 2 and fd != keep:
            try:
                os.close(fd)
            except OSError:
                pass


def _become_gremlin_process(sock, fds, ready_r, ready_w, request):
    import importlib
    import linecache
    import random

    os.setsid()
    os.close(ready_r)
    sock.close()
    for target, fd in enumerate(fds):
        os.dup2(fd, target)
    _close_descriptors_above_stderr(keep=ready_w)
    os.chdir(request['cwd'])
    os.environ.clear()
    os.environ.update(request['env'])
    sys.argv = request['argv']
    sys.orig_argv = request['orig_argv']
    random.seed()
    importlib.invalidate_caches()
    linecache.clearcache()


def serve_forks(control_fd):
    import socket
    import struct
    import threading

    packer = struct.Struct('!q')
    sock = socket.socket(fileno=control_fd)
    prepared = prepare()
    sys.stdout.flush()
    sys.stderr.flush()
    if _served_instrumented_modules():
        sock.sendall(packer.pack(__TAINTED__))
        sys.exit(0)
    sock.sendall(packer.pack(__READY__))
    while True:
        try:
            header, fds, _flags, _address = socket.recv_fds(sock, packer.size, 3)
            if not header:
                sys.exit(0)
            header += _recv_exactly(sock, packer.size - len(header))
            request = json.loads(_recv_exactly(sock, packer.unpack(header)[0]))
        except (EOFError, OSError, ValueError):
            sys.exit(0)
        if len(fds) != 3 or threading.active_count() != 1:
            for fd in fds:
                os.close(fd)
            sock.sendall(packer.pack(__REFUSED__))
            continue
        ready_r, ready_w = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                _become_gremlin_process(sock, fds, ready_r, ready_w, request)
            except BaseException:
                os._exit(1)  # nothing ran, and the template reports no pid for it
            os.write(ready_w, b'1')
            os.close(ready_w)
            return prepared
        os.close(ready_w)
        for fd in fds:
            os.close(fd)
        # One byte once the child leads its own session and is set up, so the worker can kill its group; end-of-file
        # alone when the setup failed, so no gremlin ran.
        set_up = os.read(ready_r, 1)
        os.close(ready_r)
        if not set_up:
            os.waitpid(pid, 0)
            sock.sendall(packer.pack(__REFUSED__))
            continue
        try:
            sock.sendall(packer.pack(pid))
            _pid, status = os.waitpid(pid, 0)
            sock.sendall(packer.pack(status))
        except OSError:
            try:
                os.killpg(pid, 9)
            except OSError:
                pass
            sys.exit(0)
"""

TEMPLATE_SERVER_SOURCE = (
    _TEMPLATE_SERVER_TEMPLATE.replace('__FLAG__', repr(FORK_SERVER_FLAG))
    .replace('__TAINTED__', str(_TAINTED))
    .replace('__READY__', str(_READY))
    .replace('__REFUSED__', str(_REFUSED_PID))
)
"""The template's server loop, embedded in the bootstrap script next to its ``prepare()`` and ``run()``."""


class ForkUnavailableError(Exception):
    """This gremlin cannot be forked from a template, or its forked attempt decides nothing: run it fresh.

    Attributes:
        attempted: Whether a forked process ran first, so the fresh run starts later than the gremlin did.
    """

    def __init__(self, *, attempted: bool = False) -> None:
        super().__init__('the gremlin runs in a fresh process' + (' after a forked attempt' if attempted else ''))
        self.attempted = attempted


class _Pending(enum.Enum):
    NOT_YET = enum.auto()


class ForkedProcess(subprocess.Popen[bytes]):  # pragma: posix cover
    """A ``Popen`` for a process the template forked: the exit status comes from the template, not ``waitpid``.

    ``Popen.__init__`` is not called (it would start a process). The attributes it sets that ``communicate``, ``wait``,
    ``poll`` and ``__del__`` read are set here, and the two methods that call ``waitpid`` are replaced.
    """

    def __init__(
        self, command: Sequence[str], pid: int, stdout: IO[bytes], stderr: IO[bytes], template: Template
    ) -> None:
        self.args = list(command)
        self.stdin = None
        self.stdout = stdout
        self.stderr = stderr
        self.pid = pid
        self.returncode = None
        self.encoding = None
        self.errors = None
        self.pipesize = -1
        self.text_mode = False
        self._sigint_wait_secs = 0.25
        self._closed_child_pipe_fds = True
        self._waitpid_lock = threading.Lock()
        self._input = None
        self._communication_started = False
        self._child_created = True
        self._template = template
        self.template_lost = False

    def _read_status(self, *, block: bool) -> int | None:
        status = self._template.read_int(block=block)
        if status is _Pending.NOT_YET:
            return None
        if status is None:
            self.template_lost = True
            with contextlib.suppress(OSError):
                os.killpg(self.pid, _SIGKILL_WAIT_STATUS)
            return _SIGKILL_WAIT_STATUS
        return status

    def _try_wait(self, wait_flags: int) -> tuple[int, int]:
        status = self._read_status(block=not wait_flags & os.WNOHANG)
        return (0, 0) if status is None else (self.pid, status)

    def _internal_poll(self, _deadstate: int | None = None, _del_safe: object = None) -> int | None:
        if self.returncode is None and self._waitpid_lock.acquire(blocking=False):
            try:
                status = self._read_status(block=False)
                if status is not None:
                    self.returncode = os.waitstatus_to_exitcode(status)
            finally:
                self._waitpid_lock.release()
        returncode = self.returncode
        return returncode if isinstance(returncode, int) else None


class Template:  # pragma: posix cover
    """One warm template process, owned by the pool worker that started it."""

    def __init__(self, key: tuple[object, ...], prefix: Sequence[str], cwd: str, env: Mapping[str, str]) -> None:
        self.key = key
        self._buffer = b''
        ours, theirs = socket.socketpair()
        self.sock = ours
        try:
            # Its output goes nowhere: an undrained pipe would block a template that writes much while it starts.
            self.process = subprocess.Popen(  # Intentional: the warm template that forks the gremlin processes
                [*prefix, FORK_SERVER_FLAG, str(theirs.fileno())],
                cwd=cwd,
                env=dict(env),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                pass_fds=(theirs.fileno(),),
                start_new_session=True,
            )
        except BaseException:
            ours.close()
            raise
        finally:
            theirs.close()
        process_tree.register_helper(self.process)
        ready = self.read_int(block=True, timeout=TEMPLATE_START_SECONDS)
        self.usable = ready == _READY
        self.refusal = {_TAINTED: 'it imported an instrumented module while starting', None: 'it did not start'}.get(
            ready, 'it sent an unexpected answer'
        )

    def read_int(self, *, block: bool, timeout: float | None = None) -> int | _Pending | None:
        """Return the next integer from the template, ``NOT_YET`` when none has arrived, ``None`` when it is gone."""
        self.sock.settimeout(timeout if block else 0.0)
        try:
            while len(self._buffer) < _INT.size:
                chunk = self.sock.recv(_INT.size - len(self._buffer))
                if not chunk:
                    return None
                self._buffer += chunk
        except (BlockingIOError, TimeoutError):
            return _Pending.NOT_YET if not block else None
        except OSError:
            return None
        value = int(_INT.unpack(self._buffer)[0])
        self._buffer = b''
        return value

    def start(self, command: Sequence[str], cwd: str, env: Mapping[str, str]) -> ForkedProcess:
        """Fork a gremlin process for ``command``; raise :class:`ForkUnavailableError` if the template cannot."""
        out_read, out_write = os.pipe()
        err_read, err_write = os.pipe()
        payload = json.dumps(
            {'argv': list(command[1:]), 'orig_argv': list(command), 'cwd': cwd, 'env': dict(env)}
        ).encode()
        try:
            try:
                socket.send_fds(self.sock, [_INT.pack(len(payload))], [0, out_write, err_write])
                self.sock.settimeout(None)
                self.sock.sendall(payload)
            finally:
                os.close(out_write)
                os.close(err_write)
            pid = self.read_int(block=True)
        except BaseException as error:
            os.close(out_read)
            os.close(err_read)
            self.discard()
            if isinstance(error, OSError):
                raise ForkUnavailableError from error
            raise
        if not isinstance(pid, int) or pid == _REFUSED_PID:
            os.close(out_read)
            os.close(err_read)
            if pid is None:
                self.discard()
            raise ForkUnavailableError
        return ForkedProcess(command, pid, os.fdopen(out_read, 'rb'), os.fdopen(err_read, 'rb'), self)

    def discard(self) -> None:
        """Stop using this template: close the socket (it exits at end-of-file), kill it and reap it."""
        self.usable = False
        with contextlib.suppress(OSError):
            self.sock.close()
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait(timeout=process_tree.PIPE_DRAIN_SECONDS)
        process_tree.unregister_helper(self.process)


_template: Template | None = None
_disabled = False


def _fork_is_possible() -> bool:
    return os.environ.get(FORK_SERVER_ENV_VAR) != '0' and hasattr(os, 'fork') and hasattr(socket, 'send_fds')


def _is_bootstrap_command(command: Sequence[str]) -> bool:  # pragma: posix cover
    return len(command) >= _MIN_BOOTSTRAP_COMMAND_LENGTH and Path(command[1]).name == BOOTSTRAP_NAME


def _template_key(
    command: Sequence[str], cwd: str, env: Mapping[str, str]
) -> tuple[object, ...]:  # pragma: posix cover
    shared_env = frozenset((name, value) for name, value in env.items() if name not in PER_GREMLIN_ENV_VARS)
    return (command[0], command[1], cwd, shared_env)


def _template_for(
    command: Sequence[str],
    cwd: str,
    env: Mapping[str, str],
    on_template_starting: Callable[[], object] | None,
    on_template_settled: Callable[[], object] | None,
) -> Template | None:
    """Return this worker's template if it can serve ``command``, starting it on first use."""
    global _template  # noqa: PLW0603 - one template per pool worker
    if _disabled or not _fork_is_possible() or not _is_bootstrap_command(command):
        return None
    key = _template_key(command, cwd, env)  # pragma: posix cover
    if _template is None:  # pragma: posix cover
        template_env = {name: value for name, value in env.items() if name not in PER_GREMLIN_ENV_VARS}
        if on_template_starting is not None:
            on_template_starting()
        try:
            template = Template(key, command[:2], cwd, template_env)
        except OSError as error:
            _stop_forking(f'it could not be started ({error})')
            return None
        finally:
            if on_template_settled is not None:
                on_template_settled()
        if not template.usable:
            template.discard()
            _stop_forking(template.refusal)
            return None
        _template = template
    if _template.key != key or not _template.usable:  # pragma: posix cover
        return None
    return _template  # pragma: posix cover


def _stop_forking(reason: str) -> None:  # pragma: posix cover
    global _disabled  # noqa: PLW0603 - one template per pool worker
    _disabled = True
    logger.debug('This pool worker runs every gremlin in a fresh process: its fork template is unusable, %s', reason)


def _forget_template_in_forked_child() -> None:  # pragma: no cover - runs in a fork of a pool worker
    global _template  # noqa: PLW0603
    _template = None


if hasattr(os, 'register_at_fork'):
    os.register_at_fork(after_in_child=_forget_template_in_forked_child)  # pragma: posix cover


def run_bounded(
    command: Sequence[str],
    *,
    cwd: str,
    env: Mapping[str, str],
    timeout: float,
    on_template_starting: Callable[[], object] | None = None,
    on_template_settled: Callable[[], object] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """Like :func:`process_tree.run_bounded`, with the process forked from this worker's template.

    When this call starts the template, ``on_template_starting`` is called just before, and ``on_template_settled``
    once it is ready or has failed, so the caller can time the start apart from the gremlin, whose time starts then.

    Raises:
        ForkUnavailableError: When the gremlin must run in a fresh process; nothing the forked attempt did counts.
        subprocess.TimeoutExpired: As :func:`process_tree.run_bounded`.
    """
    template = _template_for(command, cwd, env, on_template_starting, on_template_settled)
    if template is None:
        raise ForkUnavailableError
    with process_tree._interrupts_deferred() as deferral:  # pragma: posix cover
        process = template.start(command, cwd, env)
        try:
            completed = process_tree._wait_for(process, command, timeout, deferral)
        except subprocess.TimeoutExpired:
            if process.template_lost:
                _give_up_on(template, _TEMPLATE_DIED)
                raise ForkUnavailableError(attempted=True) from None
            if process.returncode is None:
                # The killed gremlin's exit status is still to come on the socket, where the next fork would read it
                # as its pid. The timeout stands; the template does not. Its process group was killed.
                _give_up_on(template, "a timed-out gremlin's exit status never arrived")
                process.returncode = -_SIGKILL_WAIT_STATUS
            raise
        except BaseException:
            template.discard()
            raise
    if process.template_lost:  # pragma: posix cover
        _give_up_on(template, _TEMPLATE_DIED)
        raise ForkUnavailableError(attempted=True)
    if completed.returncode < 0:  # pragma: posix cover
        # A crash the fork may have caused (macOS refuses some system frameworks after a fork): a fresh process decides.
        raise ForkUnavailableError(attempted=True)
    return completed  # pragma: posix cover


_TEMPLATE_DIED = 'it died while a gremlin ran'


def _give_up_on(template: Template, reason: str) -> None:  # pragma: posix cover
    """A template given up on is not restarted: this worker runs fresh processes from now on."""
    _stop_forking(reason)
    template.discard()
