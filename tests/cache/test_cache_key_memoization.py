"""Cost of cache key computation across repeated rounds, counted in hash operations (#1022, #1126).

Wall-clock bounds flaked under xdist load (#1126), so this counts hash operations instead. The same count for
a smaller test set is ``DescribeCacheKeyComputationOverhead`` in ``test_plugin_cache_overhead.py``.
"""

from pathlib import Path

import pytest

from pytest_gremlins.cache.incremental import IncrementalCache

GREMLIN_COUNT = 100
TEST_COUNT = 100


@pytest.mark.large
class DescribeCacheKeyMemoization:
    """Tests for the work done by repeated cache key computation."""

    def it_costs_one_hash_per_key_in_every_round_for_same_test_hashes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Repeated rounds with the same test_hashes dict cost one hash per key, with no growth."""
        test_hashes = {f'test_{i}': f'hash_{i}' * 10 for i in range(TEST_COUNT)}

        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            hash_calls = 0
            real_hash_string = cache._hasher.hash_string

            def counting_hash_string(content: str) -> str:
                nonlocal hash_calls
                hash_calls += 1
                return real_hash_string(content)

            monkeypatch.setattr(cache._hasher, 'hash_string', counting_hash_string)

            first_round = _build_keys(cache, test_hashes)
            calls_after_first_round = hash_calls
            second_round = _build_keys(cache, test_hashes)
            calls_in_second_round = hash_calls - calls_after_first_round

        assert calls_after_first_round == GREMLIN_COUNT
        assert calls_in_second_round == GREMLIN_COUNT
        assert second_round == first_round


def _build_keys(cache: IncrementalCache, test_hashes: dict[str, str]) -> list[str]:
    return [cache._build_cache_key(f'gremlin_{i}', 'source_hash', test_hashes) for i in range(GREMLIN_COUNT)]
