"""The record of project modules a coverage pre-scan process loaded, for the incremental cache's keys (#1302).

Each pre-scan process writes the name and file of every project module in ``sys.modules`` when its pytest session
ends, one JSON file per process in the directory ``--gremlins-module-record-dir`` names. A static import walk cannot
see a module a test loads through a ``sys.path`` entry it adds itself, so the cache keys fold these files in. The
writer runs in the pre-scan child after its session, using only modules pytest has loaded already.
"""

from __future__ import annotations

from collections.abc import (
    Mapping,
    Sequence,
)
import json
import os
from pathlib import Path
import sysconfig

RECORD_DIR_OPTION = '--gremlins-module-record-dir'
_INSTALLED_CODE_DIRECTORY_NAMES = frozenset({'site-packages', 'dist-packages'})
_OWN_PACKAGE_DIRECTORY = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # noqa: PTH100, PTH120
_RECORD_ENTRY_PARTS = 2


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


def write_module_record(directory: str, modules: Mapping[str, object]) -> None:
    """Write the project modules among ``modules`` to ``<directory>/<pid>.json``, renamed into place when complete."""
    entries = sorted(
        {(name, file) for name, module in list(modules.items()) if (file := project_file_of(module)) is not None}
    )
    path = os.path.join(directory, f'{os.getpid()}.json')  # noqa: PTH118
    partial = f'{path}.partial'
    with open(partial, 'w', encoding='utf-8') as record:  # noqa: PTH123
        json.dump({'modules': entries}, record)
    os.replace(partial, path)  # noqa: PTH105


def project_file_of(module: object) -> str | None:
    """Return the absolute ``.py`` file of a project module, or None for the stdlib, installed code and this plugin.

    A project module may live anywhere: under the rootdir, in a ``sys.path`` entry a test or conftest added, or in a
    directory an editable install maps a name to under another name.
    """
    file = getattr(module, '__file__', None)
    if not isinstance(file, str) or not file.endswith('.py'):
        return None
    path = os.path.normpath(str(Path(file).absolute()))
    if _INSTALLED_CODE_DIRECTORY_NAMES.intersection(Path(path).parts) or _is_under(path, _OWN_PACKAGE_DIRECTORY):
        return None
    if any(_is_under(path, directory) for directory in _standard_library_directories()):
        return None
    return path


def _standard_library_directories() -> list[str]:
    paths = sysconfig.get_paths()
    return [os.path.abspath(paths[name]) for name in ('stdlib', 'platstdlib') if name in paths]  # noqa: PTH100


def _is_under(path: str, directory: str) -> bool:
    return path.startswith(directory.rstrip(os.sep) + os.sep)


def read_module_records(directory: str, expected_processes: int) -> dict[str, frozenset[str]] | None:
    """Return each recorded module name with every file any process loaded it from.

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
    files_by_name: dict[str, set[str]] = {}
    for name in names:
        entries = _entries_in(os.path.join(directory, name))  # noqa: PTH118
        if entries is None:
            return None
        for module_name, file in entries:
            files_by_name.setdefault(module_name, set()).add(file)
    return {module_name: frozenset(files) for module_name, files in files_by_name.items()}


def _entries_in(path: str) -> list[tuple[str, str]] | None:
    try:
        with open(path, encoding='utf-8') as record:  # noqa: PTH123
            entries = json.load(record)['modules']
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(entries, list) or not all(_is_entry(entry) for entry in entries):
        return None
    return [(entry[0], entry[1]) for entry in entries]


def _is_entry(entry: object) -> bool:
    return (
        isinstance(entry, list) and len(entry) == _RECORD_ENTRY_PARTS and all(isinstance(part, str) for part in entry)
    )
