"""Give every gremlin run its own pytest temporary folder (#1317).

Gremlin runs that go in parallel must not share a ``--basetemp``: pytest empties it when a run first needs it, so
the runs delete each other's files and tests that would pass fail. Nor may they share the default
``pytest-of-<user>`` folder, where each run deletes old folders as it exits and two that do so at once crash.

So each run gets ``--basetemp=<run root>/<n>/b``, placed last so it overrides a ``--basetemp`` from addopts or
``PYTEST_ADDOPTS`` (pytest prepends both). ``<n>`` is the lowest free number, claimed with an atomic ``mkdir``, so
concurrent runs in different worker processes never take the same folder. pytest deletes and recreates ``b`` itself;
the claimed ``<n>`` around it stays put, so no other run can claim it in between. The names are short so a test that
binds an ``AF_UNIX`` socket in ``tmp_path`` stays under the 104-byte limit on macOS: ``pgXXXXXXXX/<n>/b`` is shorter
than pytest's own ``pytest-of-<user>/pytest-<N>``.

The parent makes the run root once per session and keeps it on the session. Every launcher gets it explicitly, in
the environment it builds for one run (:data:`RUN_TEMP_ROOT_ENV_VAR`), never from an inherited ``os.environ``: a
multiprocessing forkserver started before the run keeps the environment it started with, so its workers would miss a
root published there and share one folder again. A launcher in a gremlin session asks for the root with
:func:`required_run_root`, which raises when the session has none; only callers outside a session run without one.
"""

from __future__ import annotations

from contextlib import (
    contextmanager,
    suppress,
)
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import (
        Generator,
        Mapping,
        Sequence,
    )

RUN_TEMP_ROOT_ENV_VAR = 'PYTEST_GREMLINS_RUN_TEMP_ROOT'
_BASETEMP_NAME = 'b'
_RUN_ROOT_PREFIX = 'pg'
_MAX_REFUSED_NUMBER = 100


class MissingRunRootError(RuntimeError):
    """A gremlin session launched a run before it made its run root."""


class RunRootUnavailableError(OSError):
    """The session's run root cannot be made where the user's settings put it."""


def required_run_root(run_root: Path | None) -> Path:
    """Return the session's run root, refusing to launch a gremlin run without one.

    Args:
        run_root: The session's run root, ``None`` before it is made or after it is removed.

    Returns:
        ``run_root``.

    Raises:
        MissingRunRootError: When ``run_root`` is ``None``, rather than letting the runs share a folder.

    Example:
        >>> required_run_root(Path('pg1')).name
        'pg1'
    """
    if run_root is None:
        raise MissingRunRootError('pytest-gremlins launched a gremlin run before it made the session run root')
    return run_root


def run_root_env(run_root: Path | None) -> dict[str, str]:
    """The environment entry that hands ``run_root`` to one run's launcher; empty for a caller with no session.

    Example:
        >>> run_root_env(Path('pg1'))
        {'PYTEST_GREMLINS_RUN_TEMP_ROOT': 'pg1'}
        >>> run_root_env(None)
        {}
    """
    return {} if run_root is None else {RUN_TEMP_ROOT_ENV_VAR: str(run_root)}


def without_inherited_run_root(env: Mapping[str, str]) -> dict[str, str]:
    """A copy of an inherited environment without a run root, so only an explicitly passed root is used.

    Example:
        >>> without_inherited_run_root({'PYTEST_GREMLINS_RUN_TEMP_ROOT': '/old', 'HOME': '/home/a'})
        {'HOME': '/home/a'}
    """
    return {name: value for name, value in env.items() if name != RUN_TEMP_ROOT_ENV_VAR}


