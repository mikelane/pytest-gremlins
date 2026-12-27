"""The widened-reach digest as v1.19.0 computed it, to seed rows the way v1.19.0 keyed them (#1329)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pytest_gremlins import plugin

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


def key_like_v1_19_0(monkeypatch: pytest.MonkeyPatch) -> None:
    """Compute widened digests as v1.19.0 did for the rest of the test; run pytest in process to use it."""
    monkeypatch.setattr(plugin, '_widened_reach_digest', widened_reach_digest)
