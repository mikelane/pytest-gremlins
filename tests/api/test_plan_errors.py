"""A plan the run cannot honor raises ``PlanError`` with a message that names the problem."""

from __future__ import annotations

import pytest

from tests.api._driver import run_api

UNKNOWN_GREMLIN = """
def plan(inventory):
    return [api.GremlinPlan('no_such_gremlin')]
"""

DUPLICATE_GREMLIN = """
def plan(inventory):
    first = inventory.gremlins[0].gremlin_id
    return [api.GremlinPlan(first), api.GremlinPlan(first)]
"""

EMPTY_TESTS = """
def plan(inventory):
    return [api.GremlinPlan(inventory.gremlins[0].gremlin_id, tests=())]
"""

UNKNOWN_TEST = """
def plan(inventory):
    return [api.GremlinPlan(inventory.gremlins[0].gremlin_id, tests=('test_calc.py::test_missing',))]
"""

BARE_ID = """
def plan(inventory):
    return [inventory.gremlins[0].gremlin_id]
"""

EMPTY_PLAN = """
def plan(inventory):
    return []
"""

RAISING_PLAN = """
def plan(inventory):
    raise ValueError('the planner crashed')
"""

ALL_REPORT_FORMATS = '--gremlin-report=html,json,stryker,sonarqube'

PLAN_NOTICE = 'pytest-gremlins: the plan callback raised ValueError; no reports written.'


pytestmark = pytest.mark.usefixtures('utf8_child_output')


@pytest.mark.medium
class DescribePlanError:
    @pytest.mark.parametrize(
        ('plan_source', 'expected_message'),
        [
            pytest.param(UNKNOWN_GREMLIN, "'no_such_gremlin', which is not in the inventory", id='unknown-gremlin'),
            pytest.param(DUPLICATE_GREMLIN, 'more than once', id='duplicate-gremlin'),
            pytest.param(EMPTY_TESTS, 'an empty test list', id='empty-tests'),
            pytest.param(BARE_ID, 'which is not a GremlinPlan', id='not-a-gremlin-plan'),
            pytest.param(UNKNOWN_TEST, "'test_calc.py::test_missing', which was not collected", id='unknown-test'),
        ],
    )
    def it_raises_with_a_message_that_names_the_problem(
        self, pytester_with_markers: pytest.Pytester, plan_source: str, expected_message: str
    ) -> None:
        reply = run_api(pytester_with_markers, plan_source)

        assert reply.error == 'PlanError'
        assert expected_message in reply.message

    def it_runs_no_gremlin_when_the_plan_is_rejected(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers, UNKNOWN_GREMLIN)

        assert 'Gremlin 1/' not in reply.output

    def it_accepts_a_plan_that_runs_nothing(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers, EMPTY_PLAN)

        assert reply.error == ''
        assert reply.exit_code == 0
        assert len(reply.gremlin_ids) == 3
        assert reply.outcomes == ()


@pytest.mark.medium
class DescribeAPlanThatRaises:
    def it_leaves_no_report_file_on_disk(self, pytester_with_markers: pytest.Pytester) -> None:
        run_api(pytester_with_markers, RAISING_PLAN, extra_args=(ALL_REPORT_FORMATS,))

        assert list((pytester_with_markers.path / 'coverage' / 'gremlins').glob('*')) == []

    def it_prints_one_notice_and_no_empty_run_report(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers, RAISING_PLAN, extra_args=(ALL_REPORT_FORMATS,))

        assert reply.error == 'ValueError'
        assert reply.output.count(PLAN_NOTICE) == 1
        assert 'No gremlins found' not in reply.output
        assert 'report written to' not in reply.output

    def it_prints_the_notice_to_stderr_when_no_terminal_reporter_is_loaded(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        reply = run_api(pytester_with_markers, RAISING_PLAN, extra_args=('-p', 'no:terminal', ALL_REPORT_FORMATS))

        assert PLAN_NOTICE in reply.error_output
