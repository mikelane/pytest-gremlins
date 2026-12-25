"""The recorder keeps back cache writes until a decision; the helpers map decisions onto results."""

from __future__ import annotations

import ast
from dataclasses import replace

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.recording import (
    REJECTION_PREFIX,
    ResultRecorder,
    is_reviewable,
    rejected_result,
)
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)


def _gremlin(gremlin_id: str = 'calc_1a2b_g001') -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='calc.py',
        line_number=3,
        original_node=ast.parse('1 + 1').body[0],
        mutated_node=ast.parse('1 - 1').body[0],
        operator_name='arithmetic',
        description='+ to -',
    )


def _result(
    status: GremlinResultStatus = GremlinResultStatus.ZAPPED, gremlin_id: str = 'calc_1a2b_g001'
) -> GremlinResult:
    return GremlinResult(gremlin=_gremlin(gremlin_id), status=status, killing_test='test_calc.py::test_add')


@pytest.mark.small
class DescribeResultRecorder:
    def it_holds_a_write_and_reports_that_it_did(self) -> None:
        recorder = ResultRecorder()

        assert recorder.hold(_gremlin(), ['test_calc.py::test_add']) is True

    def it_lets_a_write_through_while_releasing(self) -> None:
        recorder = ResultRecorder()

        with recorder.releasing():
            was_held = recorder.hold(_gremlin(), ['test_calc.py::test_add'])
        written: list[str] = []
        recorder.commit(_result(), lambda gremlin, _tests, _outcome: written.append(gremlin.gremlin_id))

        assert was_held is False
        assert written == []

    def it_holds_again_once_the_release_ends(self) -> None:
        recorder = ResultRecorder()
        with recorder.releasing():
            pass

        assert recorder.hold(_gremlin(), []) is True

    def it_writes_a_committed_outcome_with_the_tests_it_was_held_with(self) -> None:
        recorder = ResultRecorder()
        recorder.hold(_gremlin(), ['test_calc.py::test_add'])
        written: list[tuple[str, tuple[str, ...], GremlinResultStatus]] = []

        recorder.commit(
            _result(),
            lambda gremlin, tests, result: written.append((gremlin.gremlin_id, tuple(tests), result.status)),
        )

        assert written == [('calc_1a2b_g001', ('test_calc.py::test_add',), GremlinResultStatus.ZAPPED)]

    def it_lets_the_commit_write_reach_the_cache_instead_of_holding_it_again(self) -> None:
        recorder = ResultRecorder()
        recorder.hold(_gremlin(), [])
        held_flags: list[bool] = []

        recorder.commit(_result(), lambda gremlin, tests, _outcome: held_flags.append(recorder.hold(gremlin, tests)))

        assert held_flags == [False]

    def it_writes_nothing_for_an_outcome_it_never_held(self) -> None:
        recorder = ResultRecorder()
        written: list[str] = []

        recorder.commit(_result(), lambda gremlin, _tests, _outcome: written.append(gremlin.gremlin_id))

        assert written == []

    def it_writes_nothing_for_a_dropped_write(self) -> None:
        recorder = ResultRecorder()
        recorder.hold(_gremlin(), [])
        recorder.drop('calc_1a2b_g001')
        written: list[str] = []

        recorder.commit(_result(), lambda gremlin, _tests, _outcome: written.append(gremlin.gremlin_id))

        assert written == []


@pytest.mark.small
class DescribeRejectedResult:
    def it_reports_an_error_with_the_prefixed_reason(self) -> None:
        rejected = rejected_result(_result(), 'looks flaky')

        assert rejected.status is GremlinResultStatus.ERROR
        assert rejected.error_output == 'pytest-gremlins: rejected by the runner: looks flaky'
        assert rejected.error_output.startswith(REJECTION_PREFIX)

    @pytest.mark.parametrize('blank_reason', ['', '   ', '\n'])
    def it_names_a_missing_reason_instead_of_leaving_the_message_empty(self, blank_reason: str) -> None:
        rejected = rejected_result(_result(), blank_reason)

        assert rejected.error_output == 'pytest-gremlins: rejected by the runner: (no reason given)'

    def it_forgets_the_failure_phase_of_the_kill_it_overrules(self) -> None:
        result = replace(_result(), failure_phase='call')

        rejected = rejected_result(result, 'looks flaky')

        assert rejected.failure_phase is None

    def it_forgets_the_kill_it_overrules(self) -> None:
        rejected = rejected_result(_result(), 'looks flaky')

        assert rejected.killing_test is None


@pytest.mark.small
class DescribeIsReviewable:
    def it_reviews_an_outcome_the_run_produced(self) -> None:
        assert is_reviewable(_result(), set()) is True

    def it_skips_a_cache_hit(self) -> None:
        assert is_reviewable(_result(), {'calc_1a2b_g001'}) is False

    def it_skips_a_pardoned_gremlin(self) -> None:
        assert is_reviewable(_result(GremlinResultStatus.PARDONED), set()) is False
