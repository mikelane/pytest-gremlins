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

The parent makes the run root once per session and publishes it to every launcher through
:data:`RUN_TEMP_ROOT_ENV_VAR`. A launcher that finds no root leaves the command as it is.
"""

from __future__ import annotations

from contextlib import contextmanager
import itertools
import os
from pathlib import Path
import shutil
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


@contextmanager
def private_basetemp(command: Sequence[str], env: Mapping[str, str]) -> Generator[tuple[list[str], dict[str, str]]]:
    """Yield ``command`` with a private ``--basetemp`` and the environment to run it in; remove the folder after.

    Args:
        command: The test command of one run.
        env: The run's environment. Its :data:`RUN_TEMP_ROOT_ENV_VAR`, if any, names the run root; the yielded
            environment no longer has it, so the user's tests never see it.

    Yields:
        The command to run and its environment. Without a run root, both are unchanged copies.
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
        shutil.rmtree(run_folder, ignore_errors=True)


@contextmanager
def published_run_root(session_basetemp: Path | None) -> Generator[Path]:
    """Make this session's run root, publish it to launchers in ``os.environ``, and remove it afterwards.

    Gremlin runs in pool workers are separate processes that inherit ``os.environ``, so the variable reaches every
    launcher without being passed down. Removing the whole root also removes the folders of runs whose worker was
    killed before it could clean up.

    Args:
        session_basetemp: The session's absolute ``--basetemp``, if it has one. The root is made inside it (and its
            missing parents are made first), so the user's folder choice is respected. Otherwise the root goes where
            pytest would put its own temp files: ``PYTEST_DEBUG_TEMPROOT`` or the system temporary directory.

    Yields:
        The run root.
    """
    if session_basetemp is not None:
        session_basetemp.mkdir(parents=True, exist_ok=True)
    parent = session_basetemp if session_basetemp is not None else os.environ.get('PYTEST_DEBUG_TEMPROOT') or None
    run_root = Path(tempfile.mkdtemp(prefix=_RUN_ROOT_PREFIX, dir=parent))
    previous = os.environ.get(RUN_TEMP_ROOT_ENV_VAR)
    os.environ[RUN_TEMP_ROOT_ENV_VAR] = str(run_root)
    try:
        yield run_root
    finally:
        if previous is None:
            os.environ.pop(RUN_TEMP_ROOT_ENV_VAR, None)
        else:
            os.environ[RUN_TEMP_ROOT_ENV_VAR] = previous
        shutil.rmtree(run_root, ignore_errors=True)


def _claim_numbered_folder(run_root: Path) -> Path:
    """Create and return the lowest-numbered folder in ``run_root`` that no other run holds."""
    for number in itertools.count():  # pragma: no branch
        candidate = run_root / str(number)
        try:
            candidate.mkdir(mode=0o700)
        except FileExistsError:
            continue
        return candidate
    raise AssertionError('unreachable')  # pragma: no cover
