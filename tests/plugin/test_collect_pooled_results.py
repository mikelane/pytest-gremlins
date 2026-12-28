"""Pooled results reach the cache while the run is still going, and only once their verdict is final (issue #974)."""

from __future__ import annotations

import ast
from collections.abc import (
    Callable,
    Iterator,
)
from concurrent.futures import Future
from pathlib import Path
from typing import cast
from unittest.mock import (
    MagicMock,
    create_autospec,
    patch,
)

import pytest

from pytest_gremlins import plugin
from pytest_gremlins._typing_compat import override
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.cache.periodic_flush import PeriodicFlusher
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel.aggregator import ResultAggregator
from pytest_gremlins.parallel.exit_codes import COLLECTION_KILLING_TEST
from pytest_gremlins.parallel.pool import (
    WATCHDOG_TICK_SECONDS,
    WorkerResult,
)
from pytest_gremlins.plugin import (
    GremlinSession,
    _collect_batch_results,
    _collect_pooled_results,
    _confirm_and_cache_pooled_results,
)
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)


def _gremlin(gremlin_id: str) -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='/path/to/source.py',
        line_number=1,
        original_node=ast.parse('x > 0', mode='eval').body,
        mutated_node=ast.parse('x >= 0', mode='eval').body,
        operator_name='ComparisonOperatorSwap',
        description='> to >=',
    )


def _finished(worker_result: WorkerResult) -> Future[WorkerResult]:
    future: Future[WorkerResult] = Future()
    future.set_result(worker_result)
    return future


@pytest.fixture
def cache() -> MagicMock:
    # cast: create_autospec returns Any; the test reads the mock's call records, which IncrementalCache lacks
    return cast('MagicMock', create_autospec(IncrementalCache, instance=True))


@pytest.fixture
def gremlin_session(cache: MagicMock) -> GremlinSession:
    session = create_autospec(GremlinSession, instance=True)
    session.cache = cache
    session.cache_enabled = True
    # Real values: autospec only exposes default_factory dataclass fields on Python 3.14 and later.
    session.source_hashes = {}
    session.terminal_notices = []
    session.recorder = None
    session.load_failures_attributable = True
    # cast: create_autospec returns Any; the autospecced mock has the GremlinSession fields the code under test reads
    return cast('GremlinSession', session)


@pytest.fixture
def cache_calls() -> Iterator[list[str]]:
    """Record the gremlin id of every ``_cache_gremlin_result`` call."""
    calls: list[str] = []

    def record(gremlin: Gremlin, *_: object) -> None:
        calls.append(gremlin.gremlin_id)

    with patch.object(plugin, '_cache_gremlin_result', side_effect=record):
        yield calls


def _collect(
    results: list[WorkerResult], gremlin_session: GremlinSession, aggregator: ResultAggregator | None = None
) -> set[str]:
    futures = {_finished(result): result.gremlin_id for result in results}
    return _collect_pooled_results(
        futures,
        aggregator or ResultAggregator(total_gremlins=len(results)),
        {result.gremlin_id: _gremlin(result.gremlin_id) for result in results},
        {result.gremlin_id: _tests_for(result.gremlin_id) for result in results},
        gremlin_session,
        not_run_ids=set(),
    )


def _tests_for(gremlin_id: str) -> list[str]:
    return [f'tests/test_{gremlin_id}.py::test_it']


_WaitOutcome = tuple[set[Future[WorkerResult]], set[Future[WorkerResult]]]


def _scripted_wait(
    *outcomes: _WaitOutcome,
    on_exhausted: Callable[[], None] = lambda: None,
    seen_kwargs: list[dict[str, object]] | None = None,
) -> Callable[..., _WaitOutcome]:
    """Stand in for ``wait``: yield ``outcomes`` in turn, then run ``on_exhausted`` and raise KeyboardInterrupt.

    Each call's keyword arguments are appended to ``seen_kwargs`` when it is given.
    """
    remaining = iter(outcomes)

    def scripted(*_: object, **kwargs: object) -> _WaitOutcome:
        if seen_kwargs is not None:
            seen_kwargs.append(kwargs)
        outcome = next(remaining, None)
        if outcome is None:
            on_exhausted()
            raise KeyboardInterrupt
        return outcome

    return scripted


