"""SQLite-based result cache for incremental analysis.

The ResultStore persists gremlin test results keyed by content hashes.
This enables instant cache lookups for unchanged code, dramatically
reducing repeat run times.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from typing import (
    TYPE_CHECKING,
    cast,
)

if TYPE_CHECKING:
    from collections.abc import (
        Mapping,
    )
    from collections.abc import Set as AbstractSet
    from pathlib import Path

    from pytest_gremlins.cache.types import CachedGremlinResult


logger = logging.getLogger(__name__)

BUSY_TIMEOUT_SECONDS = 5.0
"""How long a connection waits for another process's lock before SQLite reports "database is locked"."""


_CORRUPTION_CODES = frozenset({sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB})
_PRIMARY_CODE_MASK = 0xFF


def _is_corruption(error: sqlite3.Error) -> bool:
    """Return whether SQLite itself reported the database file as corrupt or not a database.

    The extended code carries the primary code in its low byte, so ``SQLITE_CORRUPT_INDEX`` counts. An error with
    no code (it did not come from SQLite) is never corruption.
    """
    code = getattr(error, 'sqlite_errorcode', None)
    return code is not None and code & _PRIMARY_CODE_MASK in _CORRUPTION_CODES


class ResultStore:
    """SQLite-backed cache for gremlin test results.

    Stores results as JSON blobs indexed by content-based cache keys.
    Keys are typically composed of source file hash + test file hash +
    gremlin definition.

    Example:
        >>> from pathlib import Path
        >>> store = ResultStore(Path('.gremlins_cache/results.db'))
        >>> store.put('abc123', {'status': 'zapped', 'killing_test': 'test_foo'})
        >>> store.get('abc123')
        {'status': 'zapped', 'killing_test': 'test_foo'}
        >>> store.close()
    """

    def __init__(self, db_path: Path) -> None:
        """Initialize the result store.

        If the database file is corrupted, it will be deleted and a fresh
        database will be created. A warning will be logged in this case.

        Args:
            db_path: Path to the SQLite database file. Parent directories
                     will be created if they don't exist.
        """
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db_path = db_path
        self._conn = self._open_or_recreate_db()
        self._pending_writes: list[tuple[str, str]] = []

    def _open_or_recreate_db(self) -> sqlite3.Connection:
        """Open the database, recreating it only when SQLite confirms it is corrupt.

        A locked or otherwise unusable database is not a corrupt one: its connection is closed, the file is left
        alone and the error is raised, so another process's rows are never thrown away.

        Returns:
            An open SQLite connection with initialized schema.

        Raises:
            sqlite3.Error: The database could not be opened for a reason other than corruption.
        """
        conn = sqlite3.connect(str(self._db_path), timeout=BUSY_TIMEOUT_SECONDS)
        try:
            self._init_schema_on_conn(conn)
        except sqlite3.Error as error:
            conn.close()
            if not _is_corruption(error):
                raise
            logger.warning(
                'Cache database corrupted at %s, recreating',
                self._db_path,
            )
            self._db_path.unlink(missing_ok=True)
            conn = sqlite3.connect(str(self._db_path), timeout=BUSY_TIMEOUT_SECONDS)
            try:
                self._init_schema_on_conn(conn)
            except sqlite3.Error:
                conn.close()
                raise
        return conn

    def _init_schema_on_conn(self, conn: sqlite3.Connection) -> None:
        """Create the results table if it doesn't exist.

        Args:
            conn: The database connection to initialize.
        """
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS results (
                cache_key TEXT PRIMARY KEY,
                result_json TEXT NOT NULL
            )
        """
        )
        conn.commit()

    def get(self, cache_key: str) -> CachedGremlinResult | None:
        """Retrieve a cached result by key.

        Args:
            cache_key: The content-based cache key.

        Returns:
            The cached result dictionary, or None if not found.
        """
        cursor = self._conn.execute(
            'SELECT result_json FROM results WHERE cache_key = ?',
            (cache_key,),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        # cast: this store wrote the JSON itself from a CachedGremlinResult
        return cast('CachedGremlinResult', json.loads(row[0]))

    def put(self, cache_key: str, result: CachedGremlinResult) -> None:
        """Store a result in the cache.

        Args:
            cache_key: The content-based cache key.
            result: The result dictionary to cache.
        """
        result_json = json.dumps(result)
        self._conn.execute(
            'INSERT OR REPLACE INTO results (cache_key, result_json) VALUES (?, ?)',
            (cache_key, result_json),
        )
        self._conn.commit()

    def put_deferred(self, cache_key: str, result: CachedGremlinResult) -> None:
        """Store a result without committing immediately.

        Results are batched and committed on flush() or close(). This is
        faster for bulk inserts as it reduces commit overhead.

        Args:
            cache_key: The content-based cache key.
            result: The result dictionary to cache.
        """
        result_json = json.dumps(result)
        self._pending_writes.append((cache_key, result_json))

    def flush(self) -> None:
        """Commit all pending deferred writes.

        This commits any results added via put_deferred() in a single
        transaction, which is much faster than individual commits.
        """
        if not self._pending_writes:
            return

        self._conn.executemany(
            'INSERT OR REPLACE INTO results (cache_key, result_json) VALUES (?, ?)',
            self._pending_writes,
        )
        self._conn.commit()
        self._pending_writes.clear()

    def delete(self, cache_key: str) -> None:
        """Remove a result from the cache.

        Args:
            cache_key: The cache key to remove.
        """
        self._conn.execute('DELETE FROM results WHERE cache_key = ?', (cache_key,))
        self._conn.commit()

    def delete_by_prefix(self, prefix: str) -> None:
        """Remove all results with keys matching a prefix.

        Useful for invalidating all gremlins in a specific file when
        that file's content changes.

        Args:
            prefix: The key prefix to match. All keys starting with
                    this prefix will be deleted.
        """
        # Escape LIKE metacharacters (%, _) in the prefix to treat them as literals.
        # Use backslash as the escape character (specified in ESCAPE clause).
        escaped_prefix = prefix.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        self._conn.execute(
            "DELETE FROM results WHERE cache_key LIKE ? ESCAPE '\\'",
            (escaped_prefix + '%',),
        )
        self._conn.commit()

    def prune_stale_source_hashes(self, current_hashes: Mapping[str, AbstractSet[str]]) -> None:
        """Remove rows stranded by an edit: same file, different source hash.

        A gremlin key starts ``{file_prefix}_g<digits>:{source_hash}:``. For each file prefix, every row whose
        source-hash segment is not one of the current hashes is deleted, all in one transaction. The rows are
        found with an indexed range scan on the primary key (``LIKE`` cannot use the index), then anchored on
        ``_g<digits>:`` so a longer stem such as ``mod_ab12_gx`` is not mistaken for ``mod_ab12``.

        Args:
            current_hashes: Maps each file prefix (``{stem}_{path_hash}``) to the current source hashes of every
                file sharing it. Two files can collide on the short path hash, so a prefix may hold several.
                Prefixes not named here are untouched.
        """
        stale_keys: list[tuple[str]] = []
        for file_prefix, hashes in current_hashes.items():
            gremlin_start = f'{file_prefix}_g'
            range_end = f'{file_prefix}_h'
            current_row = re.compile(rf'{re.escape(gremlin_start)}\d+:(?:{"|".join(map(re.escape, hashes))}):')
            anchored_row = re.compile(rf'{re.escape(gremlin_start)}\d+:')
            for (cache_key,) in self._conn.execute(
                'SELECT cache_key FROM results WHERE cache_key >= ? AND cache_key < ?',
                (gremlin_start, range_end),
            ):
                if anchored_row.match(cache_key) and not current_row.match(cache_key):
                    stale_keys.append((cache_key,))
        self._conn.executemany('DELETE FROM results WHERE cache_key = ?', stale_keys)
        self._conn.commit()

    def delete_keys_not_ending_with(self, suffix: str) -> None:
        """Remove every result whose key does not end with ``suffix``.

        Used to discard entries written under an older key format.

        Args:
            suffix: The key suffix to keep.
        """
        escaped_suffix = suffix.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
        self._conn.execute(
            "DELETE FROM results WHERE cache_key NOT LIKE ? ESCAPE '\\'",
            ('%' + escaped_suffix,),
        )
        self._conn.commit()

    def clear(self) -> None:
        """Remove all entries from the cache."""
        self._conn.execute('DELETE FROM results')
        self._conn.commit()

    def has(self, cache_key: str) -> bool:
        """Check if a key exists in the cache.

        Args:
            cache_key: The cache key to check.

        Returns:
            True if the key exists, False otherwise.
        """
        cursor = self._conn.execute(
            'SELECT 1 FROM results WHERE cache_key = ?',
            (cache_key,),
        )
        return cursor.fetchone() is not None

    def keys(self) -> list[str]:
        """Get all cache keys.

        Returns:
            List of all cache keys currently stored.
        """
        cursor = self._conn.execute('SELECT cache_key FROM results')
        return [row[0] for row in cursor.fetchall()]

    def count(self) -> int:
        """Get the number of cached entries.

        Returns:
            Total count of cached results.
        """
        cursor = self._conn.execute('SELECT COUNT(*) FROM results')
        return int(cursor.fetchone()[0])

    def close(self) -> None:
        """Close the database connection.

        Flushes any pending deferred writes first, which also retries an earlier failed flush. The connection is
        closed even when that flush raises, so a failed commit cannot keep the database locked for others.
        """
        try:
            self.flush()
        finally:
            self._conn.close()

    def __enter__(self) -> ResultStore:
        """Context manager entry."""
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: object,
    ) -> None:
        """Context manager exit - closes the connection."""
        self.close()
