"""Record which project functions a gremlin's run entered, so an edit elsewhere can keep its verdict.

Every gremlin command loads this module with ``-p``. In a gremlin's child pytest process, on Python 3.12 or later, it
starts recording when it is imported: when :data:`ENTRY_RECORD_DIR_ENV_VAR` names a directory and ``ACTIVE_GREMLIN``
names the gremlin. A ``sys.monitoring`` ``PY_START`` callback notes the qualified name of each code object under the
project root the first time it starts, then disables itself for that code, so a function costs one callback per run.
Monitoring is process-wide, so code a thread runs is recorded too. When another tool already holds the recorder's
monitoring id, nothing is recorded.

The recording also notes what it cannot see, so the parent falls back to the whole-file rule for that gremlin:

- a child process (``subprocess``, ``multiprocessing``, ``os.fork``, ``os.posix_spawn``, ``os.system``, ``os.spawn*``)
  or a subinterpreter, whose code runs where the recording cannot see it. A successful ``os.exec*`` never reaches the
  end of the session, so it leaves no recording;
- a read of a file it cannot name: an ``os.open`` given a ``dir_fd`` always counts, because its path is not resolved
  against cwd, and so does an opener whose path argument the wrapper cannot make sense of;
- project code already imported before recording started, whose import the recording missed.

Project or test code reading a project ``.py`` file as data does not make the run unseen: the recording names the
file, as an absolute path, and the parent checks it by its whole content. A read is an ``open``, ``io.open_code`` or
``os.open`` of the file, or a ``linecache`` lookup of it (``inspect.getsource``, ``traceback`` formatting), with a
project frame on the stack and no import between them (a loader's ``get_data`` or ``get_source`` called from project
code counts as a read). pytest formatting its own report and the import system loading modules are not counted.

It sees them without an audit hook, which Python calls for every audited event in the process. The C entry points are
replaced by thin wrappers, in their own module and in every module global that holds them (``tokenize`` keeps its own
``open``), forks are seen by an ``os.register_at_fork`` hook, and ``subprocess`` by watching
``Popen._execute_child`` start. A wrapper keeps the original's name, module, signature, exceptions and pickling, and
hides its frame from pytest's tracebacks. ``open`` warns about binary line buffering itself, so the warning still
points at the caller. When ``-X warn_default_encoding`` is on nothing is recorded, because ``open``'s
``EncodingWarning`` would point at the wrapper. Not seen: ``io.FileIO`` built directly (a class cannot be replaced
without changing ``isinstance``), and an entry point a module copied into an attribute, default or closure before
recording started.

The file is written once, at the end of the pytest session, so a killed run leaves none; no file means no recording.
Nothing here can change a verdict: every failure is swallowed and only leaves the gremlin unrecorded. The module
imports only the standard library, because it is loaded into every gremlin subprocess.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass
import functools
import importlib
import json
import linecache
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
from typing import TYPE_CHECKING
import warnings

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
"""The run opened a file the recording cannot name, so it cannot say whether that was a project source file."""

PREIMPORTED = 'preimported'
"""Project code was imported before the recording started."""

_READERS = (
    ('_io', 'open', 'file'),
    ('_io', 'open_code', 'path'),
    (os.name, 'open', 'path'),
)
"""The C functions that open a file by name: module, function and the name of the path argument."""

_LAUNCHERS = (
    ('_posixsubprocess', 'fork_exec'),
    ('_interpreters', 'create'),
    ('_xxsubinterpreters', 'create'),
    (os.name, 'system'),
    (os.name, 'posix_spawn'),
    (os.name, 'posix_spawnp'),
    (os.name, 'spawnv'),
    (os.name, 'spawnve'),
    ('_winapi', 'CreateProcess'),
)
"""The C functions that start a process or an interpreter; forks are seen by ``os.register_at_fork``."""

_IMPORT_SYSTEM_FILES = ('<frozen importlib._bootstrap>', f'importlib{os.sep}_bootstrap.py')
"""Where the import machinery runs; a source read beneath it is an import, not a read of the file as data."""

_LINE_BUFFERING_WARNING = (
    "line buffering (buffering=1) isn't supported in binary mode, the default buffer size will be used"
)
"""The ``RuntimeWarning`` ``open`` issues for ``buffering=1`` in binary mode."""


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
        read: The project ``.py`` files project or test code read as data, by absolute path.
    """

    entered: dict[str, frozenset[str]]
    unseen: frozenset[str]
    read: frozenset[str] = frozenset()


