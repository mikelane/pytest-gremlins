"""The plan callback decides which gremlins run, in what order and against which tests."""

from __future__ import annotations

import pytest

from tests.api._driver import run_api

PARALLEL_ARGS = ('--gremlin-parallel', '--gremlin-workers=2')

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
