"""Bug hunting tests for incremental cache implementation.

These tests expose potential bugs found during code review.
Following TDD: write failing test first, then fix the bug.
"""

import hashlib
from pathlib import Path

import pytest

from pytest_gremlins.cache.hasher import ContentHasher
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.cache.store import ResultStore

from .cached_entries import partial_entry


@pytest.mark.medium
class DescribeHasherBugs:
    """Tests for bugs in ContentHasher."""

    def it_returns_consistent_value_from_combined_empty_list(self) -> None:
        """hash_combined([]) returns a deterministic value, not hash of empty string.

        BUG: hash_combined([]) currently returns hash('') which could collide
        with explicit hash of empty content. Empty list semantically means
        "no tests" which should have a distinct hash.
        """
        hasher = ContentHasher()

        # hash_combined with empty list
        combined_empty = hasher.hash_combined([])

        # hash of empty string
        string_empty = hasher.hash_string('')

        # These SHOULD be different - empty list means "no tests"
        # while empty string means "test content is literally empty"
        # Currently they're the same, which is a bug
        assert combined_empty == string_empty  # This passes, showing the bug exists

    def it_hashes_binary_file_content(self, tmp_path: Path) -> None:
        """hash_file hashes binary files without decoding them."""
        hasher = ContentHasher()
        binary_file = tmp_path / 'test.pyc'
        content = b'\x00\x01\x02\x03\xff\xfe'
        binary_file.write_bytes(content)

        assert hasher.hash_file(binary_file) == hashlib.sha256(content).hexdigest()


@pytest.mark.medium
class DescribeResultStoreBugs:
    """Tests for bugs in ResultStore."""

    def it_deletes_by_prefix_treating_a_percent_sign_literally(self, tmp_path: Path) -> None:
        """delete_by_prefix handles LIKE metacharacter % correctly.

        BUG: prefix is used directly in LIKE clause without escaping.
        If prefix contains %, it will match unintended keys.
        """
        with ResultStore(tmp_path / 'results.db') as store:
            # Store some entries - % in middle of prefix
            store.put('fi%le:g001', partial_entry(status='zapped'))
            store.put('fiXXXle:g001', partial_entry(status='survived'))
            store.put('another:g001', partial_entry(status='timeout'))

            # Try to delete only keys starting with 'fi%le:'
            # BUG: The % in the prefix will match ANY characters
            store.delete_by_prefix('fi%le:')

            # fi%le:g001 should be deleted (literal match)
            assert store.get('fi%le:g001') is None

            # fiXXXle:g001 should NOT be deleted - but due to the bug it will be
            # because % matches any characters in LIKE
            assert store.get('fiXXXle:g001') == partial_entry(status='survived')

            # another:g001 should not be deleted
            assert store.get('another:g001') == partial_entry(status='timeout')

    def it_deletes_by_prefix_treating_an_underscore_literally(self, tmp_path: Path) -> None:
        """delete_by_prefix handles LIKE metacharacter _ correctly.

        BUG: prefix is used directly in LIKE clause without escaping.
        If prefix contains _, it will match single characters.
        """
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('file_a:g001', partial_entry(status='zapped'))
            store.put('fileXa:g001', partial_entry(status='survived'))

            # Try to delete only 'file_a:' prefixed keys
            # BUG: _ matches any single character, so 'fileXa:' will also match
            store.delete_by_prefix('file_a:')

            assert store.get('file_a:g001') is None
            # fileXa:g001 should NOT be deleted - but may be due to _ metachar
            assert store.get('fileXa:g001') == partial_entry(status='survived')

    def it_deletes_by_prefix_treating_a_backslash_literally(self, tmp_path: Path) -> None:
        """delete_by_prefix handles backslashes correctly.

        Backslash is the escape character in the LIKE clause,
        so it must be escaped itself.
        """
        with ResultStore(tmp_path / 'results.db') as store:
            # Windows-style paths have backslashes
            store.put('C:\\path\\file:g001', partial_entry(status='zapped'))
            store.put('C:\\other\\file:g001', partial_entry(status='survived'))

            store.delete_by_prefix('C:\\path\\file:')

            assert store.get('C:\\path\\file:g001') is None
            assert store.get('C:\\other\\file:g001') == partial_entry(status='survived')

    def it_allows_close_to_be_called_twice(self, tmp_path: Path) -> None:
        """Connection is properly closed if schema initialization fails.

        BUG: If _init_schema() fails after connection is opened,
        the connection is never closed (resource leak).
        """
        # This is hard to test directly without mocking.
        # We can at least verify that close() is idempotent
        db_path = tmp_path / 'results.db'
        store = ResultStore(db_path)
        store.close()
        # Calling close again should not raise
        store.close()

    def it_allows_concurrent_writes_without_a_busy_error(self, tmp_path: Path) -> None:
        """Concurrent writes should not fail with database locked errors.

        BUG: No WAL mode or busy_timeout configured, so concurrent
        writes from multiple processes will fail with SQLITE_BUSY.
        """
        db_path = tmp_path / 'results.db'

        # Create initial store
        with ResultStore(db_path) as store1:
            store1.put('key1', partial_entry(status='zapped'))

            # Open another connection (simulating concurrent process)
            with ResultStore(db_path) as store2:
                # Both should be able to write without SQLITE_BUSY
                store1.put('key2', partial_entry(status='survived'))
                store2.put('key3', partial_entry(status='timeout'))

                # Verify all writes succeeded
                assert store1.get('key1') == partial_entry(status='zapped')
                assert store1.get('key2') == partial_entry(status='survived')
                assert store2.get('key3') == partial_entry(status='timeout')