def read_entry_recording(record_file: Path) -> EntryRecording | None:
    """Return the recording a gremlin's child wrote, or ``None`` when there is none to trust.

    A recording from a version that did not name its reads has no ``read`` list and is not trusted: it would otherwise
    read as a run that read nothing.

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
    read = payload.get('read')
    if not isinstance(entered, dict) or not _is_list_of_strings(unseen) or not _is_list_of_strings(read):
        return None
    if not all(_is_list_of_strings(names) for names in entered.values()):
        return None
    return EntryRecording(
        entered={str(path): frozenset(names) for path, names in entered.items()},
        unseen=frozenset(unseen),
        read=frozenset(read),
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
        self._read: set[str] = set()
        self._watched: dict[CodeType, Callable[[], None]] = dict.fromkeys(
            (linecache.getlines.__code__, linecache.updatecache.__code__), self._note_line_lookup
        )
        self._replacements: dict[int, tuple[object, object]] = {}
        self.finished = False
        self._disable = sys.monitoring.DISABLE if sys.version_info >= (3, 12) else None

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
        try:
            watcher = self._watched.get(code)
            if watcher is not None:
                watcher()
                return None
            filename = code.co_filename
            if self.is_project_file(filename):
                self._entered.setdefault(filename, set()).add(code.co_qualname)
        except Exception:  # at interpreter exit the module's globals may be gone
            return None
        return self._disable

    def finish(self) -> None:
        """Stop recording once the session is over; the wrappers stay in place and note nothing more."""
        self.finished = True
        if sys.version_info >= (3, 12):
            sys.monitoring.set_events(TOOL_ID, 0)
            sys.monitoring.register_callback(TOOL_ID, sys.monitoring.events.PY_START, None)
            sys.monitoring.free_tool_id(TOOL_ID)

    def watch_entry_points(self) -> None:
        """Wrap the C entry points that open a file or start a child, and rebind every module global holding one."""
        for module_name, function_name, path_argument in _READERS:
            self._replace(module_name, function_name, functools.partial(self._reading, path_argument=path_argument))
        for module_name, function_name in _LAUNCHERS:
            self._replace(module_name, function_name, self._noting_a_child)
        replacements = self._replacements
        for module in list(sys.modules.values()):
            namespace = getattr(module, '__dict__', None)
            if not isinstance(namespace, dict):
                continue
            for name, value in list(namespace.items()):
                replacement = replacements.get(id(value))
                if replacement is not None and replacement[0] is value:
                    namespace[name] = replacement[1]
        os.register_at_fork(before=self._note_child)
        launch_child = getattr(subprocess.Popen, '_execute_child', None)
        if launch_child is not None:
            self._watched[launch_child.__code__] = self._note_child

    def _replace(
        self,
        module_name: str,
        function_name: str,
        wrap: Callable[[Callable[..., object]], Callable[..., object]],
    ) -> None:
        with contextlib.suppress(ImportError, AttributeError):
            original = getattr(importlib.import_module(module_name), function_name)
            wrapper = functools.wraps(original)(wrap(original))
            self._replacements[id(original)] = (original, wrapper)

    def _reading(self, opener: Callable[..., object], *, path_argument: str) -> Callable[..., object]:
        # Everything the wrapper calls is bound here: it outlives the session, when module globals may be gone.
        is_open, line_buffered, default_buffered = path_argument == 'file', _binary_line_buffered, _default_buffered
        warn, message, note_open = warnings.warn, _LINE_BUFFERING_WARNING, self._note_open
        unseen = self._unseen

        def read(*args: object, **kwargs: object) -> object:
            __tracebackhide__ = True
            try:
                if kwargs.get('dir_fd') is not None:
                    unseen.add(SOURCE_READ)
                note_open(args[0] if args else kwargs.get(path_argument))
            except Exception:
                unseen.add(SOURCE_READ)
            if is_open and line_buffered(args, kwargs):
                warn(message, RuntimeWarning, stacklevel=2)
                args, kwargs = default_buffered(args, kwargs)
            return opener(*args, **kwargs)

        return read

    def _noting_a_child(self, launcher: Callable[..., object]) -> Callable[..., object]:
        note_child = self._note_child

        def launch(*args: object, **kwargs: object) -> object:
            __tracebackhide__ = True
            note_child()
            return launcher(*args, **kwargs)

        return launch

    def _note_child(self) -> None:
        if not self.finished:
            self._unseen.add(CHILD_PROCESS)

    def _note_open(self, path: object) -> None:
        source = None if self.finished else self._project_source(path)
        if source is not None:
            self._note_read(source, sys._getframe(2))

    def _note_line_lookup(self) -> None:
        lookup = sys._getframe(2)
        source = self._project_source(lookup.f_locals.get('filename'))
        if source is not None:
            self._note_read(source, lookup.f_back)

    def _project_source(self, path: object) -> str | None:
        """Return the absolute path of the project ``.py`` file ``path`` names, or ``None`` when it names none."""
        if isinstance(path, os.PathLike):
            path = os.fspath(path)
        if isinstance(path, bytes):
            path = os.fsdecode(path)
        if isinstance(path, str) and path.endswith('.py') and self.is_project_file(path):
            return os.path.abspath(path)  # noqa: PTH100 - a string path, as the recording stores it
        return None

    def _note_read(self, source: str, frame: FrameType | None) -> None:
        """Count a read when a project frame asked for it, unless an import stands between them.

        Only ``importlib._bootstrap`` counts as an import: a loader's ``get_data`` or ``get_source`` called from
        project code (``pkgutil.get_data``) runs in ``_bootstrap_external`` alone and is a read.
        """
        while frame is not None:
            filename = frame.f_code.co_filename
            if filename.endswith(_IMPORT_SYSTEM_FILES):
                return
            if self.is_project_file(filename):
                self._read.add(source)
                return
            frame = frame.f_back

    def write(self) -> None:
        payload = {
            'complete': True,
            'entered': {path: sorted(names) for path, names in self._entered.items()},
            'unseen': sorted(self._unseen),
            'read': sorted(self._read),
        }
        partial = self._record_file.with_suffix('.partial')
        partial.write_text(json.dumps(payload), encoding='utf-8')
        partial.replace(self._record_file)


def _binary_line_buffered(args: tuple[object, ...], kwargs: dict[str, object]) -> bool:
    """Whether ``open`` would warn about line buffering: a valid binary mode with ``buffering=1``."""
    mode = args[1] if len(args) > 1 else kwargs.get('mode', 'r')
    buffering = args[2] if len(args) > 2 else kwargs.get('buffering', -1)  # noqa: PLR2004 - open's third argument
    if not isinstance(mode, str) or isinstance(buffering, bool) or buffering != 1:
        return False
    modes = set(mode)
    return len(modes) == len(mode) and modes <= set('rwxab+') and 'b' in modes and len(modes & set('rwxa')) == 1


def _default_buffered(
    args: tuple[object, ...], kwargs: dict[str, object]
) -> tuple[tuple[object, ...], dict[str, object]]:
    if len(args) > 2:  # noqa: PLR2004 - open's third argument
        return (*args[:2], -1, *args[3:]), kwargs
    return args, {**kwargs, 'buffering': -1}


_recorder: _Recorder | None = None


def _start() -> None:
    global _recorder  # noqa: PLW0603 - one recorder per gremlin process
    record_dir = os.environ.pop(ENTRY_RECORD_DIR_ENV_VAR, '')
    gremlin_id = os.environ.get('ACTIVE_GREMLIN', '')
    rootdir = os.environ.get('GREMLIN_ROOTDIR', '')
    if not (record_dir and gremlin_id and rootdir) or sys.version_info < (3, 12) or sys.flags.warn_default_encoding:
        return
    monitoring = sys.monitoring
    if monitoring.get_tool(TOOL_ID) is not None:
        return
    recorder = _Recorder(record_file_for(Path(record_dir), gremlin_id), rootdir)
    recorder.note_preimported()
    recorder.watch_entry_points()
    monitoring.use_tool_id(TOOL_ID, 'pytest-gremlins entry recording')
    monitoring.register_callback(TOOL_ID, monitoring.events.PY_START, recorder.on_start)
    monitoring.set_events(TOOL_ID, monitoring.events.PY_START)
    _recorder = recorder


def pytest_unconfigure() -> None:
    """Write the recording; one that cannot be written leaves the gremlin unrecorded."""
    if _recorder is None:
        return
    with contextlib.suppress(Exception):
        _recorder.write()
    with contextlib.suppress(Exception):
        _recorder.finish()


with contextlib.suppress(Exception):
    _start()