def _collect_stuck(
    finished: Future[WorkerResult], stuck: Future[WorkerResult], gremlin_session: GremlinSession
) -> None:
    _collect_pooled_results(
        {finished: 'g1', stuck: 'g2'},
        ResultAggregator(total_gremlins=2),
        {'g1': _gremlin('g1'), 'g2': _gremlin('g2')},
        {'g1': [], 'g2': []},
        gremlin_session,
        not_run_ids=set(),
    )


@pytest.mark.small
class DescribeCollectPooledResults:
    def it_caches_final_verdicts_as_they_arrive(
        self, gremlin_session: GremlinSession, cache: MagicMock, cache_calls: list[str]
    ) -> None:
        cached = _collect(
            [
                WorkerResult('g1', GremlinResultStatus.SURVIVED),
                WorkerResult('g2', GremlinResultStatus.ZAPPED, killing_test='tests/test_a.py::test_a'),
            ],
            gremlin_session,
        )

        assert cached == {'g1', 'g2'}
        assert sorted(cache_calls) == ['g1', 'g2']
        cache.flush.assert_called_once_with()

    def it_hands_the_cache_the_worker_verdict_and_the_gremlin_selection(self, gremlin_session: GremlinSession) -> None:
        with patch.object(plugin, '_cache_gremlin_result') as cache_result:
            _collect(
                [WorkerResult('g1', GremlinResultStatus.ZAPPED, killing_test='tests/test_a.py::test_a')],
                gremlin_session,
            )

        gremlin, selected_tests, result, session = cache_result.call_args.args
        assert (gremlin.gremlin_id, selected_tests, session) == ('g1', _tests_for('g1'), gremlin_session)
        assert (result.status, result.killing_test) == (GremlinResultStatus.ZAPPED, 'tests/test_a.py::test_a')

    def it_records_a_worker_failure_as_an_error_without_caching_it(
        self, gremlin_session: GremlinSession, cache: MagicMock, cache_calls: list[str]
    ) -> None:
        failed: Future[WorkerResult] = Future()
        failed.set_exception(RuntimeError('worker crashed'))
        aggregator = ResultAggregator(total_gremlins=1)

        cached = _collect_pooled_results(
            {failed: 'g1'}, aggregator, {'g1': _gremlin('g1')}, {'g1': []}, gremlin_session, not_run_ids=set()
        )

        assert cached == set()
        assert cache_calls == []
        cache.flush.assert_not_called()
        assert [(r.gremlin_id, r.status, r.error_output) for r in aggregator.get_results()] == [
            ('g1', GremlinResultStatus.ERROR, 'worker crashed')
        ]

    @pytest.mark.usefixtures('cache_calls')
    def it_marks_a_gremlin_whose_future_raised_as_not_run(self, gremlin_session: GremlinSession) -> None:
        crashed: Future[WorkerResult] = Future()
        crashed.set_exception(RuntimeError('worker crashed'))
        finished = _finished(WorkerResult('g2', GremlinResultStatus.SURVIVED))
        not_run_ids: set[str] = set()

        _collect_pooled_results(
            {crashed: 'g1', finished: 'g2'},
            ResultAggregator(total_gremlins=2),
            {'g1': _gremlin('g1'), 'g2': _gremlin('g2')},
            {'g1': [], 'g2': []},
            gremlin_session,
            not_run_ids=not_run_ids,
        )

        assert not_run_ids == {'g1'}

    @pytest.mark.usefixtures('cache_calls')
    def it_does_not_mark_an_error_verdict_from_the_test_run_as_not_run(self, gremlin_session: GremlinSession) -> None:
        not_run_ids: set[str] = set()

        _collect_pooled_results(
            {_finished(WorkerResult('g1', GremlinResultStatus.ERROR, error_output='boom')): 'g1'},
            ResultAggregator(total_gremlins=1),
            {'g1': _gremlin('g1')},
            {'g1': []},
            gremlin_session,
            not_run_ids=not_run_ids,
        )

        assert not_run_ids == set()

    @pytest.mark.usefixtures('cache_calls')
    def it_does_not_flush_the_cache_when_caching_is_off(
        self, gremlin_session: GremlinSession, cache: MagicMock
    ) -> None:
        gremlin_session.cache_enabled = False

        _collect([WorkerResult('g1', GremlinResultStatus.SURVIVED)], gremlin_session)

        cache.flush.assert_not_called()

    @pytest.mark.usefixtures('cache_calls')
    def it_collects_without_a_cache_object(self, gremlin_session: GremlinSession) -> None:
        gremlin_session.cache = None

        cached = _collect([WorkerResult('g1', GremlinResultStatus.SURVIVED)], gremlin_session)

        assert cached == {'g1'}

    def it_does_not_cache_a_timeout_before_it_is_confirmed(
        self, gremlin_session: GremlinSession, cache: MagicMock, cache_calls: list[str]
    ) -> None:
        cached = _collect([WorkerResult('g1', GremlinResultStatus.TIMEOUT)], gremlin_session)

        assert cached == set()
        assert cache_calls == []
        cache.flush.assert_not_called()

    def it_does_not_cache_a_collection_kill_before_it_is_confirmed(
        self, gremlin_session: GremlinSession, cache_calls: list[str]
    ) -> None:
        cached = _collect(
            [WorkerResult('g1', GremlinResultStatus.ZAPPED, killing_test=COLLECTION_KILLING_TEST)], gremlin_session
        )

        assert cached == set()
        assert cache_calls == []

    def it_flushes_the_cache_when_the_wait_is_interrupted(
        self, gremlin_session: GremlinSession, cache: MagicMock, cache_calls: list[str]
    ) -> None:
        finished = _finished(WorkerResult('g1', GremlinResultStatus.SURVIVED))
        stuck: Future[WorkerResult] = Future()

        with patch.object(plugin, 'wait', new=_scripted_wait(({finished}, {stuck}))), pytest.raises(KeyboardInterrupt):
            _collect_stuck(finished, stuck, gremlin_session)

        assert cache_calls == ['g1']
        cache.flush.assert_called_once_with()

    def it_flushes_on_the_interval_while_a_stuck_gremlin_keeps_the_wait_open(
        self, gremlin_session: GremlinSession, cache: MagicMock
    ) -> None:
        finished = _finished(WorkerResult('g1', GremlinResultStatus.SURVIVED))
        stuck: Future[WorkerResult] = Future()
        flushes_before_second_wait: list[int] = []

        def on_second_wait() -> None:
            flushes_before_second_wait.append(cache.flush.call_count)

        flusher = PeriodicFlusher(cache.flush, every_results=100, every_seconds=0.0)
        with (
            patch.object(plugin, 'wait', new=_scripted_wait(({finished}, {stuck}), on_exhausted=on_second_wait)),
            patch.object(plugin, '_cache_flusher_for', return_value=flusher),
            pytest.raises(KeyboardInterrupt),
        ):
            _collect_stuck(finished, stuck, gremlin_session)

        assert flushes_before_second_wait == [1]

    @pytest.mark.usefixtures('cache_calls')
    def it_waits_no_longer_than_the_flush_interval(self, gremlin_session: GremlinSession) -> None:
        stuck: Future[WorkerResult] = Future()
        seen_kwargs: list[dict[str, object]] = []
        flusher = PeriodicFlusher(lambda: None, every_seconds=7.5)

        with (
            patch.object(plugin, 'wait', new=_scripted_wait(seen_kwargs=seen_kwargs)),
            patch.object(plugin, '_cache_flusher_for', return_value=flusher),
            pytest.raises(KeyboardInterrupt),
        ):
            _collect_pooled_results(
                {stuck: 'g1'},
                ResultAggregator(total_gremlins=1),
                {'g1': _gremlin('g1')},
                {'g1': []},
                gremlin_session,
                not_run_ids=set(),
            )

        assert seen_kwargs[0]['timeout'] == pytest.approx(7.5)

    @pytest.mark.usefixtures('cache_calls')
    def it_services_the_watchdog_before_every_wait_and_wakes_up_often_enough_for_it(
        self, gremlin_session: GremlinSession
    ) -> None:
        stuck: Future[WorkerResult] = Future()
        seen_kwargs: list[dict[str, object]] = []
        events: list[str] = []
        flusher = PeriodicFlusher(lambda: None, every_seconds=7.5)

        def service() -> list[str]:
            events.append('service')
            return []

        def scripted_wait(*_: object, **kwargs: object) -> _WaitOutcome:
            events.append('wait')
            seen_kwargs.append(kwargs)
            raise KeyboardInterrupt

        with (
            patch.object(plugin, 'wait', new=scripted_wait),
            patch.object(plugin, '_cache_flusher_for', return_value=flusher),
            pytest.raises(KeyboardInterrupt),
        ):
            _collect_pooled_results(
                {stuck: 'g1'},
                ResultAggregator(total_gremlins=1),
                {'g1': _gremlin('g1')},
                {'g1': []},
                gremlin_session,
                service=service,
                not_run_ids=set(),
            )

        assert events == ['service', 'wait']
        assert seen_kwargs[0]['timeout'] == pytest.approx(WATCHDOG_TICK_SECONDS)

    @pytest.mark.usefixtures('cache_calls')
    def it_collects_a_verdict_the_watchdog_settles(self, gremlin_session: GremlinSession) -> None:
        hung: Future[WorkerResult] = Future()
        aggregator = ResultAggregator(total_gremlins=1)

        def settle_as_timeout() -> list[str]:
            hung.set_result(WorkerResult('g1', GremlinResultStatus.TIMEOUT))
            return ['g1']

        _collect_pooled_results(
            {hung: 'g1'},
            aggregator,
            {'g1': _gremlin('g1')},
            {'g1': []},
            gremlin_session,
            service=settle_as_timeout,
            not_run_ids=set(),
        )

        assert [(r.gremlin_id, r.status) for r in aggregator.get_results()] == [('g1', GremlinResultStatus.TIMEOUT)]
        assert len(gremlin_session.terminal_notices) == 1, gremlin_session.terminal_notices
        assert 'hung-worker watchdog killed the worker of gremlin g1 ' in gremlin_session.terminal_notices[0]
        assert 're-run alone' in gremlin_session.terminal_notices[0]

    @pytest.mark.usefixtures('cache_calls')
    def it_keeps_the_shorter_flush_interval_when_it_is_below_the_watchdog_tick(
        self, gremlin_session: GremlinSession
    ) -> None:
        stuck: Future[WorkerResult] = Future()
        seen_kwargs: list[dict[str, object]] = []
        flusher = PeriodicFlusher(lambda: None, every_seconds=WATCHDOG_TICK_SECONDS / 4)

        def scripted_wait(*_: object, **kwargs: object) -> _WaitOutcome:
            seen_kwargs.append(kwargs)
            raise KeyboardInterrupt

        with (
            patch.object(plugin, 'wait', new=scripted_wait),
            patch.object(plugin, '_cache_flusher_for', return_value=flusher),
            pytest.raises(KeyboardInterrupt),
        ):
            _collect_pooled_results(
                {stuck: 'g1'},
                ResultAggregator(total_gremlins=1),
                {'g1': _gremlin('g1')},
                {'g1': []},
                gremlin_session,
                service=list,
                not_run_ids=set(),
            )

        assert seen_kwargs[0]['timeout'] == pytest.approx(WATCHDOG_TICK_SECONDS / 4)


