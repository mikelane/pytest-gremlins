"""The record of project modules a coverage pre-scan process loaded, for the incremental cache's keys (#1302).

Each pre-scan process writes the name and file of every project module in ``sys.modules`` when its pytest session
ends, one JSON file per process in the directory ``--gremlins-module-record-dir`` names. A static import walk cannot
see a module a test loads through a ``sys.path`` entry it adds itself, so the cache keys fold these files in. The
record also holds the directories that were on ``sys.path`` while the tests were collected or ran (#1329). The writer
runs in the pre-scan child after its session, using only modules pytest has loaded already.
"""

from __future__ import annotations

from collections.abc import (
    Iterable,
    Mapping,
    Sequence,
)
import contextlib
import hashlib
import importlib.machinery
import json
import os
from pathlib import Path
import sysconfig

RECORD_DIR_OPTION = '--gremlins-module-record-dir'
MISSING_SOURCE = 'missing'
_INSTALLED_CODE_DIRECTORY_NAMES = frozenset({'site-packages', 'dist-packages'})
_OWN_PACKAGE_DIRECTORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # noqa: PTH100, PTH120
_RECORD_ENTRY_PARTS = 3


def args_without_record_dir(args: Sequence[str]) -> tuple[list[str], str | None]:
    """Split ``--gremlins-module-record-dir=<dir>`` from pytest's arguments.

    Example:
        >>> args_without_record_dir(['-q', '--gremlins-module-record-dir=/tmp/r'])
        (['-q'], '/tmp/r')
    """
    prefix = f'{RECORD_DIR_OPTION}='
    directories = [argument.removeprefix(prefix) for argument in args if argument.startswith(prefix)]
    rest = [argument for argument in args if not argument.startswith(prefix)]
    return rest, directories[-1] if directories else None


def write_module_record(directory: str, modules: Mapping[str, object], import_path: Iterable[str] = ()) -> None:
    """Write the project modules among ``modules`` to ``<directory>/<pid>.json``, renamed into place when complete.

    Each entry is the module name, its file and a digest of the file's content taken now, because a file a test
    wrote to a temporary directory may be gone by the time the cache keys are computed. A file already gone is
    recorded with ``MISSING_SOURCE``. When no lookup can say what a module's file is (see ``project_file_of``), no
    record is written, so the run caches nothing rather than leave that module out.
    """
    try:
        files = {
            (name, file) for name, module in list(modules.items()) if (file := project_file_of(module)) is not None
        }
    except UnknownModuleFileError:
        return
    entries = sorted((name, file, _content_digest(file)) for name, file in files)
    path = os.path.join(directory, f'{os.getpid()}.json')  # noqa: PTH118
    partial = f'{path}.partial'
    with open(partial, 'w', encoding='utf-8') as record:  # noqa: PTH123
        json.dump({'modules': entries, 'import_path': sorted(import_path)}, record)
    os.replace(partial, path)  # noqa: PTH105


def _content_digest(file: str) -> str:
    try:
        with open(file, 'rb') as source:  # noqa: PTH123
            return hashlib.sha256(source.read()).hexdigest()
    except OSError:
        return MISSING_SOURCE


class UnknownModuleFileError(Exception):
    """No lookup of a module's ``__file__`` or ``__spec__`` gave an answer: each one raised."""


def project_file_of(module: object) -> str | None:
    """Return the absolute ``.py`` file of a project module, or None for the stdlib, installed code and this plugin.

    A project module may live anywhere: under the rootdir, in a ``sys.path`` entry a test or conftest added, or in a
    directory an editable install maps a name to under another name. A relative ``__file__`` naming no existing file is
    not a project file.

    Raises:
        UnknownModuleFileError: when every lookup of the module's file raises.
    """
    file = _declared_file(module)
    if not isinstance(file, str) or not file.endswith('.py') or _names_no_file(file):
        return None
    path = os.path.normpath(str(Path(file).absolute()))
    if _INSTALLED_CODE_DIRECTORY_NAMES.intersection(Path(path).parts) or _is_under(path, _OWN_PACKAGE_DIRECTORY):
        return None
    if any(_is_under(path, directory) for directory in _standard_library_directories()):
        return None
    return path


