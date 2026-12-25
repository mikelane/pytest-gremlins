"""API selections cache under a key of their own, so verdicts reached under one selection or namespace stay apart."""

from __future__ import annotations

import ast
import re

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import (
    REVIEWED_NAMESPACE_PART,
    GremlinSession,
    _api_cache_key_suffix,
)
from tests.api._driver import (
    NO_PLAN,
    Reply,
    run_api,
)

CACHE_ARGS = ('--gremlin-cache',)

ADD_TEST_PLAN = """
def plan(inventory):
    return [api.GremlinPlan(gremlin.gremlin_id, tests=('test_calc.py::test_add',)) for gremlin in inventory.gremlins]
"""

BOTH_TESTS_PLAN = """
def plan(inventory):
    tests = ('test_calc.py::test_add', 'test_calc.py::test_is_adult')
    return [api.GremlinPlan(gremlin.gremlin_id, tests=tests) for gremlin in inventory.gremlins]
"""

BOTH_TESTS_REVERSED_PLAN = """
def plan(inventory):
    tests = ('test_calc.py::test_is_adult', 'test_calc.py::test_add')
    return [api.GremlinPlan(gremlin.gremlin_id, tests=tests) for gremlin in inventory.gremlins]
"""


def _cache_hits(reply: Reply) -> int:
    match = re.search(r'Cache: (\d+) hits', reply.output)
    assert match is not None, reply.output
    return int(match.group(1))


pytestmark = pytest.mark.usefixtures('utf8_child_output')


@pytest.mark.medium
class DescribeCacheNamespace:
    def it_reuses_verdicts_for_the_same_selection_and_namespace(self, pytester_with_markers: pytest.Pytester) -> None:
        run_api(pytester_with_markers, ADD_TEST_PLAN, namespace='review-a', extra_args=CACHE_ARGS)

        second = run_api(pytester_with_markers, ADD_TEST_PLAN, namespace='review-a', extra_args=CACHE_ARGS)

        assert _cache_hits(second) == len(second.outcomes) > 0

    def it_does_not_reuse_verdicts_across_namespaces(self, pytester_with_markers: pytest.Pytester) -> None:
        run_api(pytester_with_markers, ADD_TEST_PLAN, namespace='review-a', extra_args=CACHE_ARGS)

        other_namespace = run_api(pytester_with_markers, ADD_TEST_PLAN, namespace='review-b', extra_args=CACHE_ARGS)

        assert _cache_hits(other_namespace) == 0

    def it_does_not_reuse_verdicts_reached_with_the_same_tests_in_another_order(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        run_api(pytester_with_markers, BOTH_TESTS_PLAN, extra_args=CACHE_ARGS)

        other_selection = run_api(pytester_with_markers, BOTH_TESTS_REVERSED_PLAN, extra_args=CACHE_ARGS)

        assert _cache_hits(other_selection) == 0


@pytest.mark.medium
class DescribeOutcomeTestsOnACacheHit:
    @pytest.mark.parametrize(
        ('plan_source', 'extra_args'),
        [
            pytest.param(ADD_TEST_PLAN, CACHE_ARGS, id='named-tests'),
            pytest.param(NO_PLAN, CACHE_ARGS, id='coverage-guided'),
            pytest.param(ADD_TEST_PLAN, (*CACHE_ARGS, '--gremlin-parallel', '--gremlin-workers=2'), id='parallel'),
        ],
    )
    def it_reports_the_same_tests_for_a_cached_outcome_as_for_the_run_that_cached_it(
        self, pytester_with_markers: pytest.Pytester, plan_source: str, extra_args: tuple[str, ...]
    ) -> None:
        first = run_api(pytester_with_markers, plan_source, extra_args=extra_args, main_guard=True)

        second = run_api(pytester_with_markers, plan_source, extra_args=extra_args, main_guard=True)

        assert _cache_hits(second) == len(second.outcomes) > 0
        assert [outcome.tests for outcome in second.outcomes] == [outcome.tests for outcome in first.outcomes]


@pytest.mark.small
class DescribeApiCacheKeySuffix:
    GREMLIN = Gremlin(
        gremlin_id='calc_1a2b_g001',
        file_path='calc.py',
        line_number=3,
        original_node=ast.parse('1 + 1').body[0],
        mutated_node=ast.parse('1 - 1').body[0],
        operator_name='arithmetic',
        description='+ to -',
    )

    def it_is_empty_for_a_command_line_run(self) -> None:
        assert _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_a'], GremlinSession()) == ''

    def it_is_empty_when_the_plan_named_tests_only_for_another_gremlin(self) -> None:
        session = GremlinSession(explicit_selections={'calc_1a2b_g002': ('calc.py::test_a',)})

        assert _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_a'], session) == ''

    def it_holds_only_the_namespace_digest_when_the_plan_left_the_tests_open(self) -> None:
        session = GremlinSession(cache_key_namespace='review-a')

        suffix = _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_a'], session)

        assert re.fullmatch(r'ns=[0-9a-f]+', suffix)

    def it_digests_the_ordered_selection_when_the_plan_named_the_tests(self) -> None:
        session = GremlinSession(explicit_selections={'calc_1a2b_g001': ('calc.py::test_a', 'calc.py::test_b')})

        forward = _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_a', 'calc.py::test_b'], session)
        backward = _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_b', 'calc.py::test_a'], session)

        assert forward.startswith('sel=')
        assert forward != backward

    def it_adds_the_namespace_digest_after_the_selection(self) -> None:
        session = GremlinSession(explicit_selections={'calc_1a2b_g001': ('calc.py::test_a',)}, cache_key_namespace='x')

        suffix = _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_a'], session)

        assert re.fullmatch(r'sel=[0-9a-f]+:ns=[0-9a-f]+', suffix)

    def it_uses_the_reserved_reviewed_part_when_a_review_runs_without_a_namespace(self) -> None:
        session = GremlinSession(reviewed_run=True)

        suffix = _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_a'], session)

        assert suffix == f'ns={REVIEWED_NAMESPACE_PART}'

    def it_keeps_the_callers_namespace_when_a_review_runs_with_one(self) -> None:
        reviewed = GremlinSession(reviewed_run=True, cache_key_namespace='review-a')
        unreviewed = GremlinSession(cache_key_namespace='review-a')

        reviewed_suffix = _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_a'], reviewed)

        assert reviewed_suffix == _api_cache_key_suffix(self.GREMLIN, ['calc.py::test_a'], unreviewed)
