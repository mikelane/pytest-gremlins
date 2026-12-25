"""``ApiPlugin`` turns the gremlin session into an ``Inventory`` and writes the plan back onto the session."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins import api
from pytest_gremlins._api_plugin import (
    ApiPlugin,
    _in_run_order,
    _outcome_of,
)
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    UNKNOWN_KILLING_TEST,
)
from pytest_gremlins.plugin import GremlinSession
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

ADD_TEST = 'calc_test.py::test_add'
ADULT_TEST = 'calc_test.py::test_is_adult'


def _gremlin(gremlin_id: str, *, pardoned: bool = False, pardon_reason: str | None = None) -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path=f'src/{gremlin_id}.py',
        line_number=7,
        original_node=ast.parse('a + b').body[0],
        mutated_node=ast.parse('a - b').body[0],
        operator_name='arithmetic',
        description=f'{gremlin_id}: + to -',
        pardoned=pardoned,
        pardon_reason=pardon_reason,
    )


@pytest.mark.small
class DescribeOutcomeOf:
    @pytest.mark.parametrize(
        ('internal_killing_test', 'expected'),
        [
            pytest.param(UNKNOWN_KILLING_TEST, None, id='unknown-label-becomes-none'),
            pytest.param(COLLECTION_KILLING_TEST, None, id='collection-label-becomes-none'),
            pytest.param('calc_test.py::test_add', 'calc_test.py::test_add', id='named-test-passes-through'),
            pytest.param(None, None, id='none-stays-none'),
        ],
    )
    def it_reports_a_killing_test_only_when_the_run_knows_one(
        self, internal_killing_test: str | None, expected: str | None
    ) -> None:
        result = GremlinResult(
            gremlin=_gremlin('g001'),
            status=GremlinResultStatus.ZAPPED,
            killing_test=internal_killing_test,
            selected_tests=[ADD_TEST],
        )

        assert _outcome_of(result) == api.GremlinOutcome('g001', 'zapped', expected, (ADD_TEST,))

    @pytest.mark.parametrize('phase', ['setup', 'call', 'teardown'])
    def it_reports_the_test_and_phase_of_a_recorded_failure(self, phase: api.FailurePhase) -> None:
        result = GremlinResult(
            gremlin=_gremlin('g001'),
            status=GremlinResultStatus.ZAPPED,
            killing_test=ADD_TEST,
            selected_tests=[ADD_TEST],
            failure_phase=phase,
        )

        assert _outcome_of(result).failure == api.Failure(ADD_TEST, phase)

    def it_reports_a_collection_failure_with_no_test(self) -> None:
        result = GremlinResult(
            gremlin=_gremlin('g001'),
            status=GremlinResultStatus.ZAPPED,
            killing_test=COLLECTION_KILLING_TEST,
            failure_phase='collection',
        )

        assert _outcome_of(result).failure == api.Failure(None, 'collection')

    def it_names_the_collector_of_a_collection_error_the_suite_continued_past(self) -> None:
        result = GremlinResult(
            gremlin=_gremlin('g001'),
            status=GremlinResultStatus.ZAPPED,
            killing_test='test_y.py',
            failure_phase='collection',
        )

        assert _outcome_of(result).failure == api.Failure('test_y.py', 'collection')

    def it_reports_no_failure_when_none_was_recorded(self) -> None:
        result = GremlinResult(
            gremlin=_gremlin('g001'), status=GremlinResultStatus.ZAPPED, killing_test=UNKNOWN_KILLING_TEST
        )

        assert _outcome_of(result).failure is None


@pytest.mark.small
class DescribeInRunOrder:
    def it_orders_results_as_the_session_lists_its_gremlins_not_as_they_finished(self) -> None:
        gremlins = [_gremlin('g003'), _gremlin('g001'), _gremlin('g002')]
        finished_first = [GremlinResult(gremlin, GremlinResultStatus.ZAPPED) for gremlin in reversed(gremlins)]
        session = GremlinSession(gremlins=gremlins, results=finished_first)

        ordered = _in_run_order(session.results, session.gremlins)

        assert [result.gremlin.gremlin_id for result in ordered] == ['g003', 'g001', 'g002']


def _session() -> GremlinSession:
    return GremlinSession(
        gremlins=[_gremlin('g001'), _gremlin('g002', pardoned=True, pardon_reason='equivalent: same result')],
        # The plugin keys collected tests by their own node id.
        test_node_ids={ADD_TEST: ADD_TEST, ADULT_TEST: ADULT_TEST},
        skipped_files={'src/broken.py': 'SyntaxError: invalid syntax'},
    )


def _apply(plan_entries: Sequence[api.GremlinPlan], session: GremlinSession) -> ApiPlugin:
    plugin = ApiPlugin(lambda _inventory: plan_entries, cache_namespace='')
    plugin._apply_plan(session)
    return plugin


@pytest.mark.small
class DescribeInventory:
    def it_copies_every_gremlin_field_skipped_file_and_test_id_into_the_inventory(self) -> None:
        plugin = ApiPlugin(None, cache_namespace='')

        plugin._apply_plan(_session())

        assert plugin.inventory == api.Inventory(
            gremlins=(
                api.GremlinInfo(
                    gremlin_id='g001',
                    file_path='src/g001.py',
                    line_number=7,
                    operator_name='arithmetic',
                    description='g001: + to -',
                ),
                api.GremlinInfo(
                    gremlin_id='g002',
                    file_path='src/g002.py',
                    line_number=7,
                    operator_name='arithmetic',
                    description='g002: + to -',
                    pardoned=True,
                    pardon_reason='equivalent: same result',
                ),
            ),
            skipped_files=(api.SkippedFile('src/broken.py', 'SyntaxError: invalid syntax'),),
            tests=(ADD_TEST, ADULT_TEST),
        )

    def it_sets_the_cache_namespace_when_there_is_no_plan(self) -> None:
        session = _session()

        ApiPlugin(None, cache_namespace='review-a')._apply_plan(session)

        assert session.cache_key_namespace == 'review-a'

    def it_leaves_every_gremlin_in_place_when_there_is_no_plan(self) -> None:
        session = _session()

        ApiPlugin(None, cache_namespace='')._apply_plan(session)

        assert [gremlin.gremlin_id for gremlin in session.gremlins] == ['g001', 'g002']


@pytest.mark.small
class DescribeAppliedPlan:
    def it_orders_the_session_gremlins_as_the_plan_lists_them(self) -> None:
        session = _session()

        _apply([api.GremlinPlan('g002'), api.GremlinPlan('g001')], session)

        assert [gremlin.gremlin_id for gremlin in session.gremlins] == ['g002', 'g001']

    def it_records_only_the_entries_that_name_their_tests_as_explicit_selections(self) -> None:
        session = _session()

        _apply([api.GremlinPlan('g001', tests=(ADULT_TEST, ADD_TEST)), api.GremlinPlan('g002')], session)

        assert session.explicit_selections == {'g001': (ADULT_TEST, ADD_TEST)}

    @pytest.mark.parametrize(
        ('entries', 'skipped'),
        [
            pytest.param(
                [api.GremlinPlan('g001', tests=(ADD_TEST,)), api.GremlinPlan('g002', tests=(ADULT_TEST,))],
                True,
                id='every-entry-names-tests',
            ),
            pytest.param(
                [api.GremlinPlan('g001', tests=(ADD_TEST,)), api.GremlinPlan('g002')],
                False,
                id='one-entry-leaves-tests-open',
            ),
            pytest.param([api.GremlinPlan('g001'), api.GremlinPlan('g002')], False, id='no-entry-names-tests'),
        ],
    )
    def it_skips_the_pre_scan_only_when_every_entry_names_its_tests(
        self, entries: list[api.GremlinPlan], skipped: bool
    ) -> None:
        session = _session()

        _apply(entries, session)

        assert session.skip_coverage_prescan is skipped


@pytest.mark.small
class DescribeFailingPlan:
    def it_runs_no_gremlin_when_the_plan_callback_raises(self) -> None:
        session = _session()

        def plan(_inventory: api.Inventory) -> list[api.GremlinPlan]:
            raise RuntimeError('the plan broke')

        ApiPlugin(plan, cache_namespace='')._apply_plan(session)

        assert session.gremlins == []

    def it_re_raises_the_plan_callback_exception_after_the_run(self) -> None:
        failure = RuntimeError('the plan broke')

        def plan(_inventory: api.Inventory) -> list[api.GremlinPlan]:
            raise failure

        plugin = ApiPlugin(plan, cache_namespace='')
        plugin._apply_plan(_session())

        with pytest.raises(RuntimeError) as raised:
            plugin.raise_callback_failure()
        assert raised.value is failure

    def it_runs_no_gremlin_when_the_plan_is_rejected(self) -> None:
        session = _session()

        plugin = _apply([api.GremlinPlan('no_such_gremlin')], session)

        assert session.gremlins == []
        with pytest.raises(api.PlanError, match="'no_such_gremlin', which is not in the inventory"):
            plugin.raise_callback_failure()

    @pytest.mark.parametrize(
        ('returned', 'expected_message'),
        [
            pytest.param(None, 'the plan callback returned None', id='none'),
            pytest.param(7, 'the plan callback returned 7', id='not-iterable'),
        ],
    )
    def it_raises_plan_error_naming_what_a_non_iterable_plan_returned(
        self, returned: Sequence[api.GremlinPlan], expected_message: str
    ) -> None:
        # The parameters break the annotated contract on purpose: a caller's plan is not type-checked at run time.
        session = _session()

        plugin = ApiPlugin(lambda _inventory: returned, cache_namespace='')
        plugin._apply_plan(session)

        assert session.gremlins == []
        with pytest.raises(api.PlanError, match=expected_message):
            plugin.raise_callback_failure()

    def it_raises_nothing_after_an_accepted_plan(self) -> None:
        session = _session()
        plugin = _apply([api.GremlinPlan('g001')], session)

        plugin.raise_callback_failure()  # raising here fails the test

        assert [gremlin.gremlin_id for gremlin in session.gremlins] == ['g001']
