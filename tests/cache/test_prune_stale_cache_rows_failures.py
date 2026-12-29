"""Prune failures caused by SQLite locks or corruption finish the run without losing cached rows (#1332)."""

from __future__ import annotations

import ast
from pathlib import Path
import sqlite3
from unittest.mock import (
    create_autospec,
    patch,
)

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.cache.periodic_flush import PeriodicFlusher
from pytest_gremlins.cache.store import ResultStore
from pytest_gremlins.coverage.prioritized_selector import PrioritizedSelector
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import (
    GremlinSession,
    _prune_stale_cache_rows,
    _run_mutation_testing,
)
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)

from .cached_entries import partial_entry

FIRST_SOURCE = 'def add(a, b):\n    return a + b\n'
EDITED_SOURCE = 'def add(a, b):\n    return a + b + 0\n'
TEST_SOURCE = 'from src_module import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n'
TEST_NODE_ID = 'tests/test_m.py::test_add'


def _sample_gremlin(gremlin_id: str = 'src_module_ab12_g001') -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='src_module.py',
        line_number=1,
        original_node=ast.parse('a + b', mode='eval').body,
        mutated_node=ast.parse('a - b', mode='eval').body,
        operator_name='ArithmeticOperatorSwap',
        description='+ to -',
    )


def _stored_keys(db_path: Path) -> list[str]:
    with sqlite3.connect(db_path) as conn:
        keys: list[str] = []
        for (key,) in conn.execute('SELECT cache_key FROM results'):
            assert isinstance(key, str)
            keys.append(key)
    conn.close()
    return keys


def _score_summary(outlines: list[str]) -> list[str]:
    prefixes = ('Zapped:', 'Survived:', 'Mutation score:')
    return [line for line in outlines if line.startswith(prefixes)]


@pytest.mark.small
class DescribePruneStaleCacheRowsFailures:
    def it_disables_cache_and_queues_notice_naming_db_path_when_locked(self) -> None:
        fake_db_path = Path('/project/.gremlins_cache/results.db')
        mock_cache = create_autospec(IncrementalCache, instance=True)
        mock_cache.db_path = fake_db_path
        mock_cache.prune_stale_sources.side_effect = sqlite3.OperationalError('database is locked')
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=mock_cache,
            source_hashes={'src_module.py': 'new_hash'},
        )

        _prune_stale_cache_rows(gs)

        assert gs.cache is None
        assert gs.cache_enabled is False
        assert len(gs.terminal_notices) == 1
        assert str(fake_db_path) in gs.terminal_notices[0]
        assert 'OperationalError: database is locked' in gs.terminal_notices[0]
        mock_cache.close.assert_called_once()

    def it_names_cache_db_path_and_cause_when_sqlite_reports_damage(self) -> None:
        fake_db_path = Path('/project/.gremlins_cache/results.db')
        mock_cache = create_autospec(IncrementalCache, instance=True)
        mock_cache.db_path = fake_db_path
        mock_cache.prune_stale_sources.side_effect = sqlite3.DatabaseError('database disk image is malformed')
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=mock_cache,
            source_hashes={'src_module.py': 'new_hash'},
        )

        _prune_stale_cache_rows(gs)

        assert gs.cache is None
        assert gs.cache_enabled is False
        assert len(gs.terminal_notices) == 1
        assert str(fake_db_path) in gs.terminal_notices[0]
        assert 'DatabaseError: database disk image is malformed' in gs.terminal_notices[0]
        mock_cache.close.assert_called_once()


