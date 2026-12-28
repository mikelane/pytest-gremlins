"""The cache-key rules of v1.19.0 that changed since, to seed rows the way v1.19.0 keyed them (#1329)."""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from pytest_gremlins import plugin
from pytest_gremlins.cache import incremental

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from pytest_gremlins.cache.hasher import ContentHasher


def widened_reach_digest(
    hasher: ContentHasher, rootdir: Path, reached: frozenset[Path], walked: frozenset[Path], memo: plugin._KeyMemo
) -> str:
    """Digest ``reached``, or with the run's static reach only when a ``walked`` file holds a computed import."""
    if not plugin._holds_an_unresolved_import(walked, memo):
        return plugin._reach_digest(hasher, rootdir, reached, memo)
    beyond_run_reach = reached - memo.run_reach
    whole = plugin._reach_digest(hasher, rootdir, memo.run_reach, memo)
    if not beyond_run_reach:
        return whole
    return hasher.hash_string(f'{whole}|{plugin._reach_digest(hasher, rootdir, beyond_run_reach, memo)}')


def is_listed_file(candidate: str, memo: plugin._KeyMemo) -> bool:
    """Find no file in a directory that cannot be listed, so a package in one was left out of every key."""
    directory, name = os.path.split(candidate)
    return name in (plugin._files_in(directory, memo) or ())


def is_project_file(rootdir: Path, path: Path, memo: plugin._KeyMemo) -> bool:
    """Leave out every file below a directory that holds ``pyvenv.cfg``, also one an import names through a link."""
    if path in memo.recorded_files or path in memo.alternative_import_files:
        return True
    chain = plugin._directories_to_rootdir(rootdir, path.parent, memo)
    return bool(chain) and not any(
        directory.name in plugin._ENVIRONMENT_DIRECTORY_NAMES or plugin._is_virtual_environment(directory, memo)
        for directory in chain[:-1]
    )


def key_like_v1_19_0(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compute keys as v1.19.0 did for the rest of the test; run pytest in process to use it."""
    monkeypatch.setattr(plugin, '_widened_reach_digest', widened_reach_digest)
    monkeypatch.setattr(plugin, '_is_listed_file', is_listed_file)
    monkeypatch.setattr(plugin, '_is_project_file', is_project_file)
    monkeypatch.setattr(incremental, 'RUNNER_FIDELITY_VERSION', 'rf23')
