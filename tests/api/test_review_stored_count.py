"""The review failure line counts the verdicts of this review that are in the cache database when the run ends."""

from __future__ import annotations

import ast
from contextlib import closing
from pathlib import Path
import sqlite3
from typing import (
    TYPE_CHECKING,
)

import pytest

from pytest_gremlins import (
    api,
)
from pytest_gremlins._api_plugin import ApiPlugin
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.control_run import SELECTION_FAILS_TO_LOAD_PREFIX
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import (
    GremlinSession,
    _cache_gremlin_result,
)
from pytest_gremlins.recording import ResultRecorder
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)
from tests.api._driver import (
    ALL_REPORT_FORMATS,
    NO_PLAN,
    Reply,
    run_api,
)

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterator,
        Sequence,
    )

    from pytest_gremlins.cache.store import ResultStore

pytestmark = pytest.mark.usefixtures('utf8_child_output')

TEST_NAME = 'test_calc.py::test_add'
FAILURE = ValueError('the reviewer crashed')


def _notice_for(stored: int, batch: int) -> str:
    unit = 'outcome' if stored == 1 else 'outcomes'
    return (
        f'pytest-gremlins: the review callback raised ValueError on batch {batch}; '
        f'no reports written, {stored} {unit} committed to the cache.'
    )


REJECT_THEN_RAISE = """
calls = []


def review(outcomes):
    calls.append(outcomes)
    if len(calls) == 1:
        return [api.Reject('no') for _ in outcomes]
    raise ValueError('batch two')
"""

MIXED_THEN_RAISE = """
calls = []


def review(outcomes):
    calls.append(outcomes)
    if len(calls) == 1:
        return [api.Commit(), *[api.Reject('no') for _ in outcomes[1:]]]
    raise ValueError('batch two')
"""

COMMIT_ALL = """
def review(outcomes):
    print('REVIEW-CALL:' + ','.join(outcome.gremlin_id for outcome in outcomes))
    return [api.Commit() for _ in outcomes]
"""

RAISE_FIRST = """
def review(outcomes):
    raise ValueError('batch one')
"""

BAD_RETURN_SECOND = """
calls = []


def review(outcomes):
    calls.append(outcomes)
    if len(calls) == 1:
        return [api.Commit() for _ in outcomes]
    return None
"""


def _rows_in(database: Path) -> int:
    with closing(sqlite3.connect(database)) as connection:
        return int(connection.execute('SELECT COUNT(*) FROM results').fetchone()[0])


def _run(pytester: pytest.Pytester, review_source: str, *, batch_size: int, cache: bool = True) -> Reply:
    return run_api(
        pytester,
        NO_PLAN,
        extra_args=(*(('--gremlin-cache',) if cache else ()), ALL_REPORT_FORMATS),
        review_source=review_source,
        review_batch_size=batch_size,
    )


def _reported_count(reply: Reply) -> int:
    line = next(line for line in reply.output.splitlines() if 'the review callback raised' in line)
    return int(line.split('no reports written, ')[1].split(' ')[0])


