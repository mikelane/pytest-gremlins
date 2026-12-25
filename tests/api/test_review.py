"""``review`` holds every result a run produced until the caller decides, and only committed results reach the cache."""

from __future__ import annotations

import ast
import re
import sqlite3
import sys
from textwrap import dedent
from typing import (
    TYPE_CHECKING,
    cast,
)
from unittest.mock import (
    create_autospec,
    patch,
)

import pytest

from pytest_gremlins import (
    _api_plugin,
    api,
)
from pytest_gremlins._api_plugin import ApiPlugin
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import GremlinSession
from pytest_gremlins.recording import ResultRecorder
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)
from tests.api._driver import (
    ARGS,
    CALC,
    NO_PLAN,
    TESTS,
    Reply,
    run_api,
    unvalidated_reason,
)
from tests.api.test__api_plugin import LyingSequence

if TYPE_CHECKING:
    from collections.abc import Sequence

pytestmark = pytest.mark.usefixtures('utf8_child_output')


def _unvalidated_batch_size(value: object) -> int:
    # cast: deliberately invalid input, to test that the validation rejects it
    return cast('int', value)


SERIAL = pytest.param((), False, id='serial')
PARALLEL = pytest.param(('--gremlin-parallel', '--gremlin-workers=2'), True, id='parallel')
BATCH = pytest.param(('--gremlin-batch', '--gremlin-workers=2'), True, id='batch')
ALL_MODES = [SERIAL, PARALLEL, BATCH]

CACHE = ('--gremlin-cache',)

ALL_REPORT_FORMATS = '--gremlin-report=html,json,stryker,sonarqube'

COMMIT_ALL = """
def review(outcomes):
    print('REVIEW-CALL:' + ','.join(outcome.gremlin_id for outcome in outcomes))
    return [api.Commit() for _ in outcomes]
"""

REJECT_ALL = """
def review(outcomes):
    return [api.Reject('not convincing') for _ in outcomes]
"""

RAISE_ON_SECOND_CALL = """
calls = []


def review(outcomes):
    calls.append(outcomes)
    if len(calls) == 2:
        raise ValueError('the reviewer crashed')
    return [api.Commit() for _ in outcomes]
"""

ABORT_ON_SECOND_CALL = """
calls = []


def review(outcomes):
    calls.append(outcomes)
    if len(calls) == 2:
        raise api.AbortRun('stop here')
    return [api.Commit() for _ in outcomes]
"""

WRONG_LENGTH = """
def review(outcomes):
    return [api.Commit()]
"""

WRONG_TYPE = """
def review(outcomes):
    return ['commit' for _ in outcomes]
"""

NOT_A_SEQUENCE = """
def review(outcomes):
    return None
"""


def _cache_hits(reply: Reply) -> int:
    match = re.search(r'Cache: (\d+) hits', reply.output)
    assert match is not None, reply.output
    return int(match.group(1))


def _run(
    pytester: pytest.Pytester,
    review_source: str,
    modes: tuple[str, ...],
    *,
    guarded: bool,
    review_batch_size: int | None = None,
) -> Reply:
    return run_api(
        pytester,
        NO_PLAN,
        extra_args=(*CACHE, *modes),
        main_guard=guarded,
        review_source=review_source,
        review_batch_size=review_batch_size,
    )


