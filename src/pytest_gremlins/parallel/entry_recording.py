"""Record which project functions a gremlin's run entered, so an edit elsewhere can keep its verdict.

Every gremlin command loads this module with ``-p``. In a gremlin's child pytest process, on Python 3.12 or later, it
starts recording when it is imported: when :data:`ENTRY_RECORD_DIR_ENV_VAR` names a directory and ``ACTIVE_GREMLIN``
names the gremlin. A ``sys.monitoring`` ``PY_START`` callback notes the qualified name of each code object under the
project root the first time it starts, then disables itself for that code, so a function costs one callback per run.
Monitoring is process-wide, so code a thread runs is recorded too. When another tool already holds the recorder's
monitoring id, nothing is recorded.

The recording also notes what it cannot see, so the parent falls back to the whole-file rule for that gremlin:

- a child process (``subprocess``, ``multiprocessing``, ``os.fork``, ``os.exec*``, ``os.posix_spawn``, ``os.system``,
  ``os.spawn*``) or a subinterpreter, whose code runs where the recording cannot see it;
- project or test code reading a project ``.py`` file as data: an ``open`` of one, or a ``linecache`` lookup of one
  (``inspect.getsource``, ``traceback`` formatting), with a project frame on the stack and no import machinery between
  them. pytest formatting its own report and the import system loading modules are not counted;
- project code already imported before recording started, whose import the recording missed.

The file is written once, at the end of the pytest session, so a killed run leaves none; no file means no recording.
Nothing here can change a verdict: every failure is swallowed and only leaves the gremlin unrecorded. The module
imports only the standard library, because it is loaded into every gremlin subprocess.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
import importlib
import json
import linecache
import os
from pathlib import Path
import sys
import sysconfig
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import (
        CodeType,
        FrameType,
    )

ENTRY_RECORD_DIR_ENV_VAR = 'PYTEST_GREMLINS_ENTRY_RECORD_DIR'
"""Environment variable naming the directory a gremlin's child writes ``<gremlin id>.json`` into."""

ENTRY_RECORDER_PLUGIN_MODULE = __name__
"""The module name gremlin commands pass to ``-p`` to load the recorder."""

TOOL_ID = 4
"""The ``sys.monitoring`` tool id the recorder claims; 0-2 and 5 are the debugger, coverage, profiler and optimizer."""

CHILD_PROCESS = 'child-process'
"""The run started a child process, whose code the recording cannot see."""

SOURCE_READ = 'source-read'
"""Project or test code read a project source file as data."""

PREIMPORTED = 'preimported'
"""Project code was imported before the recording started."""

_CHILD_PROCESS_EVENTS = frozenset(
    {
        'subprocess.Popen',
        'os.system',
        'os.posix_spawn',
        'os.spawn',
        'os.fork',
        'os.forkpty',
        'os.exec',
        '_posixsubprocess.fork_exec',
        '_winapi.CreateProcess',
    }
)

_UNAUDITED_LAUNCHERS = (
    ('_posixsubprocess', 'fork_exec'),
    ('_interpreters', 'create'),
    ('_xxsubinterpreters', 'create'),
)
"""C functions that start a process or interpreter without an audit event on some Python versions.

``multiprocessing`` calls ``_posixsubprocess.fork_exec`` directly for its spawn and forkserver children (an audit
event only from 3.14), and creating a subinterpreter raises no event a Python hook sees. The recorder wraps them,
so a caller that looks them up on the module at call time is seen; one that copied the function out of the module
before the recorder started is not.
"""


def record_file_for(record_dir: Path, gremlin_id: str) -> Path:
    """Return the file a gremlin's child writes its recording to.

    Examples:
        >>> record_file_for(Path('records'), 'sample_g001').name
        'sample_g001.json'
    """
    return record_dir / f'{gremlin_id}.json'


@dataclass(frozen=True)
class EntryRecording:
    """What one gremlin run entered and what it did that a recording cannot see.

    Attributes:
        entered: The qualified names of the code that started, by file path, for files under the project root.
        unseen: Why the recording cannot vouch for the run (:data:`CHILD_PROCESS`, :data:`SOURCE_READ`,
            :data:`PREIMPORTED`); empty when it can.
    """

    entered: dict[str, frozenset[str]]
    unseen: frozenset[str]


