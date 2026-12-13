"""Tests for SQLite-based result cache.

The ResultStore persists gremlin results keyed by content hashes,
enabling instant cache hits for unchanged code.
"""

from pathlib import Path

import pytest

from pytest_gremlins.cache.store import ResultStore
from pytest_gremlins.reporting.results import GremlinResultStatus

from .cached_entries import partial_entry


@pytest.mark.medium
class DescribeResultStore:
    """Tests for ResultStore class."""

    def it_creates_database_file(self, tmp_path: Path) -> None:
        """Store creates SQLite database at specified path."""
        db_path = tmp_path / '.gremlins_cache' / 'results.db'

        with ResultStore(db_path):
            pass

        assert db_path.exists()

    def it_creates_parent_directories(self, tmp_path: Path) -> None:
        """Store creates parent directories if they don't exist."""
        db_path = tmp_path / 'nested' / 'deep' / 'results.db'

        with ResultStore(db_path):
            pass

        assert db_path.exists()

    def it_returns_none_for_unknown_key(self, tmp_path: Path) -> None:
        """get returns None for cache miss."""
        with ResultStore(tmp_path / 'results.db') as store:
            result = store.get('nonexistent_key')

        assert result is None

    def it_retrieves_a_stored_result_with_get(self, tmp_path: Path) -> None:
        """put stores result that can be retrieved with get."""
        cache_key = 'abc123'
        result = partial_entry(gremlin_id='g001', status=GremlinResultStatus.ZAPPED.value, killing_test='test_foo')

        with ResultStore(tmp_path / 'results.db') as store:
            store.put(cache_key, result)
            retrieved = store.get(cache_key)

        assert retrieved == result

    def it_overwrites_an_existing_entry_on_put(self, tmp_path: Path) -> None:
        """put replaces existing entry with same key."""
        cache_key = 'abc123'
        original = partial_entry(gremlin_id='g001', status='zapped')
        updated = partial_entry(gremlin_id='g001', status='survived')

        with ResultStore(tmp_path / 'results.db') as store:
            store.put(cache_key, original)
            store.put(cache_key, updated)
            retrieved = store.get(cache_key)

        assert retrieved == updated

    def it_persists_across_instances(self, tmp_path: Path) -> None:
        """Data persists when store is reopened."""
        db_path = tmp_path / 'results.db'
        cache_key = 'persistent_key'
        result = partial_entry(gremlin_id='g001', status='zapped')

        with ResultStore(db_path) as store1:
            store1.put(cache_key, result)

        with ResultStore(db_path) as store2:
            retrieved = store2.get(cache_key)

        assert retrieved == result

    def it_removes_an_entry_on_delete(self, tmp_path: Path) -> None:
        """delete removes entry from cache."""
        cache_key = 'to_delete'
        result = partial_entry(gremlin_id='g001', status='zapped')

        with ResultStore(tmp_path / 'results.db') as store:
            store.put(cache_key, result)
            store.delete(cache_key)
            retrieved = store.get(cache_key)

        assert retrieved is None

    def it_ignores_deletion_of_nonexistent_keys(self, tmp_path: Path) -> None:
        """delete on missing key does nothing (no error)."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.delete('nonexistent')  # No exception raised

    def it_removes_every_entry_on_clear(self, tmp_path: Path) -> None:
        """clear removes all cached entries."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('key1', partial_entry(status='zapped'))
            store.put('key2', partial_entry(status='survived'))
            store.clear()
            result1 = store.get('key1')
            result2 = store.get('key2')

        assert result1 is None
        assert result2 is None

    def it_reports_an_existing_key_as_present(self, tmp_path: Path) -> None:
        """has returns True when key exists in cache."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('exists', partial_entry(status='zapped'))
            result = store.has('exists')

        assert result is True

    def it_reports_a_missing_key_as_absent(self, tmp_path: Path) -> None:
        """has returns False when key not in cache."""
        with ResultStore(tmp_path / 'results.db') as store:
            result = store.has('missing')

        assert result is False

    def it_lists_every_cached_key(self, tmp_path: Path) -> None:
        """keys returns list of all cached keys."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('alpha', partial_entry(status='zapped'))
            store.put('beta', partial_entry(status='survived'))
            store.put('gamma', partial_entry(status='timeout'))
            keys = store.keys()

        assert set(keys) == {'alpha', 'beta', 'gamma'}

    def it_lists_no_keys_when_the_store_is_empty(self, tmp_path: Path) -> None:
        """keys returns empty list for empty cache."""
        with ResultStore(tmp_path / 'results.db') as store:
            keys = store.keys()

        assert keys == []

    def it_returns_number_of_entries(self, tmp_path: Path) -> None:
        """count returns total number of cached entries."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('key1', partial_entry(status='zapped'))
            store.put('key2', partial_entry(status='survived'))
            count = store.count()

        assert count == 2

    def it_returns_zero_when_empty(self, tmp_path: Path) -> None:
        """count returns 0 for empty cache."""
        with ResultStore(tmp_path / 'results.db') as store:
            count = store.count()

        assert count == 0

    def it_closes_the_connection_when_the_context_manager_exits(self, tmp_path: Path) -> None:
        """Store can be used as context manager."""
        db_path = tmp_path / 'results.db'

        with ResultStore(db_path) as store:
            store.put('key', partial_entry(status='zapped'))

        # Reopening should work (connection was closed properly)
        with ResultStore(db_path) as store2:
            result = store2.get('key')

        assert result == partial_entry(status='zapped')

    def it_stores_complex_nested_data(self, tmp_path: Path) -> None:
        """Store handles complex nested data structures."""
        complex_result = partial_entry(
            gremlin_id='g001',
            file_path='/path/to/file.py',
            line_number=42,
            status='survived',
            tests_run=['test_a', 'test_b', 'test_c'],
            metadata={
                'operator': 'comparison',
                'original': '<',
                'mutated': '<=',
            },
        )

        with ResultStore(tmp_path / 'results.db') as store:
            store.put('complex', complex_result)
            retrieved = store.get('complex')

        assert retrieved == complex_result

    def it_removes_only_the_keys_with_the_given_prefix(self, tmp_path: Path) -> None:
        """delete_by_prefix removes all keys with given prefix."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('file1:g001', partial_entry(status='zapped'))
            store.put('file1:g002', partial_entry(status='survived'))
            store.put('file2:g001', partial_entry(status='zapped'))
            store.delete_by_prefix('file1:')
            file1_g001 = store.get('file1:g001')
            file1_g002 = store.get('file1:g002')
            file2_g001 = store.get('file2:g001')

        assert file1_g001 is None
        assert file1_g002 is None
        assert file2_g001 == partial_entry(status='zapped')

    def it_does_nothing_when_flushing_with_no_pending_writes(self, tmp_path: Path) -> None:
        """flush() when no deferred writes are pending does not raise or change the stored entries."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('key1', partial_entry(status='zapped'))

            store.flush()

            assert store.keys() == ['key1']
            assert store.get('key1') == partial_entry(status='zapped')

    def it_leaves_the_cache_unchanged_when_no_key_matches_the_prefix(self, tmp_path: Path) -> None:
        """delete_by_prefix with a prefix matching nothing leaves cache unchanged."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('key1', partial_entry(status='zapped'))
            store.put('key2', partial_entry(status='survived'))

            store.delete_by_prefix('nonexistent_prefix:')

            assert store.count() == 2

    def it_deletes_every_entry_when_the_prefix_is_empty(self, tmp_path: Path) -> None:
        """delete_by_prefix('') matches every key and deletes the entire cache."""
        with ResultStore(tmp_path / 'results.db') as store:
            store.put('key1', partial_entry(status='zapped'))
            store.put('key2', partial_entry(status='survived'))
            store.put('key3', partial_entry(status='timeout'))

            store.delete_by_prefix('')

            assert store.count() == 0

    def it_recreates_database_when_corrupted(self, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
        """Corrupted database file is deleted and recreated with warning."""
        db_path = tmp_path / 'results.db'
        db_path.write_bytes(b'not a valid sqlite database')

        with ResultStore(db_path) as store:
            store.put('key1', partial_entry(status='zapped'))
            retrieved = store.get('key1')

        assert retrieved == partial_entry(status='zapped')
        assert 'corrupted' in caplog.text.lower()
