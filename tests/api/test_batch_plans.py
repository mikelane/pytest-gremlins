"""``api.run`` with ``--gremlin-batch``: how plan entries are grouped, ordered and cached."""

from __future__ import annotations

import pytest

from tests.api._driver import run_api

pytestmark = pytest.mark.usefixtures('utf8_child_output')

BATCH_ARGS = ('--gremlin-batch', '--gremlin-workers=4')
CACHE_BATCH_ARGS = ('--gremlin-cache', *BATCH_ARGS)

# Each gremlin gets its own selection: the first two test_add, the rest test_is_adult, in alternating order.
DISTINCT_SELECTIONS_PLAN = """
def plan(inventory):
    choices = [('test_calc.py::test_add',), ('test_calc.py::test_is_adult',),
               ('test_calc.py::test_is_adult', 'test_calc.py::test_add'),
               ('test_calc.py::test_add', 'test_calc.py::test_is_adult')]
    return [api.GremlinPlan(g.gremlin_id, tests=choices[i % 4]) for i, g in enumerate(inventory.gremlins)]
"""

MIXED_REVERSED_PLAN = """
def plan(inventory):
    gremlins = list(reversed(inventory.gremlins))
    return [
        api.GremlinPlan(g.gremlin_id, tests=('test_calc.py::test_add',)) if i % 2 else api.GremlinPlan(g.gremlin_id)
        for i, g in enumerate(gremlins)
    ]
"""


@pytest.mark.medium
class DescribeBatchWithManyNamedSelections:
    def it_runs_the_batch_as_one_execution_when_every_entry_names_different_tests(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        reply = run_api(pytester_with_markers, DISTINCT_SELECTIONS_PLAN, extra_args=BATCH_ARGS, main_guard=True)

        assert reply.outcome_ids == reply.gremlin_ids
        assert reply.output.count('Starting batch execution') == 1

    def it_reaches_the_verdicts_of_an_unbatched_run_when_every_entry_names_different_tests(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        batched = run_api(pytester_with_markers, DISTINCT_SELECTIONS_PLAN, extra_args=BATCH_ARGS, main_guard=True)
        unbatched = run_api(pytester_with_markers, DISTINCT_SELECTIONS_PLAN, main_guard=True)

        assert batched.verdicts() == unbatched.verdicts()


@pytest.mark.medium
class DescribeMixedPlanUnderBatch:
    def it_reports_outcomes_in_plan_order(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers, MIXED_REVERSED_PLAN, extra_args=BATCH_ARGS, main_guard=True)

        assert reply.outcome_ids == tuple(reversed(reply.gremlin_ids))

    def it_returns_the_same_outcomes_on_a_warm_cache(self, pytester_with_markers: pytest.Pytester) -> None:
        first = run_api(pytester_with_markers, MIXED_REVERSED_PLAN, extra_args=CACHE_BATCH_ARGS, main_guard=True)
        second = run_api(pytester_with_markers, MIXED_REVERSED_PLAN, extra_args=CACHE_BATCH_ARGS, main_guard=True)

        assert second.outcomes == first.outcomes