@pytest.mark.small
class DescribeConfirmAndCachePooledResults:
    def it_skips_results_that_were_cached_when_they_arrived(
        self, gremlin_session: GremlinSession, cache_calls: list[str]
    ) -> None:
        results = [
            GremlinResult(gremlin=_gremlin('g1'), status=GremlinResultStatus.SURVIVED),
            GremlinResult(gremlin=_gremlin('g2'), status=GremlinResultStatus.ZAPPED, killing_test='t::t'),
        ]
        test_commands: dict[str, list[str]] = {'g1': [], 'g2': []}

        confirmed = _confirm_and_cache_pooled_results(
            results, test_commands, gremlin_session, rootdir=Path(), early_cached_ids={'g1'}
        )

        assert cache_calls == ['g2']
        assert [(r.gremlin.gremlin_id, r.status) for r in confirmed] == [
            ('g1', GremlinResultStatus.SURVIVED),
            ('g2', GremlinResultStatus.ZAPPED),
        ]


def _collect_batches(
    batches: Iterator[list[WorkerResult]] | list[list[WorkerResult]], gremlin_session: GremlinSession
) -> tuple[list[GremlinResult], set[str]]:
    ids = ['g1', 'g2', 'g3']
    return _collect_batch_results(
        batches,
        {gremlin_id: _gremlin(gremlin_id) for gremlin_id in ids},
        {gremlin_id: _tests_for(gremlin_id) for gremlin_id in ids},
        gremlin_session,
    )