@pytest.mark.small
class DescribePruneFailureMutationFallback:
    def it_matches_uncached_verdicts_when_pruning_disables_the_cache(self) -> None:
        gremlin = _sample_gremlin()
        selector = create_autospec(PrioritizedSelector, instance=True)
        selector.select_tests_prioritized.return_value = [TEST_NODE_ID]
        mock_session = create_autospec(pytest.Session, instance=True)

        def run_session(gs: GremlinSession) -> list[GremlinResult]:
            verdict = GremlinResult(
                gremlin=gremlin,
                status=GremlinResultStatus.ZAPPED,
                killing_test=TEST_NODE_ID,
            )
            with (
                patch.object(plugin, '_get_rootdir', return_value=Path('/project')),
                patch.object(plugin, '_build_test_command', return_value=['pytest']),
                patch.object(plugin, '_build_filtered_test_command', return_value=['pytest', TEST_NODE_ID]),
                patch.object(plugin, '_test_gremlin', return_value=verdict),
                patch.object(plugin, '_confirm_kill', side_effect=lambda result, *_, **__: result),
                patch.object(plugin, '_cache_flusher_for', return_value=PeriodicFlusher(lambda: None)),
            ):
                return _run_mutation_testing(mock_session, gs)

        uncached = GremlinSession(
            enabled=True,
            gremlins=[gremlin],
            prioritized_selector=selector,
            test_node_ids={TEST_NODE_ID: TEST_NODE_ID},
            cache_enabled=False,
            run_root=Path('/runs/uncached'),
        )
        mock_cache = create_autospec(IncrementalCache, instance=True)
        mock_cache.db_path = Path('/runs/locked/.gremlins_cache/results.db')
        mock_cache.prune_stale_sources.side_effect = sqlite3.OperationalError('database is locked')
        locked_session = GremlinSession(
            enabled=True,
            gremlins=[gremlin],
            prioritized_selector=selector,
            test_node_ids={TEST_NODE_ID: TEST_NODE_ID},
            cache_enabled=True,
            cache=mock_cache,
            source_hashes={'src_module.py': 'new_hash'},
            run_root=Path('/runs/locked'),
        )

        _prune_stale_cache_rows(locked_session)

        assert run_session(locked_session) == run_session(uncached)
        assert locked_session.cache is None
        assert locked_session.cache_enabled is False


LOCK_PRUNING_CONFTEST = """
import sqlite3

from pytest_gremlins import plugin

_orig_prune = plugin._prune_stale_cache_rows


def _locked_prune(gremlin_session):
    cache = gremlin_session.cache
    if cache is None:
        return _orig_prune(gremlin_session)
    lock_conn = sqlite3.connect(str(cache.db_path), timeout=0.0)
    try:
        lock_conn.execute('BEGIN IMMEDIATE')
        return _orig_prune(gremlin_session)
    finally:
        lock_conn.close()
        plugin._prune_stale_cache_rows = _orig_prune


plugin._prune_stale_cache_rows = _locked_prune
"""