def read_entry_recording(record_file: Path) -> EntryRecording | None:
    """Return the recording a gremlin's child wrote, or ``None`` when there is none to trust.

    Examples:
        >>> read_entry_recording(Path('/nonexistent/g001.json')) is None
        True
    """
    try:
        payload = json.loads(record_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get('complete') is not True:
        return None
    entered = payload.get('entered')
    unseen = payload.get('unseen')
    if not isinstance(entered, dict) or not isinstance(unseen, list):
        return None
    if not all(_is_list_of_strings(names) for names in entered.values()) or not _is_list_of_strings(unseen):
        return None
    return EntryRecording(
        entered={str(path): frozenset(names) for path, names in entered.items()},
        unseen=frozenset(unseen),
    )


def _is_list_of_strings(value: object) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _directory_prefix(path: str) -> str:
    return os.path.join(os.path.normcase(os.path.abspath(path)), '')  # noqa: PTH100, PTH118 - a string prefix


def _spellings(path: str) -> set[str]:
    """Return ``path`` as a directory prefix both as spelled and with symlinks resolved."""
    return {_directory_prefix(path), _directory_prefix(os.path.realpath(path))}


class Recordable:
    """Which files a recorder attributes entered code to: under rootdir and outside every installed directory.

    A path counts when it, or its symlink-resolved form, lies under rootdir, and neither form lies under an
    installation prefix or a ``site-packages`` directory. The parent asks the same question of a file it will check
    by its entered functions, so a file the recorder could not see is checked by its whole content instead.
    """

    def __init__(self, rootdir: str) -> None:
        """Take rootdir and this interpreter's installation directories, each also with symlinks resolved."""
        self._roots = tuple(_spellings(rootdir))
        installed = {sys.prefix, sys.base_prefix, sys.exec_prefix, *sysconfig.get_paths().values()}
        self._installed = tuple(prefix for path in installed for prefix in _spellings(path))

    def __call__(self, filename: str) -> bool:
        """Whether code from ``filename`` is attributed; a name like ``<string>`` names no file and is not."""
        if filename.startswith('<'):
            return False
        spelled = os.path.join(os.path.normcase(os.path.abspath(filename)), '')  # noqa: PTH100, PTH118
        if spelled.startswith(self._installed) or 'site-packages' in spelled:
            return False
        if spelled.startswith(self._roots):
            return True
        real = _directory_prefix(os.path.realpath(filename))
        return real.startswith(self._roots) and not real.startswith(self._installed) and 'site-packages' not in real


class _Recorder:
    def __init__(self, record_file: Path, rootdir: str) -> None:
        self._record_file = record_file
        self._recordable = Recordable(rootdir)
        self._project_files: dict[str, bool] = {}
        self._entered: dict[str, set[str]] = {}
        self._unseen: set[str] = set()
        self._line_lookups = frozenset({linecache.getlines.__code__, linecache.updatecache.__code__})

    def is_project_file(self, filename: str) -> bool:
        known = self._project_files.get(filename)
        if known is None:
            known = self._project_files[filename] = self._recordable(filename)
        return known

    def note_preimported(self) -> None:
        for module in list(sys.modules.values()):
            filename = getattr(module, '__file__', None)
            if isinstance(filename, str) and self.is_project_file(filename):
                self._unseen.add(PREIMPORTED)
                return

    def on_start(self, code: CodeType, _offset: int) -> object:
        if code in self._line_lookups:
            self._note_line_lookup()
            return None
        filename = code.co_filename
        if self.is_project_file(filename):
            self._entered.setdefault(filename, set()).add(code.co_qualname)
        return sys.monitoring.DISABLE if sys.version_info >= (3, 12) else None

    def watch_unaudited_launchers(self) -> None:
        for module_name, function_name in _UNAUDITED_LAUNCHERS:
            with contextlib.suppress(ImportError, AttributeError):
                module = importlib.import_module(module_name)
                setattr(module, function_name, self._noting_a_child(getattr(module, function_name)))

    def _noting_a_child(self, launcher: Callable[..., object]) -> Callable[..., object]:
        def launch(*args: object, **kwargs: object) -> object:
            self._unseen.add(CHILD_PROCESS)
            return launcher(*args, **kwargs)

        return launch

    def on_audit(self, event: str, args: tuple[object, ...]) -> None:
        if event in _CHILD_PROCESS_EVENTS:
            self._unseen.add(CHILD_PROCESS)
        elif event == 'open' and args and self._is_project_source(args[0]):
            self._note_read(sys._getframe(1))

    def _note_line_lookup(self) -> None:
        lookup = sys._getframe(2)
        if self._is_project_source(lookup.f_locals.get('filename')):
            self._note_read(lookup.f_back)

    def _is_project_source(self, path: object) -> bool:
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        return isinstance(path, str) and path.endswith('.py') and self.is_project_file(path)

    def _note_read(self, frame: FrameType | None) -> None:
        """Count a read when a project frame asked for it, unless the import system stands between them."""
        while frame is not None:
            filename = frame.f_code.co_filename
            if 'importlib' in filename and '_bootstrap' in filename:
                return
            if self.is_project_file(filename):
                self._unseen.add(SOURCE_READ)
                return
            frame = frame.f_back

    def write(self) -> None:
        payload = {
            'complete': True,
            'entered': {path: sorted(names) for path, names in self._entered.items()},
            'unseen': sorted(self._unseen),
        }
        partial = self._record_file.with_suffix('.partial')
        partial.write_text(json.dumps(payload), encoding='utf-8')
        partial.replace(self._record_file)


_recorder: _Recorder | None = None


def _start() -> None:
    global _recorder  # noqa: PLW0603 - one recorder per gremlin process
    record_dir = os.environ.pop(ENTRY_RECORD_DIR_ENV_VAR, '')
    gremlin_id = os.environ.get('ACTIVE_GREMLIN', '')
    rootdir = os.environ.get('GREMLIN_ROOTDIR', '')
    if not (record_dir and gremlin_id and rootdir) or sys.version_info < (3, 12):
        return
    monitoring = sys.monitoring
    if monitoring.get_tool(TOOL_ID) is not None:
        return
    recorder = _Recorder(record_file_for(Path(record_dir), gremlin_id), rootdir)
    recorder.note_preimported()
    recorder.watch_unaudited_launchers()
    monitoring.use_tool_id(TOOL_ID, 'pytest-gremlins entry recording')
    monitoring.register_callback(TOOL_ID, monitoring.events.PY_START, recorder.on_start)
    monitoring.set_events(TOOL_ID, monitoring.events.PY_START)
    sys.addaudithook(recorder.on_audit)
    _recorder = recorder


def pytest_unconfigure() -> None:
    """Write the recording; one that cannot be written leaves the gremlin unrecorded."""
    if _recorder is None:
        return
    with contextlib.suppress(Exception):
        _recorder.write()


with contextlib.suppress(Exception):
    _start()