@pytest.mark.medium
class DescribeTheCountInTheLineOfARealRun:
    def it_reports_zero_when_the_only_decided_batch_was_rejected(self, pytester_with_markers: pytest.Pytester) -> None:
        failed = _run(pytester_with_markers, REJECT_THEN_RAISE, batch_size=1)

        assert failed.error == 'ValueError'
        assert _reported_count(failed) == 0
        assert _rows_in(pytester_with_markers.path / '.gremlins_cache' / 'results.db') == 0

    def it_offers_the_rejected_gremlin_again_on_a_retry(self, pytester_with_markers: pytest.Pytester) -> None:
        failed = _run(pytester_with_markers, REJECT_THEN_RAISE, batch_size=1)

        retry = _run(pytester_with_markers, COMMIT_ALL, batch_size=1)

        assert failed.error == 'ValueError'
        assert retry.review_calls[0] == (retry.outcome_ids[0],)
        assert 'Cache: 0 hits' in retry.output

    def it_reports_one_when_a_batch_commits_one_result_and_rejects_the_rest(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        failed = _run(pytester_with_markers, MIXED_THEN_RAISE, batch_size=2)

        assert failed.error == 'ValueError'
        assert _reported_count(failed) == 1
        assert _rows_in(pytester_with_markers.path / '.gremlins_cache' / 'results.db') == 1

    def it_reports_zero_when_the_first_call_raises(self, pytester_with_markers: pytest.Pytester) -> None:
        failed = _run(pytester_with_markers, RAISE_FIRST, batch_size=1)

        assert failed.error == 'ValueError'
        assert _reported_count(failed) == 0
        assert _rows_in(pytester_with_markers.path / '.gremlins_cache' / 'results.db') == 0

    def it_ends_the_line_without_a_cache_clause_when_the_cache_is_off(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        failed = _run(pytester_with_markers, MIXED_THEN_RAISE, batch_size=2, cache=False)

        assert failed.error == 'ValueError'
        assert 'on batch 2; no reports written.' in failed.output
        assert 'committed to the cache' not in failed.output

    def it_adds_nothing_for_an_invalid_return_value(self, pytester_with_markers: pytest.Pytester) -> None:
        failed = _run(pytester_with_markers, BAD_RETURN_SECOND, batch_size=1)

        assert failed.error == 'ReviewError'
        assert (
            'the review callback raised ReviewError on batch 2; no reports written, 1 outcome committed'
            in failed.output
        )
        assert _rows_in(pytester_with_markers.path / '.gremlins_cache' / 'results.db') == 1


def _gremlin(gremlin_id: str) -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='calc.py',
        line_number=3,
        original_node=ast.parse('1 + 1').body[0],
        mutated_node=ast.parse('1 - 1').body[0],
        operator_name='arithmetic',
        description='+ to -',
    )


_OPEN_CACHES: list[IncrementalCache] = []


@pytest.fixture(autouse=True)
def _close_open_caches() -> Iterator[None]:
    yield
    while _OPEN_CACHES:
        _OPEN_CACHES.pop()._store._conn.close()


def _session_with_a_real_cache(
    tmp_path: Path, results: Sequence[GremlinResult], *, cache_enabled: bool = True
) -> GremlinSession:
    gremlins = [result.gremlin for result in results]
    cache = IncrementalCache(tmp_path)
    _OPEN_CACHES.append(cache)
    session = GremlinSession(
        gremlins=gremlins,
        results=list(results),
        cache=cache,
        cache_enabled=cache_enabled,
        recorder=ResultRecorder(),
        source_hashes={'calc.py': 'source-hash'},
        test_hashes={'test_calc.py': 'test-hash'},
        test_node_ids={TEST_NAME: TEST_NAME},
    )
    for result in results:
        _cache_gremlin_result(result.gremlin, [TEST_NAME], result, session)
    return session


def _store_of(session: GremlinSession) -> ResultStore:
    assert session.cache is not None
    return session.cache._store


def _zapped(gremlin_id: str, error_output: str = '') -> GremlinResult:
    return GremlinResult(_gremlin(gremlin_id), GremlinResultStatus.ZAPPED, error_output=error_output)


def _review_script(
    *decisions: Sequence[api.Decision] | Exception,
) -> Callable[[Sequence[api.GremlinOutcome]], Sequence[api.Decision]]:
    script = iter(decisions)

    def review(_outcomes: Sequence[api.GremlinOutcome]) -> Sequence[api.Decision]:
        step = next(script)
        if isinstance(step, Exception):
            raise step
        return step

    return review


@pytest.mark.medium
class DescribeTheCountWhenTheCacheDoesNotStoreWhatWasCommitted:
    def it_does_not_count_a_committed_result_that_is_not_cacheable(self, tmp_path: Path) -> None:
        session = _session_with_a_real_cache(
            tmp_path, [_zapped('g001', error_output=SELECTION_FAILS_TO_LOAD_PREFIX), _zapped('g002'), _zapped('g003')]
        )
        review = _review_script([api.Commit(), api.Commit()], FAILURE)

        ApiPlugin(None, '', review, review_batch_size=2)._review_results(session)

        assert session.terminal_notices == [_notice_for(1, 2)]
        assert _rows_in(tmp_path / 'results.db') == 1

    def it_does_not_count_verdicts_whose_flush_failed(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _session_with_a_real_cache(tmp_path, [_zapped('g001'), _zapped('g002')])

        def locked() -> None:
            raise sqlite3.OperationalError('database is locked')

        monkeypatch.setattr(_store_of(session), 'flush', locked)
        review = _review_script([api.Commit()], FAILURE)

        ApiPlugin(None, '', review, review_batch_size=1)._review_results(session)

        assert [notice() for notice in session.late_notices] == [_notice_for(0, 2)]
        assert _rows_in(tmp_path / 'results.db') == 0

    def it_counts_what_the_cache_stores_when_it_closes(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _session_with_a_real_cache(tmp_path, [_zapped('g001'), _zapped('g002')])
        real_flush = _store_of(session).flush

        def locked() -> None:
            raise sqlite3.OperationalError('database is locked')

        monkeypatch.setattr(_store_of(session), 'flush', locked)
        ApiPlugin(None, '', _review_script([api.Commit()], FAILURE), review_batch_size=1)._review_results(session)
        monkeypatch.setattr(_store_of(session), 'flush', real_flush)
        assert session.cache is not None
        session.cache.flush()

        assert [notice() for notice in session.late_notices] == [_notice_for(1, 2)]
        assert _notice_for(1, 2) not in session.terminal_notices

    def it_counts_verdicts_that_a_later_flush_stores(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        session = _session_with_a_real_cache(tmp_path, [_zapped('g001'), _zapped('g002'), _zapped('g003')])
        real_flush = _store_of(session).flush
        failures = iter([True])

        def flush_once_failing() -> None:
            if next(failures, False):
                raise sqlite3.OperationalError('database is locked')
            real_flush()

        monkeypatch.setattr(_store_of(session), 'flush', flush_once_failing)
        review = _review_script([api.Commit()], [api.Commit()], FAILURE)

        ApiPlugin(None, '', review, review_batch_size=1)._review_results(session)

        assert _notice_for(2, 3) in session.terminal_notices
        assert _rows_in(tmp_path / 'results.db') == 2

    def it_counts_verdicts_that_the_flush_before_the_line_stores(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        session = _session_with_a_real_cache(tmp_path, [_zapped('g001'), _zapped('g002')])
        real_flush = _store_of(session).flush
        failures = iter([True])

        def flush_once_failing() -> None:
            if next(failures, False):
                raise sqlite3.OperationalError('database is locked')
            real_flush()

        monkeypatch.setattr(_store_of(session), 'flush', flush_once_failing)
        review = _review_script([api.Commit()], FAILURE)

        ApiPlugin(None, '', review, review_batch_size=1)._review_results(session)

        assert _notice_for(1, 2) in session.terminal_notices
        assert _rows_in(tmp_path / 'results.db') == 1


LOCK_THEN_RAISE = """
import sqlite3

import pytest_gremlins.plugin as plugin

calls = []
lock = []


def review(outcomes):
    calls.append(outcomes)
    if len(calls) == 1:
        connection = sqlite3.connect('.gremlins_cache/results.db', isolation_level=None)
        connection.execute('BEGIN IMMEDIATE')
        lock.append(connection)
        return [api.Commit() for _ in outcomes]
    raise ValueError('batch two')
"""

RELEASE_BEFORE_CLOSE = """

_close_session = plugin._release_session


def _release_then_close(config):
    lock[0].execute('ROLLBACK')
    lock[0].close()
    _close_session(config)


plugin._release_session = _release_then_close
"""


def _lines_with(reply: Reply, text: str) -> list[str]:
    return [line for line in [*reply.output.splitlines(), *reply.error_output.splitlines()] if text in line]


@pytest.mark.medium
class DescribeAFlushThatAnotherConnectionBlocks:
    def it_counts_the_verdicts_the_cache_stores_when_it_closes_and_prints_the_line_once(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        failed = _run(pytester_with_markers, LOCK_THEN_RAISE + RELEASE_BEFORE_CLOSE, batch_size=1)

        rows = _rows_in(pytester_with_markers.path / '.gremlins_cache' / 'results.db')
        lines = _lines_with(failed, 'the review callback raised')
        assert failed.error == 'ValueError'
        assert rows == 1
        assert lines == [_notice_for(rows, 2)]

    def it_says_zero_when_the_lock_is_never_released_and_still_raises_the_callback_error(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        failed = _run(pytester_with_markers, LOCK_THEN_RAISE, batch_size=1)

        rows = _rows_in(pytester_with_markers.path / '.gremlins_cache' / 'results.db')
        lines = _lines_with(failed, 'the review callback raised')
        assert failed.error == 'ValueError'
        assert rows == 0
        assert lines == [_notice_for(0, 2)]


READER_BLOCKS_THE_SECOND_COMMIT = """
import sqlite3

calls = []
readers = []


def review(outcomes):
    calls.append(outcomes)
    if len(calls) == 1:
        return [api.Commit() for _ in outcomes]
    if len(calls) == 2:
        reader = sqlite3.connect('.gremlins_cache/results.db', isolation_level=None)
        reader.execute('BEGIN')
        reader.execute('SELECT COUNT(*) FROM results').fetchone()
        readers.append(reader)
        return [api.Commit() for _ in outcomes]
    raise ValueError('batch three')


_run_api = api.run


def _run_and_show_the_error_beneath(*args, **kwargs):
    try:
        return _run_api(*args, **kwargs)
    except Exception as error:
        print('API-CONTEXT:' + type(error.__context__).__name__ + ':' + str(error.__context__))
        raise


api.run = _run_and_show_the_error_beneath
"""

WORKER_MODES = [
    pytest.param(('--gremlin-parallel', '--gremlin-workers=2'), id='parallel'),
    pytest.param(('--gremlin-batch', '--gremlin-workers=2'), id='batch'),
]


@pytest.mark.medium
@pytest.mark.parametrize('modes', WORKER_MODES)
class DescribeAReaderThatBlocksACommitInARunWithWorkers:
    def it_counts_the_rows_in_the_database_and_raises_the_callback_error_over_the_lock_error(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...]
    ) -> None:
        failed = run_api(
            pytester_with_markers,
            NO_PLAN,
            extra_args=('--gremlin-cache', ALL_REPORT_FORMATS, *modes),
            main_guard=True,
            review_source=READER_BLOCKS_THE_SECOND_COMMIT,
            review_batch_size=1,
        )

        rows = _rows_in(pytester_with_markers.path / '.gremlins_cache' / 'results.db')
        assert failed.error == 'ValueError'
        assert rows == 1
        assert _lines_with(failed, 'the review callback raised') == [_notice_for(rows, 3)]
        assert _lines_with(failed, 'API-CONTEXT:') == ['API-CONTEXT:OperationalError:database is locked']