@pytest.mark.small
class DescribeCollectBatchResults:
    def it_caches_final_verdicts_from_every_batch(
        self, gremlin_session: GremlinSession, cache: MagicMock, cache_calls: list[str]
    ) -> None:
        unconfirmed, cached = _collect_batches(
            [
                [WorkerResult('g1', GremlinResultStatus.SURVIVED)],
                [WorkerResult('g2', GremlinResultStatus.ZAPPED, killing_test='tests/test_a.py::test_a')],
            ],
            gremlin_session,
        )

        assert cached == {'g1', 'g2'}
        assert sorted(cache_calls) == ['g1', 'g2']
        assert [(r.gremlin.gremlin_id, r.status) for r in unconfirmed] == [
            ('g1', GremlinResultStatus.SURVIVED),
            ('g2', GremlinResultStatus.ZAPPED),
        ]
        cache.flush.assert_called_once_with()

    def it_returns_a_timeout_unconfirmed_and_uncached(
        self, gremlin_session: GremlinSession, cache_calls: list[str]
    ) -> None:
        unconfirmed, cached = _collect_batches([[WorkerResult('g1', GremlinResultStatus.TIMEOUT)]], gremlin_session)

        assert cached == set()
        assert cache_calls == []
        assert [(r.gremlin.gremlin_id, r.status) for r in unconfirmed] == [('g1', GremlinResultStatus.TIMEOUT)]

    def it_does_not_cache_a_collection_kill_before_it_is_confirmed(
        self, gremlin_session: GremlinSession, cache_calls: list[str]
    ) -> None:
        unconfirmed, cached = _collect_batches(
            [[WorkerResult('g1', GremlinResultStatus.ZAPPED, killing_test=COLLECTION_KILLING_TEST)]], gremlin_session
        )

        assert cached == set()
        assert cache_calls == []
        assert [r.gremlin.gremlin_id for r in unconfirmed] == ['g1']

    def it_skips_a_worker_result_for_an_unknown_gremlin(
        self, gremlin_session: GremlinSession, cache_calls: list[str]
    ) -> None:
        unconfirmed, cached = _collect_batches(
            [[WorkerResult('unknown', GremlinResultStatus.SURVIVED), WorkerResult('g1', GremlinResultStatus.SURVIVED)]],
            gremlin_session,
        )

        assert cached == {'g1'}
        assert cache_calls == ['g1']
        assert [r.gremlin.gremlin_id for r in unconfirmed] == ['g1']

    def it_ignores_an_idle_tick_batch_that_holds_no_results(
        self, gremlin_session: GremlinSession, cache_calls: list[str]
    ) -> None:
        unconfirmed, cached = _collect_batches(
            [[], [WorkerResult('g1', GremlinResultStatus.SURVIVED)], []], gremlin_session
        )

        assert cached == {'g1'}
        assert cache_calls == ['g1']
        assert [r.gremlin.gremlin_id for r in unconfirmed] == ['g1']

    def it_flushes_the_cache_when_a_later_batch_is_interrupted(
        self, gremlin_session: GremlinSession, cache: MagicMock, cache_calls: list[str]
    ) -> None:
        def interrupted_after_one_batch() -> Iterator[list[WorkerResult]]:
            yield [WorkerResult('g1', GremlinResultStatus.SURVIVED)]
            raise KeyboardInterrupt

        with pytest.raises(KeyboardInterrupt):
            _collect_batches(interrupted_after_one_batch(), gremlin_session)

        assert cache_calls == ['g1']
        cache.flush.assert_called_once_with()

    def it_closes_the_batch_source_when_an_interrupt_lands_between_yields(
        self, gremlin_session: GremlinSession
    ) -> None:
        closed: list[bool] = []

        def suspended_between_batches() -> Iterator[list[WorkerResult]]:
            try:
                yield [WorkerResult('g1', GremlinResultStatus.SURVIVED)]
                yield [WorkerResult('g2', GremlinResultStatus.SURVIVED)]
            finally:
                closed.append(True)

        with (
            patch.object(plugin, '_cache_final_worker_result', side_effect=KeyboardInterrupt),
            pytest.raises(KeyboardInterrupt),
        ):
            _collect_batches(suspended_between_batches(), gremlin_session)

        assert closed == [True]

    @pytest.mark.usefixtures('cache_calls')
    def it_flushes_the_cache_when_closing_the_batches_raises(
        self, gremlin_session: GremlinSession, cache: MagicMock
    ) -> None:
        class BatchesWhoseCloseIsInterrupted(Iterator[list[WorkerResult]]):
            def __init__(self) -> None:
                self.yielded_first_batch = False

            @override
            def __next__(self) -> list[WorkerResult]:
                if self.yielded_first_batch:
                    raise KeyboardInterrupt
                self.yielded_first_batch = True
                return [WorkerResult('g1', GremlinResultStatus.SURVIVED)]

            def close(self) -> None:
                raise KeyboardInterrupt  # a second Ctrl-C lands while the workers are being killed

        with pytest.raises(KeyboardInterrupt):
            _collect_batches(BatchesWhoseCloseIsInterrupted(), gremlin_session)

        cache.flush.assert_called_once_with()

    def it_flushes_on_the_interval_after_a_batch_while_the_run_continues(
        self, gremlin_session: GremlinSession, cache: MagicMock, cache_calls: list[str]
    ) -> None:
        flushes_before_second_batch: list[int] = []

        def two_batches() -> Iterator[list[WorkerResult]]:
            yield [WorkerResult('g1', GremlinResultStatus.SURVIVED)]
            flushes_before_second_batch.append(cache.flush.call_count)
            yield [WorkerResult('g2', GremlinResultStatus.SURVIVED)]

        flusher = PeriodicFlusher(cache.flush, every_results=100, every_seconds=0.0)
        with patch.object(plugin, '_cache_flusher_for', return_value=flusher):
            _collect_batches(two_batches(), gremlin_session)

        assert cache_calls == ['g1', 'g2']
        assert flushes_before_second_batch == [1]

    @pytest.mark.usefixtures('cache_calls')
    def it_does_not_flush_the_cache_when_caching_is_off(
        self, gremlin_session: GremlinSession, cache: MagicMock
    ) -> None:
        gremlin_session.cache_enabled = False

        _collect_batches([[WorkerResult('g1', GremlinResultStatus.SURVIVED)]], gremlin_session)

        cache.flush.assert_not_called()


@pytest.mark.small
class DescribeCloseIfClosable:
    def it_closes_a_source_that_has_a_close_method(self) -> None:
        source = MagicMock(spec=['close'])

        plugin._close_if_closable(source)

        source.close.assert_called_once_with()

    def it_leaves_a_list_alone(self) -> None:
        batches: list[list[WorkerResult]] = [[WorkerResult('g1', GremlinResultStatus.SURVIVED)]]

        plugin._close_if_closable(batches)

        assert batches == [[WorkerResult('g1', GremlinResultStatus.SURVIVED)]]

    def it_ignores_a_close_attribute_that_is_not_callable(self) -> None:
        source = MagicMock(spec=[])
        source.close = 'not callable'

        plugin._close_if_closable(source)

        assert source.close == 'not callable'
