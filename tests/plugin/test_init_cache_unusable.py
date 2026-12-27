"""``_init_cache`` turns a database it cannot use into "no cache, and a notice", never a crash (finding 2)."""

from __future__ import annotations

from pathlib import Path
import sqlite3

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.cache import store as store_module
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.cache.store import ResultStore
from pytest_gremlins.instrumentation.transformer import get_default_registry
from tests.cache.cached_entries import partial_entry

SHORT_WAIT_SECONDS = 0.05


def _open(root: Path, *, clear_cache: bool = False) -> tuple[IncrementalCache | None, str | None]:
    return plugin._init_cache(root, True, clear_cache, get_default_registry().get_all())


@pytest.fixture(autouse=True)
def short_busy_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(store_module, 'BUSY_TIMEOUT_SECONDS', SHORT_WAIT_SECONDS)


@pytest.mark.medium
class DescribeInitCacheOnAnUnusableDatabase:
    def it_returns_a_notice_naming_the_lock_and_no_cache(self, tmp_path: Path) -> None:
        cache, _ = _open(tmp_path)
        assert cache is not None
        cache.close()
        holder = sqlite3.connect(str(tmp_path / '.gremlins_cache' / 'results.db'), isolation_level=None)
        holder.execute('BEGIN IMMEDIATE')

        cache, notice = _open(tmp_path)
        holder.close()

        assert cache is None
        assert notice is not None
        assert 'database is locked' in notice
        assert 'The cache was not cleared.' not in notice

    def it_returns_no_cache_when_the_cache_is_off(self, tmp_path: Path) -> None:
        assert plugin._init_cache(tmp_path, False, False, []) == (None, None)

    def it_closes_the_cache_and_says_it_was_not_cleared_when_clearing_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        closed: list[IncrementalCache] = []
        real_close = IncrementalCache.close

        def refuse_to_clear(_self: IncrementalCache) -> None:
            raise sqlite3.OperationalError('database is locked')

        def noting_close(self: IncrementalCache) -> None:
            closed.append(self)
            real_close(self)

        monkeypatch.setattr(IncrementalCache, 'clear', refuse_to_clear)
        monkeypatch.setattr(IncrementalCache, 'close', noting_close)

        cache, notice = _open(tmp_path, clear_cache=True)

        assert cache is None
        assert notice is not None
        assert 'The cache was not cleared.' in notice
        assert len(closed) == 1

    def it_keeps_a_database_with_a_damaged_data_page_and_names_the_cause(self, tmp_path: Path) -> None:
        db_path = tmp_path / '.gremlins_cache' / 'results.db'
        with ResultStore(db_path) as store:
            for number in range(300):
                store.put(f'key{number}:rf23', partial_entry(status='zapped'))
        damaged = bytearray(db_path.read_bytes())
        damaged[4096 : 4096 + 20] = b'\xff' * 20
        db_path.write_bytes(bytes(damaged))

        cache, notice = _open(tmp_path)

        assert cache is None
        assert notice is not None
        assert 'database disk image is malformed' in notice
        assert db_path.read_bytes() == bytes(damaged)
