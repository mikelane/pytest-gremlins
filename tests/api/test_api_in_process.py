"""The api plumbing, exercised in this process so the coverage report sees it.

The sibling tests run ``api.run`` in a child interpreter, which proves the whole path but leaves the plugin's own
branches invisible to coverage. These tests drive the same branches directly.
"""

from __future__ import annotations

import ast
from unittest.mock import patch

import pytest

from pytest_gremlins import (
    _api_plugin,
    api,
    plugin,
)
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import GremlinSession
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)


def _gremlin(gremlin_id: str) -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='calc.py',
        line_number=2,
        original_node=ast.parse('a + b', mode='eval').body,
        mutated_node=ast.parse('a - b', mode='eval').body,
        operator_name='arithmetic',
        description='+ to -',
    )


def _session() -> GremlinSession:
    return GremlinSession(
        enabled=True,
        gremlins=[_gremlin('g001'), _gremlin('g002')],
        test_node_ids={'test_calc.py::test_add': 'test_calc.py::test_add'},
    )


@pytest.mark.small
class DescribeValidatedPlanEntries:
    def it_rejects_an_entry_that_is_not_a_gremlin_plan(self) -> None:
        with pytest.raises(api.PlanError, match='which is not a GremlinPlan'):
            _api_plugin._validated_plan_entries(['g001'], _session())

    def it_rejects_a_gremlin_that_is_not_in_the_inventory(self) -> None:
        with pytest.raises(api.PlanError, match="'g999', which is not in the inventory"):
            _api_plugin._validated_plan_entries([api.GremlinPlan('g999')], _session())

    def it_rejects_a_gremlin_named_twice(self) -> None:
        with pytest.raises(api.PlanError, match="'g001' more than once"):
            _api_plugin._validated_plan_entries([api.GremlinPlan('g001'), api.GremlinPlan('g001')], _session())

    def it_rejects_an_empty_test_list(self) -> None:
        with pytest.raises(api.PlanError, match='an empty test list'):
            _api_plugin._validated_plan_entries([api.GremlinPlan('g001', tests=())], _session())

    def it_rejects_a_test_that_was_not_collected(self) -> None:
        with pytest.raises(api.PlanError, match=r'test_calc\.py::test_missing.*was not collected'):
            _api_plugin._validated_plan_entries(
                [api.GremlinPlan('g001', tests=('test_calc.py::test_missing',))], _session()
            )

    def it_accepts_entries_in_the_order_given(self) -> None:
        entries = [api.GremlinPlan('g002'), api.GremlinPlan('g001', tests=('test_calc.py::test_add',))]

        accepted = _api_plugin._validated_plan_entries(entries, _session())

        assert accepted == tuple(entries)


@pytest.mark.small
class DescribeEntriesOf:
    def it_names_a_value_that_is_not_a_sequence(self) -> None:
        with pytest.raises(api.PlanError, match='returned 42, which is not a sequence'):
            _api_plugin._entries_of(42)


@pytest.mark.small
class DescribeApplyPlan:
    def it_selects_the_planned_gremlins_in_plan_order_and_skips_the_pre_scan_when_all_name_tests(self) -> None:
        gremlin_session = _session()
        plugin_under_test = _api_plugin.ApiPlugin(
            lambda _inventory: [api.GremlinPlan('g002', tests=('test_calc.py::test_add',))], 'ns'
        )

        plugin_under_test._apply_plan(gremlin_session)

        assert [gremlin.gremlin_id for gremlin in gremlin_session.gremlins] == ['g002']
        assert gremlin_session.explicit_selections == {'g002': ('test_calc.py::test_add',)}
        assert gremlin_session.skip_coverage_prescan is True

    def it_keeps_the_failure_and_runs_nothing_when_the_plan_raises(self) -> None:
        gremlin_session = _session()

        def failing_plan(_inventory: api.Inventory) -> list[api.GremlinPlan]:
            raise ValueError('plan blew up')

        plugin_under_test = _api_plugin.ApiPlugin(failing_plan, 'ns')

        plugin_under_test._apply_plan(gremlin_session)

        assert gremlin_session.gremlins == []
        with pytest.raises(ValueError, match='plan blew up'):
            plugin_under_test.raise_callback_failure()

    def it_raises_nothing_when_the_plan_did_not_fail(self) -> None:
        _api_plugin.ApiPlugin(None, 'ns').raise_callback_failure()


