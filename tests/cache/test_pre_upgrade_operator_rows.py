"""Rows written before #789 for a non-default operator sequence must not reach a default run.

Before #789 the cache key had no operator component, so a run with ``--gremlin-operators=boolean`` (or a
pyproject ``operators`` list) on v1.15.1 wrote its verdicts under exactly the key the default sequence uses
now. Gremlin IDs are sequential per operator sequence, so ``g001`` of a boolean-only run is a boolean
mutation while ``g001`` of a default run is a comparison mutation. Serving that row reports a false kill.

Reproduced end to end: v1.15.1 code with ``--gremlin-operators=boolean`` caches ``g001`` (``and`` to ``or``)
as zapped; the branch's default run then reports ``g001`` (``<`` to ``<=``) as a cache-hit zap, although a
clean run shows it survives.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.cache.store import ResultStore
from pytest_gremlins.instrumentation.transformer import get_default_registry

from .cached_entries import partial_entry

if TYPE_CHECKING:
    from pathlib import Path

TEST_HASHES = {'tests/test_x.py::test_a': 'hash_a'}
# The key v1.15.1 (origin/main before #789) built for g001 of a boolean-only run: it had no operator
# component, so it is the same key for every operator sequence.
PRE_789_BOOLEAN_ONLY_KEY = (
    'g001:src_hash:'
    '0bba2ec2ece7ff84ddcaf45ee587240f8bfb569f101ff8f671884f83c10c807d'  # pragma: allowlist secret
    ':opt=0:reruns=0x0.0:rr=:v='
    '49744e9db4a64507ab454ee90720aa367c18924eb7aaef14a52bc349707d6cb5'  # pragma: allowlist secret
    ':rf21'
)


@pytest.fixture(autouse=True)
def no_operator_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin supplier metadata so installed third-party plugins cannot change the key."""
    monkeypatch.setattr('pytest_gremlins.cache.versions.entry_points', lambda **_kwargs: ())


@pytest.mark.medium
class DescribePreUpgradeNonDefaultRows:
    def it_does_not_serve_a_boolean_only_verdict_from_before_789_to_a_default_run(self, tmp_path: Path) -> None:
        cache_dir = tmp_path / '.gremlins_cache'
        with ResultStore(cache_dir / 'results.db') as store:
            store.put(PRE_789_BOOLEAN_ONLY_KEY, partial_entry(status='zapped'))

        with IncrementalCache(cache_dir, get_default_registry().get_all()) as cache:
            assert cache.get_cached_result('g001', 'src_hash', TEST_HASHES) is None
