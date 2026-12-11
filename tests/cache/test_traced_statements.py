"""Tests for the traced_statements helper that counts SQLite statements."""

from pathlib import Path

import pytest

from pytest_gremlins.cache.store import ResultStore

from .cached_entries import partial_entry
from .commit_counter import traced_statements


@pytest.mark.medium
class DescribeTracedStatements:
    """Tests for recording the statements a store runs."""

    def it_records_each_statement_the_store_runs(self, tmp_path: Path) -> None:
        with ResultStore(tmp_path / 'results.db') as store, traced_statements(store) as statements:
            store.get('missing')

        assert [s.split(maxsplit=1)[0] for s in statements] == ['SELECT']

    def it_stops_recording_after_the_block_exits(self, tmp_path: Path) -> None:
        with ResultStore(tmp_path / 'results.db') as store:
            with traced_statements(store) as statements:
                store.get('first')
            recorded = list(statements)

            store.put('later', partial_entry(status='zapped'))

        assert recorded != []
        assert statements == recorded

    def it_stops_recording_when_the_block_raises(self, tmp_path: Path) -> None:
        with ResultStore(tmp_path / 'results.db') as store:
            with pytest.raises(RuntimeError), traced_statements(store) as statements:
                raise RuntimeError('boom')
            store.get('after')

        assert statements == []

    def it_keeps_recording_until_the_store_closes(self, tmp_path: Path) -> None:
        store = ResultStore(tmp_path / 'results.db')

        with traced_statements(store) as statements, store:
            store.put_deferred('pending', partial_entry(status='zapped'))

        assert statements.count('COMMIT') == 1
