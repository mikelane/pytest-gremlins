"""The plan callback decides which gremlins run, in what order and against which tests."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from pytest_gremlins import api
from pytest_gremlins._api_plugin import checked_decisions
from pytest_gremlins._typing_compat import override
from tests.api._driver import (
    run_api,
    unvalidated_reason,
)

PARALLEL_ARGS = ('--gremlin-parallel', '--gremlin-workers=2')
BATCH_ARGS = ('--gremlin-batch', '--gremlin-workers=2')

REVERSED_PLAN = """
def plan(inventory):
    return [api.GremlinPlan(gremlin.gremlin_id) for gremlin in reversed(inventory.gremlins)]
"""

FIRST_GREMLIN_ONLY = """
def plan(inventory):
    return [api.GremlinPlan(inventory.gremlins[0].gremlin_id)]
"""

EXPLICIT_TESTS_PLAN = """
def plan(inventory):
    return [api.GremlinPlan(gremlin.gremlin_id, tests=({test!r},)) for gremlin in inventory.gremlins]
"""

# The third gremlin sits on is_adult's line. The plan gives it test_add alone, which never runs that line, so it must
# survive. The other two keep coverage-guided selection, which brings test_is_adult into the same batch.
THIRD_ON_ADD_TEST_ONLY_PLAN = """
def plan(inventory):
    first, second, third = inventory.gremlins
    return [
        api.GremlinPlan(first.gremlin_id),
        api.GremlinPlan(second.gremlin_id),
        api.GremlinPlan(third.gremlin_id, tests=('test_calc.py::test_add',)),
    ]
"""

# Marks the pre-scan with a file, so a test can tell whether it ran.
PRESCAN_MARKER = """
import pytest_gremlins.plugin as gremlin_plugin

_original_collect_coverage = gremlin_plugin._collect_coverage


def _marking_collect_coverage(*args, **kwargs):
    open('prescan.ran', 'w').close()
    return _original_collect_coverage(*args, **kwargs)


gremlin_plugin._collect_coverage = _marking_collect_coverage
"""


pytestmark = pytest.mark.usefixtures('utf8_child_output')


@pytest.mark.medium
class DescribePlanOrder:
    def it_runs_the_gremlins_in_the_order_the_plan_lists_them(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers, REVERSED_PLAN)

        assert reply.gremlin_ids
        assert reply.outcome_ids == tuple(reversed(reply.gremlin_ids))

    def it_reports_outcomes_in_plan_order_with_gremlin_parallel(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers, REVERSED_PLAN, extra_args=PARALLEL_ARGS, main_guard=True)

        assert reply.gremlin_ids
        assert reply.outcome_ids == tuple(reversed(reply.gremlin_ids))

    def it_leaves_out_a_gremlin_the_plan_does_not_name(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers, FIRST_GREMLIN_ONLY)

        assert len(reply.gremlin_ids) > 1
        assert reply.outcome_ids == reply.gremlin_ids[:1]


@pytest.mark.medium
class DescribeExplicitTests:
    def it_runs_a_gremlin_against_exactly_the_tests_the_plan_names(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        test = 'test_calc.py::test_is_adult'

        reply = run_api(pytester_with_markers, EXPLICIT_TESTS_PLAN.format(test=test))

        assert reply.outcomes
        assert {outcome.tests for outcome in reply.outcomes} == {(test,)}

    def it_skips_the_coverage_pre_scan_when_every_entry_names_its_tests(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        run_api(pytester_with_markers, PRESCAN_MARKER + EXPLICIT_TESTS_PLAN.format(test='test_calc.py::test_add'))

        assert not (pytester_with_markers.path / 'prescan.ran').exists()

    def it_still_runs_the_coverage_pre_scan_when_an_entry_leaves_its_tests_open(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        run_api(pytester_with_markers, PRESCAN_MARKER + FIRST_GREMLIN_ONLY)

        assert (pytester_with_markers.path / 'prescan.ran').exists()

    def it_runs_an_explicit_entry_against_only_its_own_tests_with_gremlin_batch(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        reply = run_api(pytester_with_markers, THIRD_ON_ADD_TEST_ONLY_PLAN, extra_args=BATCH_ARGS, main_guard=True)

        third = reply.outcomes[2]
        assert third.tests == ('test_calc.py::test_add',)
        assert third.verdict == 'survived'

    def it_lets_the_same_entry_survive_without_batching(self, pytester_with_markers: pytest.Pytester) -> None:
        # Control for the test above: the same plan under --gremlin-parallel honors the selection.
        reply = run_api(pytester_with_markers, THIRD_ON_ADD_TEST_ONLY_PLAN, extra_args=PARALLEL_ARGS, main_guard=True)

        assert reply.outcomes[2].verdict == 'survived'


@pytest.mark.medium
class DescribeExplainWithAnAllExplicitPlan:
    def it_says_the_covering_set_is_unknown_instead_of_reporting_no_drift(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        # The second gremlin is on is_adult's line; test_add never runs it, so the selection does drift.
        explained = run_api(pytester_with_markers, 'def plan(inventory):\n    return []\n').gremlin_ids[1]
        explicit_plan = EXPLICIT_TESTS_PLAN.format(test='test_calc.py::test_add')

        reply = run_api(pytester_with_markers, explicit_plan, extra_args=(f'--gremlin-explain={explained}',))

        assert 'no drift' not in reply.output
        assert 'Covering set: unknown' in reply.output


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


class HugeLazySequence(Sequence[api.Decision]):
    """Claims a billion decisions and counts how many items were read from it."""

    def __init__(self) -> None:
        self.reads = 0

    @override
    def __len__(self) -> int:
        return 10**9

    @override
    def __getitem__(self, index):  # noqa: ANN001, ANN204
        self.reads += 1
        if self.reads > 100:
            raise AssertionError('checked_decisions read a sequence whose length already mismatched')
        return api.Commit()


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

    def it_rejects_a_sequence_of_the_wrong_length_without_reading_its_items(self) -> None:
        returned = HugeLazySequence()

        with pytest.raises(api.ReviewError, match='1000000000 decisions for 2 outcomes'):
            checked_decisions(returned, 2)

        assert returned.reads == 0

    @pytest.mark.parametrize('reason', [None, 42, ValueError('boom')])
    def it_rejects_a_reject_whose_reason_is_not_a_string(self, reason: object) -> None:
        with pytest.raises(api.ReviewError, match=r'decision 1 whose reason .* is not a string'):
            checked_decisions([api.Commit(), api.Reject(unvalidated_reason(reason))], 2)

    def it_shortens_a_huge_value_it_names_in_the_message(self) -> None:
        with pytest.raises(api.ReviewError) as raised:
            checked_decisions(set(range(5000)), 2)

        assert len(str(raised.value)) < 200

    def it_shortens_a_huge_item_it_names_in_the_message(self) -> None:
        with pytest.raises(api.ReviewError) as raised:
            checked_decisions(['x' * 5000], 1)

        assert len(str(raised.value)) < 200
