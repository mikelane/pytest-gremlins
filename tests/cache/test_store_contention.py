"""A locked cache database is kept, and a store never leaves its connection open (finding 2).

SQLite reports "database is locked" as an ``OperationalError``, a subclass of ``DatabaseError``. Only a
database SQLite confirms as corrupt or not a database is deleted; every other failure leaves the file alone.
"""

from __future__ import annotations

import logging
from pathlib import Path
import sqlite3
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.cache import store as store_module
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.cache.store import ResultStore

from .cached_entries import partial_entry

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterator,
    )

SENTINEL_KEY = 'sentinel'
SHORT_WAIT_SECONDS = 0.05
SQLITE_CORRUPT_INDEX = 779
SQLITE_FULL = 13


class _CorruptIndexError(sqlite3.DatabaseError):
    """An error carrying SQLite's extended corrupt-index code, which a real file cannot be made to raise."""

    sqlite_errorcode = SQLITE_CORRUPT_INDEX


class _DiskFullError(sqlite3.OperationalError):
    """An error carrying SQLite's disk-full code."""

    sqlite_errorcode = SQLITE_FULL


def _write_database(db_path: Path) -> None:
    """Create a healthy cache database holding one sentinel row."""
    with ResultStore(db_path) as store:
        store.put(SENTINEL_KEY, partial_entry(status='zapped'))


def _read_sentinel(db_path: Path) -> object:
    """Read the sentinel row with a plain connection that waits only briefly."""
    connection = sqlite3.connect(str(db_path), timeout=SHORT_WAIT_SECONDS)
    try:
        return connection.execute('SELECT result_json FROM results WHERE cache_key = ?', (SENTINEL_KEY,)).fetchone()
    finally:
        connection.close()


def _holder(db_path: Path) -> sqlite3.Connection:
    """Open a second connection that manages its own transactions."""
    return sqlite3.connect(str(db_path), isolation_level=None, timeout=SHORT_WAIT_SECONDS)


@pytest.fixture(autouse=True)
def short_busy_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make a store give up on a lock after a moment instead of SQLite's default five seconds."""
    monkeypatch.setattr(store_module, 'BUSY_TIMEOUT_SECONDS', SHORT_WAIT_SECONDS)


@pytest.fixture()
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / '.gremlins_cache' / 'results.db'
    _write_database(path)
    return path


@pytest.fixture()
def exclusive_lock(db_path: Path) -> Iterator[sqlite3.Connection]:
    holder = _holder(db_path)
    holder.execute('BEGIN EXCLUSIVE')
    try:
        yield holder
    finally:
        holder.close()


@pytest.fixture()
def opened_connections(monkeypatch: pytest.MonkeyPatch) -> list[sqlite3.Connection]:
    """Record every connection the store opens, so a test can ask whether it is closed."""
    connections: list[sqlite3.Connection] = []
    real_connect = sqlite3.connect

    def recording_connect(database: str, timeout: float = 5.0) -> sqlite3.Connection:
        connection = real_connect(database, timeout=timeout)
        connections.append(connection)
        return connection

    monkeypatch.setattr(store_module.sqlite3, 'connect', recording_connect)
    return connections


def _is_closed(connection: sqlite3.Connection) -> bool:
    try:
        connection.execute('SELECT 1')
    except sqlite3.ProgrammingError:
        return True
    return False


