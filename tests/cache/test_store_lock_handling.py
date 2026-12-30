"""Regression tests for SQLite lock handling in ResultStore and plugin startup (#1331)."""

from __future__ import annotations

import sqlite3
from typing import TYPE_CHECKING, Literal

import pytest

from pytest_gremlins.cache import store as store_module
from pytest_gremlins.cache.store import ResultStore

from .cached_entries import partial_entry

if TYPE_CHECKING:
    from pathlib import Path


def _fast_sqlite_connect(monkeypatch: pytest.MonkeyPatch, timeout: float = 0.05) -> None:
    """Shorten SQLite's busy timeout in tests while keeping real SQLite locking."""
    real_connect = sqlite3.connect

    def connect_with_short_timeout(
        database: str,
        timeout: float = timeout,
        isolation_level: Literal['DEFERRED', 'EXCLUSIVE', 'IMMEDIATE'] | None = 'DEFERRED',
    ) -> sqlite3.Connection:
        return real_connect(database, timeout=timeout, isolation_level=isolation_level)

    monkeypatch.setattr(store_module.sqlite3, 'connect', connect_with_short_timeout)


@pytest.mark.medium
class DescribeResultStoreLockHandling:
    """Tests for keeping a healthy cache database intact when SQLite locks it."""

    def it_raises_and_preserves_rows_when_opening_an_exclusively_locked_database(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Opening a healthy DB locked with BEGIN EXCLUSIVE raises without deleting or replacing the file."""
        db_path = tmp_path / 'results.db'
        existing = partial_entry(gremlin_id='g001', status='zapped')
        with ResultStore(db_path) as store:
            store.put('existing_key', existing)

        original_inode = db_path.stat().st_ino
        _fast_sqlite_connect(monkeypatch)

        locker = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            locker.execute('BEGIN EXCLUSIVE')
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                ResultStore(db_path)
            assert db_path.exists()
            assert db_path.stat().st_ino == original_inode
        finally:
            locker.execute('ROLLBACK')
            locker.close()

        with ResultStore(db_path) as store:
            assert store.get('existing_key') == existing

    def it_recreates_database_when_sqlite_reports_corrupt_disk_image(
        self,
        tmp_path: Path,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """A file with a valid SQLite header but corrupted btree pages is recreated with the warning."""
        db_path = tmp_path / 'results.db'
        with ResultStore(db_path) as store:
            store.put('k1', partial_entry(status='zapped'))

        data = bytearray(db_path.read_bytes())
        # Corrupt the schema btree page after the 100-byte SQLite header so SQLite reports SQLITE_CORRUPT.
        data[100:200] = b'\xff' * 100
        db_path.write_bytes(bytes(data))

        with ResultStore(db_path) as store:
            store.put('fresh', partial_entry(status='survived'))
            retrieved = store.get('fresh')

        assert retrieved == partial_entry(status='survived')
        assert 'Cache database corrupted at' in caplog.text

    def it_closes_the_connection_when_close_flush_is_blocked_by_a_reader(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """When close() fails to commit due to a reader lock, the connection is still closed."""
        db_path = tmp_path / 'results.db'
        committed = partial_entry(gremlin_id='g001', status='zapped')
        _fast_sqlite_connect(monkeypatch)

        store = ResultStore(db_path)
        store.put('committed_key', committed)
        store.put_deferred('deferred_key', partial_entry(gremlin_id='g002', status='survived'))

        reader = sqlite3.connect(str(db_path), isolation_level=None)
        caught: sqlite3.OperationalError | None = None
        try:
            reader.execute('BEGIN')
            reader.execute('SELECT cache_key FROM results').fetchall()

            try:
                store.close()
            except sqlite3.OperationalError as exc:
                caught = exc
        finally:
            reader.execute('ROLLBACK')
            reader.close()

        assert caught is not None
        # Even while `caught` (and its traceback) is still held, another connection reads immediately.
        checker = sqlite3.connect(str(db_path), timeout=0)
        try:
            row = checker.execute(
                'SELECT result_json FROM results WHERE cache_key = ?',
                ('committed_key',),
            ).fetchone()
            assert row is not None
        finally:
            checker.close()
        assert caught is not None

    def it_stores_pending_rows_at_close_after_an_earlier_flush_failed(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Rows waiting in a failed flush are committed when the database is free at close()."""
        db_path = tmp_path / 'results.db'
        deferred = partial_entry(gremlin_id='g002', status='survived')
        _fast_sqlite_connect(monkeypatch)

        store = ResultStore(db_path)
        store.put('committed_key', partial_entry(gremlin_id='g001', status='zapped'))
        store.put_deferred('deferred_key', deferred)

        reader = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            reader.execute('BEGIN')
            reader.execute('SELECT cache_key FROM results').fetchall()
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                store.flush()
        finally:
            reader.execute('ROLLBACK')
            reader.close()

        store.close()

        with ResultStore(db_path) as reopened:
            assert reopened.get('deferred_key') == deferred


@pytest.mark.medium
class DescribePluginLockedCacheStartup:
    """Tests for --gremlin-cache when the cache database is locked at startup."""

    def it_runs_without_cache_prints_notice_and_leaves_locked_db_alone(
        self,
        pytester: pytest.Pytester,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With --gremlin-cache and a locked DB, pytest-gremlins runs without cache and preserves the DB."""
        pytester.makepyfile(
            target='def add(a, b):\n    return a + b\n',
            test_target='from target import add\n\ndef test_add():\n    assert add(1, 2) == 3\n',
        )
        db_path = pytester.path / '.gremlins_cache' / 'results.db'
        existing = partial_entry(gremlin_id='g001', status='zapped')
        with ResultStore(db_path) as store:
            store.put('existing_key', existing)
        original_inode = db_path.stat().st_ino

        _fast_sqlite_connect(monkeypatch)

        locker = sqlite3.connect(str(db_path), isolation_level=None)
        try:
            locker.execute('BEGIN EXCLUSIVE')
            result = pytester.runpytest(
                '-p',
                'no:test_categories',
                '--gremlins',
                '--gremlin-targets=target.py',
                '--gremlin-cache',
            )
            assert db_path.exists()
            assert db_path.stat().st_ino == original_inode
        finally:
            locker.execute('ROLLBACK')
            locker.close()

        assert result.ret == 0
        output = result.stdout.str()
        assert 'running without cache' in output.lower()
        assert 'zapped' in output.lower()

        with ResultStore(db_path) as store:
            assert store.get('existing_key') == existing