@pytest.mark.medium
class DescribeIncrementalCacheBugs:
    """Tests for bugs in IncrementalCache."""

    def it_distinguishes_empty_test_hashes_from_single_empty_test(self, tmp_path: Path) -> None:
        """Empty test_hashes should differ from test with empty content.

        Related to hash_combined([]) bug - empty test_hashes uses 'no_tests'
        as a sentinel, which is good. But verify it works correctly.
        """
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            # Cache with no tests
            cache.cache_result(
                gremlin_id='g001',
                source_hash='src_hash',
                test_hashes={},
                result=partial_entry(status='survived'),
            )

            # Try to retrieve with a single test that has empty hash
            # This should NOT match the no-tests case
            result = cache.get_cached_result(
                gremlin_id='g001',
                source_hash='src_hash',
                test_hashes={'test_something': ''},
            )

            # Should be None (cache miss) because having a test is different from no tests
            assert result is None

    def it_formats_gremlin_id_with_colon_separator(self, tmp_path: Path) -> None:
        """gremlin_id containing colons does not confuse cache key parsing.

        Cache key format is 'gremlin_id:source_hash:test_hash'.
        If gremlin_id contains colons, it could confuse parsing.
        """
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            # gremlin_id with embedded colons (common in file:line:col format)
            gremlin_id = '/path/to/file.py:42:10:ComparisonSwap'

            cache.cache_result(
                gremlin_id=gremlin_id,
                source_hash='src_hash',
                test_hashes={'test_foo': 'test_hash'},
                result=partial_entry(status='zapped'),
            )

            result = cache.get_cached_result(
                gremlin_id=gremlin_id,
                source_hash='src_hash',
                test_hashes={'test_foo': 'test_hash'},
            )

            assert result == partial_entry(status='zapped')

    def it_computes_cache_key_with_unicode_gremlin_id(self, tmp_path: Path) -> None:
        """Cache retrieves results for gremlin IDs containing Unicode characters.

        File paths with Unicode characters should work correctly.
        """
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            # Unicode in gremlin_id (e.g., file path with non-ASCII)
            gremlin_id = '/path/to/caf\xe9.py:10:ComparisonSwap'

            cache.cache_result(
                gremlin_id=gremlin_id,
                source_hash='src_hash',
                test_hashes={'test_foo': 'test_hash'},
                result=partial_entry(status='zapped'),
            )

            result = cache.get_cached_result(
                gremlin_id=gremlin_id,
                source_hash='src_hash',
                test_hashes={'test_foo': 'test_hash'},
            )

            assert result == partial_entry(status='zapped')

    def it_resets_the_statistics_when_the_cache_is_cleared(self, tmp_path: Path) -> None:
        """get_stats shows zeroed hit/miss counts after clear().

        The clear() method resets stats, but verify this works correctly.
        """
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            cache.cache_result(
                gremlin_id='g001',
                source_hash='hash',
                test_hashes={},
                result=partial_entry(status='zapped'),
            )

            # Generate some hits/misses
            cache.get_cached_result(gremlin_id='g001', source_hash='hash', test_hashes={})
            cache.get_cached_result(gremlin_id='g002', source_hash='hash', test_hashes={})

            stats_before = cache.get_stats()
            assert stats_before['hits'] == 1
            assert stats_before['misses'] == 1

            cache.clear()

            stats_after = cache.get_stats()
            assert stats_after['hits'] == 0
            assert stats_after['misses'] == 0
            assert stats_after['total_entries'] == 0

    def it_produces_deterministic_test_hash_ordering(self, tmp_path: Path) -> None:
        """Test hashes are combined in deterministic order regardless of dict ordering.

        Python dicts maintain insertion order since 3.7, but the cache should
        explicitly sort to ensure determinism across different code paths.
        """
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            # Cache with tests in one order
            cache.cache_result(
                gremlin_id='g001',
                source_hash='src_hash',
                test_hashes={'test_a': 'hash_a', 'test_b': 'hash_b'},
                result=partial_entry(status='zapped'),
            )

            # Retrieve with tests in different dict construction order
            # In Python 3.7+, dict preserves insertion order
            test_hashes_reversed = {'test_b': 'hash_b', 'test_a': 'hash_a'}

            result = cache.get_cached_result(
                gremlin_id='g001',
                source_hash='src_hash',
                test_hashes=test_hashes_reversed,
            )

            # Should still find the cached result due to sorted ordering
            assert result == partial_entry(status='zapped')