@pytest.mark.medium
class DescribeOpeningALockedDatabase:
    @pytest.mark.usefixtures('exclusive_lock')
    def it_raises_instead_of_recreating(self, db_path: Path) -> None:
        with pytest.raises(sqlite3.OperationalError, match='locked'):
            ResultStore(db_path)

    @pytest.mark.usefixtures('exclusive_lock')
    def it_keeps_the_same_file(self, db_path: Path) -> None:
        inode_before = db_path.stat().st_ino

        with pytest.raises(sqlite3.OperationalError):
            ResultStore(db_path)

        assert db_path.stat().st_ino == inode_before

    def it_keeps_the_rows_for_the_next_open(self, db_path: Path, exclusive_lock: sqlite3.Connection) -> None:
        with pytest.raises(sqlite3.OperationalError):
            ResultStore(db_path)
        exclusive_lock.execute('ROLLBACK')

        with ResultStore(db_path) as store:
            assert store.get(SENTINEL_KEY) == partial_entry(status='zapped')

    @pytest.mark.usefixtures('exclusive_lock')
    def it_closes_the_connection_it_opened(
        self,
        db_path: Path,
        opened_connections: list[sqlite3.Connection],
    ) -> None:
        with pytest.raises(sqlite3.OperationalError):
            ResultStore(db_path)

        assert all(_is_closed(connection) for connection in opened_connections)

    @pytest.mark.usefixtures('exclusive_lock')
    def it_opens_with_the_busy_timeout(self, db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        timeouts: list[object] = []
        real_connect = sqlite3.connect

        def noting_connect(database: str, timeout: float = 5.0) -> sqlite3.Connection:
            timeouts.append(timeout)
            return real_connect(database, timeout=timeout)

        monkeypatch.setattr(store_module.sqlite3, 'connect', noting_connect)

        with pytest.raises(sqlite3.OperationalError):
            ResultStore(db_path)

        assert timeouts == [SHORT_WAIT_SECONDS]


@pytest.mark.medium
class DescribeOpeningACorruptDatabase:
    @staticmethod
    def _not_a_database(db_path: Path) -> None:
        db_path.write_bytes(b'not a valid sqlite database' * 100)

    @staticmethod
    def _damaged_first_page(db_path: Path) -> None:
        damaged = bytearray(db_path.read_bytes())
        damaged[100:120] = b'\xff' * 20
        db_path.write_bytes(bytes(damaged))

    @pytest.mark.parametrize('damage', [_not_a_database, _damaged_first_page])
    def it_recreates_the_database_with_a_warning(
        self, db_path: Path, damage: Callable[[Path], None], caplog: pytest.LogCaptureFixture
    ) -> None:
        damage(db_path)

        with caplog.at_level(logging.WARNING), ResultStore(db_path) as store:
            store.put('fresh', partial_entry(status='survived'))
            fresh_row = store.get('fresh')
            sentinel_row = store.get(SENTINEL_KEY)

        assert (fresh_row, sentinel_row) == (partial_entry(status='survived'), None)
        assert 'corrupted' in caplog.text.lower()

    def it_recreates_the_database_for_an_extended_corrupt_code(
        self, db_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
    ) -> None:
        real_init = ResultStore._init_schema_on_conn
        failures = [_CorruptIndexError('index is corrupt')]

        def fail_once(self: ResultStore, conn: sqlite3.Connection) -> None:
            if failures:
                raise failures.pop()
            real_init(self, conn)

        monkeypatch.setattr(ResultStore, '_init_schema_on_conn', fail_once)

        with caplog.at_level(logging.WARNING), ResultStore(db_path) as store:
            sentinel_row = store.get(SENTINEL_KEY)

        assert sentinel_row is None
        assert 'corrupted' in caplog.text.lower()


@pytest.mark.medium
class DescribeAnErrorThatIsNotCorruption:
    @staticmethod
    def _without_a_code() -> sqlite3.Error:
        return sqlite3.DatabaseError('something odd')

    @staticmethod
    def _disk_full() -> sqlite3.Error:
        return _DiskFullError('database or disk is full')

    @pytest.mark.parametrize('make_error', [_without_a_code, _disk_full])
    def it_leaves_the_file_alone_and_raises(
        self,
        db_path: Path,
        make_error: Callable[[], sqlite3.Error],
        monkeypatch: pytest.MonkeyPatch,
        opened_connections: list[sqlite3.Connection],
    ) -> None:
        error = make_error()

        def always_fail(_self: ResultStore, _conn: sqlite3.Connection) -> None:
            raise error

        monkeypatch.setattr(ResultStore, '_init_schema_on_conn', always_fail)

        with pytest.raises(sqlite3.Error) as raised:
            ResultStore(db_path)

        assert raised.value is error
        assert _read_sentinel(db_path) is not None
        assert all(_is_closed(connection) for connection in opened_connections)


@pytest.mark.medium
class DescribeClosingAStoreThatCannotCommit:
    @staticmethod
    def _store_with_a_pending_row(db_path: Path) -> ResultStore:
        store = ResultStore(db_path)
        store.put_deferred('pending', partial_entry(status='survived'))
        return store

    def it_closes_the_connection_when_the_last_flush_fails(self, db_path: Path) -> None:
        store = self._store_with_a_pending_row(db_path)
        reader = _holder(db_path)
        reader.execute('BEGIN')
        reader.execute('SELECT * FROM results').fetchall()

        with pytest.raises(sqlite3.OperationalError) as raised:
            store.close()
        reader.close()

        # The exception is still held here, and with it the failed store's frame.
        assert raised.value is not None
        assert _read_sentinel(db_path) is not None

    def it_retries_a_failed_flush_at_close(self, db_path: Path) -> None:
        store = self._store_with_a_pending_row(db_path)
        reader = _holder(db_path)
        reader.execute('BEGIN')
        reader.execute('SELECT * FROM results').fetchall()
        with pytest.raises(sqlite3.OperationalError):
            store.flush()
        reader.close()

        store.close()

        with ResultStore(db_path) as reopened:
            assert reopened.get('pending') == partial_entry(status='survived')


@pytest.mark.medium
class DescribeAnIncrementalCacheOnALockedDatabase:
    def it_closes_its_store_when_the_startup_delete_fails(self, db_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        cache_dir = db_path.parent
        closed: list[ResultStore] = []
        real_close = ResultStore.close

        def noting_close(self: ResultStore) -> None:
            closed.append(self)
            real_close(self)

        monkeypatch.setattr(ResultStore, 'close', noting_close)
        holder = _holder(db_path)
        holder.execute('BEGIN IMMEDIATE')
        try:
            with pytest.raises(sqlite3.OperationalError, match='locked'):
                IncrementalCache(cache_dir)
        finally:
            holder.close()

        assert len(closed) == 1
        assert _read_sentinel(db_path) is not None
