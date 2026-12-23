"""``api.run`` drives a mutation run in-process and reports what happened to each gremlin."""

from __future__ import annotations

import multiprocessing
from typing import get_args

import pytest

from pytest_gremlins.api import Verdict
from pytest_gremlins.reporting.results import GremlinResultStatus
from tests.api._driver import run_api

pytestmark = pytest.mark.usefixtures('utf8_child_output')


@pytest.mark.small
class DescribeVerdict:
    def it_names_exactly_the_values_of_the_result_status(self) -> None:
        assert set(get_args(Verdict)) == {status.value for status in GremlinResultStatus}


@pytest.mark.medium
class DescribeRunWithoutAPlan:
    def it_reports_a_verdict_for_every_gremlin_the_inventory_lists(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        reply = run_api(pytester_with_markers)

        assert reply.gremlin_ids
        assert reply.outcome_ids == reply.gremlin_ids

    def it_reports_a_green_exit_code_and_every_collected_test_id(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers)

        assert reply.exit_code == 0
        assert reply.tests == ('test_calc.py::test_add', 'test_calc.py::test_is_adult')

    def it_zaps_the_mutated_operators_and_lets_the_untested_age_boundary_survive(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        # The sample never tests age 18, so the gremlin that turns ``>=`` into ``>`` survives.
        reply = run_api(pytester_with_markers)

        assert [outcome.verdict for outcome in reply.outcomes] == ['zapped', 'survived', 'zapped']
        assert [outcome.tests for outcome in reply.outcomes] == [
            ('test_calc.py::test_add',),
            ('test_calc.py::test_is_adult',),
            ('test_calc.py::test_is_adult',),
        ]
        assert reply.outcomes[1].killing_test is None

    def it_reports_the_failure_and_its_phase_for_each_zapped_gremlin(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        reply = run_api(pytester_with_markers)

        assert [outcome.failure for outcome in reply.outcomes] == [
            ('test_calc.py::test_add', 'call'),
            None,
            ('test_calc.py::test_is_adult', 'call'),
        ]

    def it_names_the_first_failing_test_of_each_zapped_gremlin(self, pytester_with_markers: pytest.Pytester) -> None:
        reply = run_api(pytester_with_markers)

        assert [outcome.killing_test for outcome in reply.outcomes] == [
            'test_calc.py::test_add',
            None,
            'test_calc.py::test_is_adult',
        ]


PARALLEL_ARGS = ('--gremlin-parallel', '--gremlin-workers=2')

# The interpreter's default start method, which the parallel pool uses; the first one listed is the default.
WORKERS_REIMPORT_MAIN = multiprocessing.get_all_start_methods()[0] != 'fork'


@pytest.mark.medium
class DescribeParallelRunFromAScript:
    @pytest.mark.xfail(
        WORKERS_REIMPORT_MAIN,
        strict=True,
        reason='#1295: spawn and forkserver workers re-import an unguarded main module, which calls api.run again',
    )
    def it_does_not_score_every_gremlin_error_when_the_script_has_no_main_guard(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        reply = run_api(pytester_with_markers, extra_args=PARALLEL_ARGS)

        assert 'error' not in reply.verdicts().values()

    def it_scores_real_verdicts_when_the_same_parallel_run_has_a_main_guard(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        # Control for the test above: only the missing guard differs.
        reply = run_api(pytester_with_markers, extra_args=PARALLEL_ARGS, main_guard=True)

        assert reply.outcomes
        assert 'error' not in reply.verdicts().values()