def _names_no_file(file: str) -> bool:
    """Whether ``file`` is a made-up relative name (``types.ModuleType`` with ``__file__ = "_ops.py"``).

    Such a name is relative to no directory the module was loaded from. An absolute file that is gone is still a
    project module (a test wrote it to a temporary directory), so only a relative name that exists nowhere is dropped.
    """
    path = Path(file)
    return not path.is_absolute() and not path.exists()


def _declared_file(module: object) -> object:
    """Return what ``module`` says its file is: ``__file__``, else the origin of its ``__spec__``.

    An object in ``sys.modules`` may raise on attribute lookup (a lazy-import placeholder's ``__getattr__``), so its
    namespace is read next and its ``__spec__`` last.
    """
    with contextlib.suppress(Exception):
        return getattr(module, '__file__', None)
    try:
        namespace = vars(module)
    except Exception:  # A placeholder may fail any way; its spec is the last place to look.
        namespace = None
    if namespace is not None and '__file__' in namespace:
        return namespace['__file__']
    spec = namespace.get('__spec__') if namespace is not None else _spec_attribute(module)
    return spec.origin if isinstance(spec, importlib.machinery.ModuleSpec) else None


def _spec_attribute(module: object) -> object:
    try:
        return getattr(module, '__spec__', None)
    except Exception as error:
        raise UnknownModuleFileError from error


def _standard_library_directories() -> list[str]:
    paths = sysconfig.get_paths()
    return [os.path.abspath(paths[name]) for name in ('stdlib', 'platstdlib') if name in paths]  # noqa: PTH100


def _is_under(path: str, directory: str) -> bool:
    return path.startswith(directory.rstrip(os.sep) + os.sep)


def read_module_records(directory: str, expected_processes: int) -> dict[str, frozenset[tuple[str, str]]] | None:
    """Return each recorded module name with every file any process loaded it from, and that file's digest.

    Returns:
        None, so the caller can treat the run as unable to key the cache, unless exactly ``expected_processes``
        records exist and all of them are readable and well formed.
    """
    try:
        names = sorted(entry.name for entry in Path(directory).iterdir() if entry.name.endswith('.json'))
    except OSError:
        return None
    if len(names) != expected_processes:
        return None
    files_by_name: dict[str, set[tuple[str, str]]] = {}
    for name in names:
        entries = _entries_in(os.path.join(directory, name))  # noqa: PTH118
        if entries is None:
            return None
        for module_name, file, digest in entries:
            files_by_name.setdefault(module_name, set()).add((file, digest))
    return {module_name: frozenset(files) for module_name, files in files_by_name.items()}


def read_import_path_records(directory: str) -> frozenset[str] | None:
    """Return every directory some process recorded on its import path, or None when a record does not say."""
    directories: set[str] = set()
    try:
        for path in Path(directory).glob('*.json'):
            entries = json.loads(path.read_text(encoding='utf-8'))['import_path']
            if not isinstance(entries, list) or not all(isinstance(entry, str) for entry in entries):
                return None
            directories.update(entries)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return frozenset(directories)


def _entries_in(path: str) -> list[tuple[str, str, str]] | None:
    try:
        with open(path, encoding='utf-8') as record:  # noqa: PTH123
            entries = json.load(record)['modules']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(entries, list) or not all(_is_entry(entry) for entry in entries):
        return None
    return [(entry[0], entry[1], entry[2]) for entry in entries]


def _is_entry(entry: object) -> bool:
    return (
        isinstance(entry, list) and len(entry) == _RECORD_ENTRY_PARTS and all(isinstance(part, str) for part in entry)
    )
