"""Tests measuring actual cache overhead in plugin usage pattern.

These tests identify why the cache makes things slower instead of faster. They count operations (file reads,
SQLite statements, hash calls) instead of comparing wall-clock time against a limit: a count is the same on an
idle laptop and on a loaded CI runner, a single timing sample is not (#1130).
"""

from pathlib import Path

import pytest

from pytest_gremlins.cache.hasher import ContentHasher
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.cache.store import ResultStore

from .cached_entries import partial_entry


def _write_files(directory: Path, count: int, content: str) -> list[Path]:
    directory.mkdir()
    paths = [directory / f'file_{i}.py' for i in range(count)]
    for path in paths:
        path.write_text(content)
    return paths


def _lookup_all(cache: IncrementalCache, gremlin_ids: list[str], source_hash: str, test_hashes: dict[str, str]) -> int:
    hits = 0
    for gremlin_id in gremlin_ids:
        if cache.get_cached_result(gremlin_id, source_hash, test_hashes):
            hits += 1
    return hits


@pytest.mark.medium
class DescribeUpfrontHashingOverhead:
    """Tests for upfront file hashing overhead."""

    def it_hashes_each_file_once_during_upfront_hashing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """Upfront hashing costs one read per file, however many files the project has.

        The plugin hashes ALL source and test files upfront on every run, even when the cache hit rate is 100%.
        Its cost is the number of file reads, so the count is what is guarded; wall-clock time for 50 reads
        only measures how busy the runner is.
        """
        source_files = _write_files(tmp_path / 'src', 20, '\n'.join(f'def func_{j}(): return {j}' for j in range(100)))
        test_files = _write_files(tmp_path / 'tests', 30, '\n'.join(f'def test_{j}(): assert True' for j in range(50)))
        reads: list[Path] = []
        real_read_bytes = Path.read_bytes

        def counting_read_bytes(path: Path) -> bytes:
            reads.append(path)
            return real_read_bytes(path)

        monkeypatch.setattr(Path, 'read_bytes', counting_read_bytes)

        hashes = ContentHasher().hash_files(source_files + test_files)

        assert len(hashes) == 50
        assert sorted(reads) == sorted(source_files + test_files), (
            f'Upfront hashing made {len(reads)} file reads for 50 files. '
            'This overhead occurs on every run regardless of cache hits, so it must stay at one read per file.'
        )


@pytest.mark.medium
class DescribeSqliteCommitOverhead:
    """Tests for SQLite commit overhead."""

    def it_commits_after_every_individual_write(self, tmp_path: Path) -> None:
        """Each put commits on its own, which is the overhead put_deferred avoids.

        Counting COMMIT statements does not depend on how slow the runner's disk is.
        """
        commits: list[str] = []

        def record_commit(statement: str) -> None:
            if statement == 'COMMIT':
                commits.append(statement)

        with ResultStore(tmp_path / 'results.db') as store:
            store._conn.set_trace_callback(record_commit)
            for i in range(100):
                store.put(f'key_{i}', partial_entry(status='zapped', test=f'test_{i}'))

        assert len(commits) == 100


@pytest.mark.medium
class DescribeCacheKeyComputationOverhead:
    """Tests for cache key computation overhead."""

    def it_makes_one_hash_per_key_for_repeated_test_hashes(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Count hash operations needed to build keys for many gremlins.

        For each gremlin, we build a cache key from the test hashes.
        With 100 gremlins and 10 tests each, that must cost exactly one
        hash operation per key. Counting operations is deterministic, unlike
        wall-clock time on shared CI runners.
        """
        cache_dir = tmp_path / '.gremlins_cache'
        num_gremlins = 100
        num_tests = 10

        # Pre-compute test hashes (simulating upfront hashing)
        test_hashes = {f'test_{i}': f'hash_{i}' * 10 for i in range(num_tests)}

        with IncrementalCache(cache_dir) as cache:
            hash_calls = 0
            real_hash_string = cache._hasher.hash_string

            def counting_hash_string(content: str) -> str:
                nonlocal hash_calls
                hash_calls += 1
                return real_hash_string(content)

            monkeypatch.setattr(cache._hasher, 'hash_string', counting_hash_string)
            keys = {cache._build_cache_key(f'gremlin_{i}', 'source_hash', test_hashes) for i in range(num_gremlins)}

        assert hash_calls == num_gremlins, (
            f'Cache key computation made {hash_calls} hash calls for {num_gremlins} gremlins. '
            'This happens for both cache reads AND writes, so it must stay at one per key.'
        )
        assert len(keys) == num_gremlins


@pytest.mark.medium
class DescribeTotalCacheOverhead:
    """Tests measuring total cache overhead of a fully warm run."""

    def it_looks_up_a_cached_result_with_one_query(self, tmp_path: Path) -> None:
        """A warm lookup costs one SELECT and nothing else.

        Cache overhead per gremlin is what a hit costs against the test run it saves. That cost is one indexed
        SQLite query plus one key hash, so counting statements guards it without a clock: a lookup that grew a
        second query, or a write, would show up here on any machine.
        """
        cache_dir = tmp_path / '.gremlins_cache'
        gremlin_ids = [f'gremlin_{i}' for i in range(100)]
        hasher = ContentHasher()
        source_hash = hasher.hash_string('def add(a, b): return a + b')
        test_hashes = {f'test_{i}': hasher.hash_string(f'def test_{i}(): pass') for i in range(5)}
        with IncrementalCache(cache_dir) as cache:
            for gremlin_id in gremlin_ids:
                cache.cache_result(
                    gremlin_id, source_hash, test_hashes, partial_entry(status='zapped', killing_test='test_0')
                )
        statements: list[str] = []

        with IncrementalCache(cache_dir) as cache:
            cache._store._conn.set_trace_callback(statements.append)
            hits = _lookup_all(cache, gremlin_ids, source_hash, test_hashes)

        assert hits == len(gremlin_ids)
        assert [s.split(maxsplit=1)[0] for s in statements] == ['SELECT'] * len(gremlin_ids), (
            f'{len(gremlin_ids)} warm lookups issued {len(statements)} statements, expected one SELECT each.'
        )
