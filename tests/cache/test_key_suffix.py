"""An API selection adds a suffix to the cache key; a key without one stays byte-for-byte what the CLI wrote."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.cache.incremental import (
    RUNNER_FIDELITY_VERSION,
    IncrementalCache,
)
from pytest_gremlins.instrumentation.transformer import get_default_registry

from .cached_entries import partial_entry

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

TEST_HASHES = {'tests/test_x.py::test_a': 'hash_a'}


@pytest.fixture
def cache(tmp_path: Path) -> Iterator[IncrementalCache]:
    with IncrementalCache(tmp_path / '.gremlins_cache', iter(get_default_registry().get_all())) as open_cache:
        yield open_cache


@pytest.mark.medium
class DescribeCacheKeySuffix:
    def it_leaves_the_key_unchanged_when_no_suffix_is_given(self, cache: IncrementalCache) -> None:
        plain_key = cache._build_cache_key('g001', 'src_hash', TEST_HASHES)

        assert cache._build_cache_key('g001', 'src_hash', TEST_HASHES, key_suffix='') == plain_key

    def it_places_the_suffix_before_the_fidelity_marker(self, cache: IncrementalCache) -> None:
        plain_key = cache._build_cache_key('g001', 'src_hash', TEST_HASHES)

        suffixed_key = cache._build_cache_key('g001', 'src_hash', TEST_HASHES, key_suffix='sel=abc')

        assert (
            suffixed_key
            == plain_key.removesuffix(f':{RUNNER_FIDELITY_VERSION}') + f':sel=abc:{RUNNER_FIDELITY_VERSION}'
        )

    def it_misses_a_verdict_cached_under_a_different_suffix(self, cache: IncrementalCache) -> None:
        cache.cache_result('g001', 'src_hash', TEST_HASHES, partial_entry(status='zapped'), key_suffix='sel=abc')

        assert cache.get_cached_result('g001', 'src_hash', TEST_HASHES, key_suffix='sel=xyz') is None
        assert cache.get_cached_result('g001', 'src_hash', TEST_HASHES) is None
        # The entry was written: the suffix it was cached under still finds it.
        assert cache.get_cached_result('g001', 'src_hash', TEST_HASHES, key_suffix='sel=abc') is not None

    def it_hits_a_verdict_cached_under_the_same_suffix(self, cache: IncrementalCache) -> None:
        cache.cache_result_deferred(
            'g001', 'src_hash', TEST_HASHES, partial_entry(status='zapped'), key_suffix='sel=abc'
        )
        cache.flush()

        hit = cache.get_cached_result('g001', 'src_hash', TEST_HASHES, key_suffix='sel=abc')

        assert hit is not None
        assert hit['status'] == 'zapped'