@pytest.mark.medium
class DescribeSessionHooks:
    def it_hands_the_plugin_callback_to_the_gremlin_session_at_session_start(self, pytester: pytest.Pytester) -> None:
        config = pytester.parseconfig()
        gremlin_session = GremlinSession(enabled=True)
        plugin._install_session(config, gremlin_session)
        session = pytest.Session.from_config(config)
        plugin_under_test = _api_plugin.ApiPlugin(None, 'ns')

        plugin_under_test.pytest_sessionstart(session)

        assert gremlin_session.selection_hook == plugin_under_test._apply_plan

    def it_collects_outcomes_in_gremlin_order_at_session_finish(self, pytester: pytest.Pytester) -> None:
        config = pytester.parseconfig()
        gremlin_session = _session()
        gremlin_session.results = [
            GremlinResult(
                gremlin=gremlin_session.gremlins[1],
                status=GremlinResultStatus.SURVIVED,
                killing_test=None,
                selected_tests=['test_calc.py::test_add'],
            ),
            GremlinResult(
                gremlin=gremlin_session.gremlins[0],
                status=GremlinResultStatus.ZAPPED,
                killing_test='<collection>',
                selected_tests=[],
            ),
        ]
        plugin._install_session(config, gremlin_session)
        session = pytest.Session.from_config(config)
        plugin_under_test = _api_plugin.ApiPlugin(None, 'ns')

        finishing = plugin_under_test.pytest_sessionfinish(session)
        next(finishing)
        with pytest.raises(StopIteration):
            next(finishing)

        assert [outcome.gremlin_id for outcome in plugin_under_test.outcomes] == ['g001', 'g002']
        assert plugin_under_test.outcomes[0].killing_test is None

    def it_collects_no_outcomes_when_the_run_never_installed_a_gremlin_session(self, pytester: pytest.Pytester) -> None:
        session = pytest.Session.from_config(pytester.parseconfig())
        plugin_under_test = _api_plugin.ApiPlugin(None, 'ns')

        finishing = plugin_under_test.pytest_sessionfinish(session)
        next(finishing)
        with pytest.raises(StopIteration):
            next(finishing)

        assert plugin_under_test.outcomes == ()

    def it_runs_the_selection_hook_before_deciding_there_is_nothing_to_run(self, pytester: pytest.Pytester) -> None:
        config = pytester.parseconfig()
        gremlin_session = _session()
        hook_calls: list[GremlinSession] = []

        def selecting_nothing(received: GremlinSession) -> None:
            hook_calls.append(received)
            received.gremlins.clear()

        gremlin_session.selection_hook = selecting_nothing
        plugin._install_session(config, gremlin_session)
        session = pytest.Session.from_config(config)

        plugin._run_gremlins_after_baseline(session, 0)

        assert hook_calls == [gremlin_session]


@pytest.mark.medium
class DescribeRun:
    def it_returns_the_exit_code_with_no_inventory_when_pytest_stops_early(self) -> None:
        result = api.run(['--version', '-p', 'no:cacheprovider'])

        assert (result.exit_code, result.inventory, result.outcomes) == (0, None, ())

    def it_re_raises_what_the_plan_raised_after_the_run_ends(self) -> None:
        failure = RuntimeError('plan blew up')

        with (
            patch.object(_api_plugin.ApiPlugin, 'raise_callback_failure', side_effect=failure),
            pytest.raises(RuntimeError, match='plan blew up'),
        ):
            api.run(['--version', '-p', 'no:cacheprovider'])