@pytest.mark.medium
class DescribeRealSqlitePruneFailures:
    def it_prunes_stale_rows_and_queues_no_notice_when_unlocked(self, tmp_path: Path) -> None:
        cache = IncrementalCache(tmp_path / '.gremlins_cache')
        prefix = plugin.gremlin_file_prefix('src_module.py')
        stale_key = f'{prefix}_g001:old_hash:tests:rf23'
        fresh_key = f'{prefix}_g001:new_hash:tests:rf23'
        cache._store.put(stale_key, partial_entry(status='zapped', killing_test='test_add'))
        cache._store.put(fresh_key, partial_entry(status='zapped', killing_test='test_add'))
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=cache,
            source_hashes={'src_module.py': 'new_hash'},
        )

        _prune_stale_cache_rows(gs)
        db_path = cache.db_path
        cache.close()

        assert gs.cache is cache
        assert gs.cache_enabled is True
        assert gs.terminal_notices == []
        assert _stored_keys(db_path) == [fresh_key]

    def it_keeps_existing_rows_on_disk_when_pruning_hits_a_lock(self, tmp_path: Path) -> None:
        cache = IncrementalCache(tmp_path / '.gremlins_cache')
        prefix = plugin.gremlin_file_prefix('src_module.py')
        stale_key = f'{prefix}_g001:old_hash:tests:rf23'
        cache._store.put(stale_key, partial_entry(status='zapped', killing_test='test_add'))
        db_path = cache.db_path
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=cache,
            source_hashes={'src_module.py': 'new_hash'},
        )

        with patch.object(cache, 'prune_stale_sources', side_effect=sqlite3.OperationalError('database is locked')):
            _prune_stale_cache_rows(gs)

        assert gs.cache is None
        assert gs.cache_enabled is False
        assert db_path.exists()
        assert len(gs.terminal_notices) == 1
        assert str(db_path) in gs.terminal_notices[0]
        assert 'OperationalError: database is locked' in gs.terminal_notices[0]
        with ResultStore(db_path) as reopened:
            assert reopened.keys() == [stale_key]

    def it_keeps_damaged_database_file_and_finishes_when_pruning_hits_sqlite_corruption(self, tmp_path: Path) -> None:
        cache_dir = tmp_path / '.gremlins_cache'
        db_path = cache_dir / 'results.db'
        prefix = plugin.gremlin_file_prefix('src_module.py')
        with IncrementalCache(cache_dir) as seeded:
            seeded._store.put(f'{prefix}_g0:old_hash:rf23', partial_entry(status='zapped', killing_test='x' * 6000))

        raw = bytearray(db_path.read_bytes())
        assert len(raw) > 8196
        raw[8192:8196] = b'\xff\xff\xff\xff'
        damaged_bytes = bytes(raw)
        db_path.write_bytes(damaged_bytes)

        cache = IncrementalCache(cache_dir)
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=cache,
            source_hashes={'src_module.py': 'new_hash'},
        )

        _prune_stale_cache_rows(gs)

        assert gs.cache is None
        assert gs.cache_enabled is False
        assert db_path.exists()
        assert db_path.read_bytes() == damaged_bytes
        assert len(gs.terminal_notices) == 1
        assert str(db_path) in gs.terminal_notices[0]
        assert 'DatabaseError:' in gs.terminal_notices[0]

    def it_finishes_with_uncached_verdicts_keeps_rows_and_prunes_later_when_unlocked(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester = pytester_with_markers
        pytester.makepyfile(src_module=FIRST_SOURCE, test_module=TEST_SOURCE)
        cached_args = ('--gremlins', '--gremlin-targets=src_module.py', '--gremlin-cache')
        pytester.runpytest(*cached_args)
        db_path = pytester.path / '.gremlins_cache' / 'results.db'
        initial_rows = sorted(_stored_keys(db_path))
        assert initial_rows
        first_hash = initial_rows[0].split(':')[1]

        pytester.makepyfile(src_module=EDITED_SOURCE)
        uncached_result = pytester.runpytest('--gremlins', '--gremlin-targets=src_module.py')
        conftest_path = pytester.path / 'conftest.py'
        base_conftest = conftest_path.read_text(encoding='utf-8')
        conftest_path.write_text(f'{base_conftest}\n{LOCK_PRUNING_CONFTEST}', encoding='utf-8')
        locked_result = pytester.runpytest(*cached_args)

        assert locked_result.ret == uncached_result.ret
        assert _score_summary(locked_result.outlines) == _score_summary(uncached_result.outlines)
        assert 'database is locked' in locked_result.stdout.str()
        assert str(db_path) in locked_result.stdout.str()
        notice_lines = [
            line
            for line in locked_result.outlines
            if line.startswith('pytest-gremlins: warning: could not prune stale rows')
        ]
        assert len(notice_lines) == 1
        assert sorted(_stored_keys(db_path)) == initial_rows

        conftest_path.write_text(base_conftest, encoding='utf-8')
        unlocked_result = pytester.runpytest(*cached_args)

        assert unlocked_result.ret == uncached_result.ret
        assert _score_summary(unlocked_result.outlines) == _score_summary(uncached_result.outlines)
        assert not any('could not prune stale rows' in line for line in unlocked_result.outlines)
        final_rows = _stored_keys(db_path)
        assert not [key for key in final_rows if f':{first_hash}:' in key]
        assert final_rows