@contextmanager
def private_basetemp(command: Sequence[str], env: Mapping[str, str]) -> Generator[tuple[list[str], dict[str, str]]]:
    """Yield ``command`` with a private ``--basetemp`` and the environment to run it in; remove the folder after.

    Args:
        command: The test command of one run.
        env: The environment the launcher built for this run. Its :data:`RUN_TEMP_ROOT_ENV_VAR`, if any, names the
            run root (see :func:`run_root_env`); the yielded environment no longer has it, so the user's tests never
            see it.

    Yields:
        The command to run and its environment. Without a run root (a caller outside a gremlin session), both are
        unchanged copies.
    """
    child_env = dict(env)
    run_root = child_env.pop(RUN_TEMP_ROOT_ENV_VAR, None)
    if run_root is None:
        yield list(command), child_env
        return
    run_folder = _claim_numbered_folder(Path(run_root))
    try:
        yield [*command, f'--basetemp={run_folder / _BASETEMP_NAME}'], child_env
    finally:
        # Another run may claim the number the moment its folder is gone, so that folder goes last, in one attempt.
        _remove_tree(run_folder / _BASETEMP_NAME)
        shutil.rmtree(run_folder, ignore_errors=True)


@contextmanager
def session_run_root(session_basetemp: Path | None) -> Generator[Path]:
    """Make this session's run root and remove it afterwards.

    The root is not published in ``os.environ``; the session hands it to each launcher. Removing the whole root also
    removes the folders of runs whose worker was killed before it could clean up.

    Args:
        session_basetemp: The session's absolute ``--basetemp``, if it has one. The root is made inside it (and its
            missing parents are made first), so the user's folder choice is respected. Otherwise the root goes where
            pytest would put its own temp files: ``PYTEST_DEBUG_TEMPROOT`` or the system temporary directory.

    Yields:
        The run root.

    Raises:
        RunRootUnavailableError: When the root cannot be made (a read-only folder, a path that is a file), naming
            the setting that chose the folder and its path, so the run ends with a message rather than a traceback.
    """
    parent, setting = _run_root_parent(session_basetemp)
    try:
        parent.mkdir(parents=True, exist_ok=True)
        run_root = Path(tempfile.mkdtemp(prefix=_RUN_ROOT_PREFIX, dir=parent))
    except OSError as error:
        reason = error.strerror or str(error)
        message = f'pytest-gremlins cannot make its run folder in {parent} (from {setting}): {reason}'
        raise RunRootUnavailableError(message) from error
    try:
        yield run_root
    finally:
        _remove_tree(run_root)


def _run_root_parent(session_basetemp: Path | None) -> tuple[Path, str]:
    """The absolute folder the run root goes in, and the setting that chose it.

    A relative ``PYTEST_DEBUG_TEMPROOT`` is made absolute against the current folder, the one pytest was started
    from: gremlin runs start in the rootdir, where a relative path names another folder.
    """
    if session_basetemp is not None:
        return session_basetemp, '--basetemp'
    temproot = os.environ.get('PYTEST_DEBUG_TEMPROOT', '')
    if temproot != '':
        return Path(os.path.abspath(temproot)), 'PYTEST_DEBUG_TEMPROOT'  # noqa: PTH100
    return Path(tempfile.gettempdir()), 'the system temporary folder'


def _claim_numbered_folder(run_root: Path) -> Path:
    """Create and return the lowest-numbered folder in ``run_root`` that no other run holds.

    Windows refuses to remake a folder that was just deleted while another process still has it open, with a
    ``PermissionError``. The next number is free then, so the error counts only once it keeps coming back.
    """
    number = 0
    while True:
        candidate = run_root / str(number)
        try:
            candidate.mkdir(mode=0o700)
        except FileExistsError:
            pass
        except PermissionError:
            if number >= _MAX_REFUSED_NUMBER:
                raise
        else:
            return candidate
        number += 1


def _remove_tree(folder: Path) -> None:
    """Remove ``folder``, unlocking what a test left read-only; a folder that still will not go is left behind.

    It may take two attempts, so ``folder`` must be one that no other run can claim in between.
    """
    shutil.rmtree(folder, ignore_errors=True)
    if not folder.exists():
        return
    for parent, folder_names, file_names in os.walk(folder):
        # Deleting a file needs a writable folder on POSIX, and a writable file on Windows.
        for name in [*folder_names, *file_names] if sys.platform == 'win32' else folder_names:
            entry = Path(parent, name)
            if not entry.is_symlink():  # chmod would reach through it, out of the run folder
                with suppress(OSError):
                    entry.chmod(0o700)
    shutil.rmtree(folder, ignore_errors=True)