@pytest.mark.medium
@pytest.mark.parametrize(('modes', 'guarded'), ALL_MODES)
class DescribeCommit:
    def it_caches_committed_results_so_the_next_run_hits(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        first = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        second = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert len(first.outcomes) == len(first.gremlin_ids) > 0
        assert _cache_hits(second) == len(second.outcomes)
        assert second.verdicts() == first.verdicts()

    def it_does_not_review_cache_hits(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        second = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert second.review_calls == ()

    def it_reviews_every_outcome_in_one_call_by_default(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        reply = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert reply.review_calls == (reply.outcome_ids,)

    def it_splits_the_review_into_batches_of_the_requested_size(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        reply = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded, review_batch_size=1)

        assert reply.review_calls == tuple((gremlin_id,) for gremlin_id in reply.outcome_ids)


@pytest.mark.medium
@pytest.mark.parametrize(('modes', 'guarded'), ALL_MODES)
class DescribeTheCacheOfAReviewedRunWithoutANamespace:
    def it_reviews_every_gremlin_a_command_line_cache_run_already_cached(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        unreviewed = run_api(pytester_with_markers, NO_PLAN, extra_args=(*CACHE, *modes), main_guard=guarded)

        reviewed = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert len(unreviewed.outcomes) == len(unreviewed.gremlin_ids) > 0
        assert _cache_hits(reviewed) == 0
        assert reviewed.review_calls == (reviewed.outcome_ids,)

    def it_reuses_its_own_committed_verdicts_on_the_next_reviewed_run(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        second = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert _cache_hits(second) == len(second.outcomes)
        assert second.review_calls == ()

    def it_keeps_a_run_without_review_from_reading_reviewed_verdicts(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        unreviewed = run_api(pytester_with_markers, NO_PLAN, extra_args=(*CACHE, *modes), main_guard=guarded)

        assert _cache_hits(unreviewed) == 0


@pytest.mark.medium
@pytest.mark.parametrize(('modes', 'guarded'), ALL_MODES)
class DescribeReject:
    def it_reports_a_rejected_result_as_an_error(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        reply = _run(pytester_with_markers, REJECT_ALL, modes, guarded=guarded)

        assert len(reply.outcomes) == len(reply.gremlin_ids) > 0
        assert set(reply.verdicts().values()) == {'error'}
        assert 'pytest-gremlins: rejected by the runner: not convincing' in reply.output

    def it_never_caches_a_rejected_result(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        _run(pytester_with_markers, REJECT_ALL, modes, guarded=guarded)

        second = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert _cache_hits(second) == 0


def _run_with_reports(pytester: pytest.Pytester, review_source: str, modes: tuple[str, ...], *, guarded: bool) -> Reply:
    return run_api(
        pytester,
        NO_PLAN,
        extra_args=(*CACHE, *modes, ALL_REPORT_FORMATS),
        main_guard=guarded,
        review_source=review_source,
        review_batch_size=1,
    )


@pytest.mark.medium
@pytest.mark.parametrize(('modes', 'guarded'), ALL_MODES)
class DescribeAReviewThatRaises:
    def it_keeps_the_batches_decided_before_the_failure_and_nothing_else(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        failed = _run(pytester_with_markers, RAISE_ON_SECOND_CALL, modes, guarded=guarded, review_batch_size=1)

        retry = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert failed.error == 'ValueError'
        assert failed.message == 'the reviewer crashed'
        assert _cache_hits(retry) == 1

    def it_writes_no_reports_and_prints_one_line_when_the_review_raises(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        failed = _run_with_reports(pytester_with_markers, RAISE_ON_SECOND_CALL, modes, guarded=guarded)

        assert failed.error == 'ValueError'
        assert 'report written to' not in failed.output
        assert 'pytest-gremlins mutation report' not in failed.output
        assert (
            'pytest-gremlins: the review callback raised ValueError on batch 2; '
            'no reports written, 1 outcome committed to the cache.'
        ) in failed.output

    def it_leaves_no_report_file_on_disk_when_the_review_raises(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        _run_with_reports(pytester_with_markers, RAISE_ON_SECOND_CALL, modes, guarded=guarded)

        assert list((pytester_with_markers.path / 'coverage' / 'gremlins').glob('*')) == []

    def it_prints_the_notice_to_stderr_when_no_terminal_reporter_is_loaded(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        failed = run_api(
            pytester_with_markers,
            NO_PLAN,
            extra_args=(*CACHE, *modes, '-p', 'no:terminal', ALL_REPORT_FORMATS),
            main_guard=guarded,
            review_source=RAISE_ON_SECOND_CALL,
            review_batch_size=1,
        )

        assert (
            'pytest-gremlins: the review callback raised ValueError on batch 2; '
            'no reports written, 1 outcome committed to the cache.'
        ) in failed.error_output

    @pytest.mark.parametrize(
        'review_source',
        [
            pytest.param(WRONG_LENGTH, id='wrong-length'),
            pytest.param(WRONG_TYPE, id='wrong-type'),
            pytest.param(NOT_A_SEQUENCE, id='not-a-sequence'),
        ],
    )
    def it_raises_review_error_and_caches_nothing_for_a_wrong_return(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool, review_source: str
    ) -> None:
        failed = _run(pytester_with_markers, review_source, modes, guarded=guarded)

        retry = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert failed.error == 'ReviewError'
        assert _cache_hits(retry) == 0

    def it_ends_the_run_with_exit_code_two_on_abort_run(
        self, pytester_with_markers: pytest.Pytester, modes: tuple[str, ...], guarded: bool
    ) -> None:
        aborted = _run(pytester_with_markers, ABORT_ON_SECOND_CALL, modes, guarded=guarded, review_batch_size=1)

        retry = _run(pytester_with_markers, COMMIT_ALL, modes, guarded=guarded)

        assert aborted.error == ''
        assert aborted.exit_code == 2
        assert (
            f'pytest-gremlins: the review callback aborted the run after 1 of {len(aborted.gremlin_ids)} outcomes '
            'were decided: stop here'
        ) in aborted.output
        assert len(aborted.outcomes) == 1
        assert _cache_hits(retry) == 1


@pytest.mark.medium
class DescribeAReviewWithNothingToReview:
    def it_is_not_called_when_the_plan_leaves_no_gremlin_to_run(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers, 'def plan(inventory):\n    return []', review_source=COMMIT_ALL)

        assert reply.review_calls == ()
        assert reply.outcomes == ()


# A driver that picks the tests for every gremlin itself, runs them on workers and holds each result until it has
# looked at all of them.
HOLD_THEN_COMMIT = """
held = []


def review(outcomes):
    held.extend(outcomes)
    print('REVIEW-CALL:' + ','.join(outcome.gremlin_id for outcome in held))
    assert all(outcome.tests == ('test_calc.py::test_add',) for outcome in held)
    return [api.Commit() for _ in outcomes]
"""

ADD_TEST_FOR_EVERY_GREMLIN = """
def plan(inventory):
    return [api.GremlinPlan(gremlin.gremlin_id, tests=('test_calc.py::test_add',)) for gremlin in inventory.gremlins]
"""


@pytest.mark.medium
class DescribeADriverThatHoldsResultsOnWorkers:
    def it_commits_what_the_workers_produced_and_reuses_it_on_the_next_run(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        extra_args = (*CACHE, '--gremlin-parallel', '--gremlin-workers=2')

        first = run_api(
            pytester_with_markers,
            ADD_TEST_FOR_EVERY_GREMLIN,
            extra_args=extra_args,
            main_guard=True,
            review_source=HOLD_THEN_COMMIT,
        )
        second = run_api(
            pytester_with_markers,
            ADD_TEST_FOR_EVERY_GREMLIN,
            extra_args=extra_args,
            main_guard=True,
            review_source=HOLD_THEN_COMMIT,
        )

        assert first.error == ''
        assert first.outcome_ids == first.gremlin_ids
        assert first.review_calls == (first.gremlin_ids,)
        assert 'zapped' in first.verdicts().values()
        assert second.review_calls == ()
        assert _cache_hits(second) == len(second.outcomes)
        assert second.verdicts() == first.verdicts()


def _recorder_holding(gremlins: Sequence[Gremlin]) -> ResultRecorder:
    recorder = ResultRecorder()
    for gremlin in gremlins:
        recorder.hold(gremlin, ['test_calc.py::test_add'])
    return recorder


def _gremlin(gremlin_id: str, *, pardoned: bool = False) -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='calc.py',
        line_number=3,
        original_node=ast.parse('1 + 1').body[0],
        mutated_node=ast.parse('1 - 1').body[0],
        operator_name='arithmetic',
        description='+ to -',
        pardoned=pardoned,
    )


@pytest.mark.small
class DescribeWhatIsReviewed:
    def _session_with_results(self) -> GremlinSession:
        gremlins = [_gremlin('g001'), _gremlin('g002', pardoned=True), _gremlin('g003'), _gremlin('g004')]
        statuses = [
            GremlinResultStatus.ZAPPED,
            GremlinResultStatus.PARDONED,
            GremlinResultStatus.SURVIVED,
            GremlinResultStatus.ZAPPED,
        ]
        return GremlinSession(
            gremlins=gremlins,
            results=[GremlinResult(gremlin, status) for gremlin, status in zip(gremlins, statuses, strict=True)],
            cache_hit_ids={'g003'},
            recorder=ResultRecorder(),
        )

    def it_leaves_out_pardoned_gremlins_and_cache_hits(self) -> None:
        seen: list[tuple[str, ...]] = []

        def review(outcomes: Sequence[api.GremlinOutcome]) -> list[api.Commit]:
            seen.append(tuple(outcome.gremlin_id for outcome in outcomes))
            return [api.Commit() for _ in outcomes]

        session = self._session_with_results()
        ApiPlugin(None, '', review)._review_results(session)

        assert seen == [('g001', 'g004')]

    def it_keeps_the_unreviewed_results_next_to_the_decided_ones_in_run_order(self) -> None:
        session = self._session_with_results()

        ApiPlugin(None, '', lambda outcomes: [api.Commit() for _ in outcomes])._review_results(session)

        assert [result.gremlin.gremlin_id for result in session.results] == ['g001', 'g002', 'g003', 'g004']

    def it_does_not_call_review_when_every_result_is_a_cache_hit_or_a_pardon(self) -> None:
        session = self._session_with_results()
        session.cache_hit_ids = {'g001', 'g003', 'g004'}
        calls: list[int] = []

        ApiPlugin(None, '', lambda outcomes: calls.append(len(outcomes)) or [])._review_results(session)

        assert calls == []


@pytest.mark.small
class DescribeReviewBatchSize:
    @pytest.mark.parametrize('review_batch_size', [0, -1])
    def it_rejects_a_size_below_one_before_anything_runs(self, review_batch_size: int) -> None:
        with (
            patch('pytest.main') as pytest_main,
            pytest.raises(ValueError, match='review_batch_size must be at least 1'),
        ):
            api.run([], review=lambda outcomes: [api.Commit() for _ in outcomes], review_batch_size=review_batch_size)

        pytest_main.assert_not_called()

    @pytest.mark.parametrize('review_batch_size', [1.5, 2.0, True])
    def it_rejects_a_size_that_is_not_an_int_before_the_mutation_run_starts(self, review_batch_size: object) -> None:
        with (
            patch('pytest.main') as pytest_main,
            pytest.raises(TypeError, match='review_batch_size must be an int'),
        ):
            api.run(
                [],
                review=lambda outcomes: [api.Commit() for _ in outcomes],
                review_batch_size=_unvalidated_batch_size(review_batch_size),
            )

        pytest_main.assert_not_called()


@pytest.mark.small
class DescribeAFailingCacheFlush:
    def it_keeps_the_run_going_and_the_batch_decided(self) -> None:
        cache = create_autospec(IncrementalCache, instance=True)
        cache.flush.side_effect = sqlite3.OperationalError('database is locked')
        gremlins = [_gremlin('g001'), _gremlin('g002')]
        session = GremlinSession(
            gremlins=gremlins,
            results=[GremlinResult(gremlin, GremlinResultStatus.ZAPPED) for gremlin in gremlins],
            cache=cache,
            cache_enabled=True,
            recorder=ResultRecorder(),
        )
        plugin = ApiPlugin(None, '', lambda outcomes: [api.Commit() for _ in outcomes])

        with patch.object(_api_plugin, '_cache_gremlin_result'):
            plugin._review_results(session)

        plugin.raise_callback_failure()
        cache.flush.assert_called()
        assert any('could not write finished results to the cache' in notice for notice in session.terminal_notices)
        assert [result.gremlin.gremlin_id for result in session.results] == ['g001', 'g002']


@pytest.mark.small
class DescribeAnAbortedReview:
    def _session_with_two_results(self) -> GremlinSession:
        gremlins = [_gremlin('g001'), _gremlin('g002')]
        return GremlinSession(
            gremlins=gremlins,
            results=[GremlinResult(gremlin, GremlinResultStatus.ZAPPED) for gremlin in gremlins],
            recorder=_recorder_holding(gremlins),
        )

    def it_tells_the_terminal_how_far_the_review_got_and_why_it_stopped(self) -> None:
        decisions = iter([[api.Commit()]])

        def review(_outcomes: Sequence[api.GremlinOutcome]) -> list[api.Commit]:
            try:
                return next(decisions)
            except StopIteration:
                raise api.AbortRun('stop here') from None

        session = self._session_with_two_results()

        with patch.object(_api_plugin, '_cache_gremlin_result'):
            ApiPlugin(None, '', review, review_batch_size=1)._review_results(session)

        assert session.terminal_notices == [
            'pytest-gremlins: the review callback aborted the run after 1 of 2 outcomes were decided: stop here'
        ]

    def it_leaves_the_reason_out_when_the_abort_gave_none(self) -> None:
        def review(_outcomes: Sequence[api.GremlinOutcome]) -> list[api.Commit]:
            raise api.AbortRun

        session = self._session_with_two_results()

        ApiPlugin(None, '', review)._review_results(session)

        assert session.terminal_notices == [
            'pytest-gremlins: the review callback aborted the run after 0 of 2 outcomes were decided'
        ]


@pytest.mark.small
class DescribeAMixedBatch:
    def it_writes_the_committed_result_and_reports_the_rejected_one_as_an_error(self) -> None:
        gremlins = [_gremlin('g001'), _gremlin('g002')]
        recorder = _recorder_holding(gremlins)
        session = GremlinSession(
            gremlins=gremlins,
            results=[GremlinResult(gremlin, GremlinResultStatus.ZAPPED) for gremlin in gremlins],
            recorder=recorder,
        )
        plugin = ApiPlugin(None, '', lambda _outcomes: [api.Commit(), api.Reject('flaky')])

        with patch.object(_api_plugin, '_cache_gremlin_result') as write:
            plugin._review_results(session)
        recorder.commit(session.results[1], write)

        plugin.raise_callback_failure()
        write.assert_called_once()
        assert write.call_args.args[0].gremlin_id == 'g001'
        assert session.results[1].status is GremlinResultStatus.ERROR
        assert session.results[1].error_output.endswith('flaky')


@pytest.mark.small
class DescribeBatchesOf:
    @pytest.mark.parametrize(
        ('size', 'expected'),
        [
            pytest.param(2, [['a', 'b'], ['c']], id='size-2'),
            pytest.param(3, [['a', 'b', 'c']], id='size-3'),
            pytest.param(5, [['a', 'b', 'c']], id='size-5'),
            pytest.param(None, [['a', 'b', 'c']], id='none'),
        ],
    )
    def it_splits_into_batches_of_at_most_the_size(self, size: int | None, expected: list[list[str]]) -> None:
        assert _api_plugin._batches_of(['a', 'b', 'c'], size) == expected

    def it_makes_no_batch_for_no_results(self) -> None:
        assert _api_plugin._batches_of([], 2) == []


@pytest.mark.small
class DescribeADecisionSequenceWhoseLengthLies:
    def it_commits_nothing_from_the_batch(self) -> None:
        gremlins = [_gremlin('g001'), _gremlin('g002')]
        recorder = _recorder_holding(gremlins)
        session = GremlinSession(
            gremlins=gremlins,
            results=[GremlinResult(gremlin, GremlinResultStatus.ZAPPED) for gremlin in gremlins],
            recorder=recorder,
        )
        plugin = ApiPlugin(None, '', lambda _outcomes: LyingSequence())

        with patch.object(_api_plugin, '_cache_gremlin_result') as write:
            plugin._review_results(session)

        write.assert_not_called()

    def it_raises_review_error_for_a_length_that_lies(self) -> None:
        gremlins = [_gremlin('g001'), _gremlin('g002')]
        session = GremlinSession(
            gremlins=gremlins,
            results=[GremlinResult(gremlin, GremlinResultStatus.ZAPPED) for gremlin in gremlins],
            recorder=ResultRecorder(),
        )
        plugin = ApiPlugin(None, '', lambda _outcomes: LyingSequence())

        plugin._review_results(session)

        with pytest.raises(api.ReviewError, match='1 decisions for 2 outcomes'):
            plugin.raise_callback_failure()


@pytest.mark.small
class DescribeABatchWithANonStringRejectionReason:
    @staticmethod
    def _plugin_and_session() -> tuple[ApiPlugin, GremlinSession]:
        gremlins = [_gremlin('g001'), _gremlin('g002')]
        session = GremlinSession(
            gremlins=gremlins,
            results=[GremlinResult(gremlin, GremlinResultStatus.ZAPPED) for gremlin in gremlins],
            recorder=_recorder_holding(gremlins),
        )
        plugin = ApiPlugin(None, '', lambda _outcomes: [api.Commit(), api.Reject(unvalidated_reason(None))])
        return plugin, session

    def it_caches_nothing_from_the_batch(self) -> None:
        plugin, session = self._plugin_and_session()

        with patch.object(_api_plugin, '_cache_gremlin_result') as write:
            plugin._review_results(session)

        write.assert_not_called()

    def it_raises_review_error_instead_of_attribute_error(self) -> None:
        plugin, session = self._plugin_and_session()

        plugin._review_results(session)

        with pytest.raises(api.ReviewError, match='reason'):
            plugin.raise_callback_failure()


KILLED_AT_SECOND_REVIEW = """
import os

from pytest_gremlins import api

calls = []


def review(outcomes):
    calls.append(outcomes)
    if len(calls) == 2:
        os._exit(0)
    return [api.Commit() for _ in outcomes]


if __name__ == '__main__':
    api.run({args!r}, review=review, review_batch_size=1)
"""


@pytest.mark.medium
class DescribeWhatAKilledRunLoses:
    def it_keeps_only_the_batches_committed_before_the_review_phase_was_cut_short(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(calc=CALC, test_calc=TESTS)
        driver = pytester_with_markers.path.parent / 'killed_driver.py'
        driver.write_text(dedent(KILLED_AT_SECOND_REVIEW.format(args=[*ARGS, *CACHE])), encoding='utf-8')
        killed = pytester_with_markers.run(sys.executable, str(driver))

        retry = run_api(pytester_with_markers, NO_PLAN, extra_args=CACHE, review_source=COMMIT_ALL)

        assert killed.ret == 0
        assert _cache_hits(retry) == 1
