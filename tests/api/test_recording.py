"""The recorder keeps back cache writes until a decision; the helpers map decisions onto results."""

from __future__ import annotations

import ast
from collections.abc import Sequence

import pytest

from pytest_gremlins import api
from pytest_gremlins._typing_compat import override
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.recording import (
    REJECTION_PREFIX,
    ResultRecorder,
    checked_decisions,
    is_reviewable,
    rejected_result,
)
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)


class LyingSequence(Sequence[api.Decision]):
    """Reports two decisions but yields one: its length and its iteration disagree."""

    @override
    def __len__(self) -> int:
        return 2

    @override
    def __getitem__(self, index):  # noqa: ANN001, ANN204
        if index == 0:
            return api.Commit()
        raise IndexError(index)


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

    def it_remembers_the_tests_a_held_write_was_reached_against(self) -> None:
        recorder = ResultRecorder()
        recorder.hold(_gremlin(), ['test_calc.py::test_add'])

        held = recorder.held_write('calc_1a2b_g001')

        assert held is not None
        assert held.selected_tests == ('test_calc.py::test_add',)

    def it_lets_a_write_through_while_releasing(self) -> None:
        recorder = ResultRecorder()

        with recorder.releasing():
            diverted = recorder.hold(_gremlin(), ['test_calc.py::test_add'])

        assert diverted is False
        assert recorder.held_write('calc_1a2b_g001') is None

    def it_holds_again_once_the_release_ends(self) -> None:
        recorder = ResultRecorder()
        with recorder.releasing():
            pass

        assert recorder.hold(_gremlin(), []) is True

    def it_writes_a_committed_outcomewith_the_tests_it_was_held_with(self) -> None:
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
        diverted: list[bool] = []

        recorder.commit(_result(), lambda gremlin, tests, _outcome: diverted.append(recorder.hold(gremlin, tests)))

        assert diverted == [False]

    def it_writes_nothing_for_a_outcomeit_never_held(self) -> None:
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

    def it_forgets_the_kill_it_overrules(self) -> None:
        rejected = rejected_result(_result(), 'looks flaky')

        assert rejected.killing_test is None


@pytest.mark.small
class DescribeIsReviewable:
    def it_reviews_a_outcomethe_run_produced(self) -> None:
        assert is_reviewable(_result(), set()) is True

    def it_skips_a_cache_hit(self) -> None:
        assert is_reviewable(_result(), {'calc_1a2b_g001'}) is False

    def it_skips_a_pardoned_gremlin(self) -> None:
        assert is_reviewable(_result(GremlinResultStatus.PARDONED), set()) is False


@pytest.mark.small
class DescribeCheckedDecisions:
    def it_returns_the_decisions_when_there_is_one_per_outcome(self) -> None:
        decisions = [api.Commit(), api.Reject('no')]

        assert checked_decisions(decisions, 2) == decisions

    def it_accepts_a_tuple(self) -> None:
        assert checked_decisions((api.Commit(),), 1) == [api.Commit()]

    @pytest.mark.parametrize('returned', [None, 7, 'cc', {api.Commit()}])
    def it_rejects_a_value_that_is_not_a_sequence(self, returned: object) -> None:
        with pytest.raises(api.ReviewError, match='not a sequence of decisions'):
            checked_decisions(returned, 2)

    def it_rejects_too_few_decisions(self) -> None:
        with pytest.raises(api.ReviewError, match='1 decisions for 2 outcomes'):
            checked_decisions([api.Commit()], 2)

    def it_rejects_too_many_decisions(self) -> None:
        with pytest.raises(api.ReviewError, match='3 decisions for 2 outcomes'):
            checked_decisions([api.Commit()] * 3, 2)

    def it_rejects_an_item_that_is_not_a_decision(self) -> None:
        with pytest.raises(api.ReviewError, match="'commit', which is not a Commit or a Reject"):
            checked_decisions([api.Commit(), 'commit'], 2)

    def it_rejects_a_sequence_whose_length_does_not_match_what_it_yields(self) -> None:
        with pytest.raises(api.ReviewError, match='1 decisions for 2 outcomes'):
            checked_decisions(LyingSequence(), 2)
