"""Under ``--gremlin-batch`` each group keeps its own test command and confirms its kills against its tests (#1296)."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.control_run import ControlRunOutcome
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel.exit_codes import COLLECTION_KILLING_TEST
from pytest_gremlins.plugin import (
    GremlinSession,
    _batch_commands,
    _batch_start_line,
    _BatchCommand,
    _confirm_batch_results,
)
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

ADD_TEST = 'test_calc.py::test_add'
ADULT_TEST = 'test_calc.py::test_is_adult'
BASE_COMMAND = ['python', '-m', 'pytest']
LOADS = ControlRunOutcome(loads_cleanly=True, output='', seconds=0.1)
FAILS_TO_LOAD = ControlRunOutcome(loads_cleanly=False, output='ImportError: nope', seconds=0.1)
UNMUTATED_OUTCOMES: dict[tuple[str, ...], ControlRunOutcome] = {(ADD_TEST,): LOADS, (ADULT_TEST,): FAILS_TO_LOAD}


def _gremlin(gremlin_id: str) -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='calc.py',
        line_number=2,
        original_node=ast.parse('a + b', mode='eval').body,
        mutated_node=ast.parse('a - b', mode='eval').body,
        operator_name='arithmetic',
        description=f'{gremlin_id}: + to -',
    )


def _session(instrumented_dir: Path | None = None) -> GremlinSession:
    return GremlinSession(
        enabled=True, instrumented_dir=instrumented_dir, test_node_ids={ADD_TEST: ADD_TEST, ADULT_TEST: ADULT_TEST}
    )


def _collection_kill(gremlin: Gremlin) -> GremlinResult:
    return GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED, killing_test=COLLECTION_KILLING_TEST)


@pytest.fixture
def collected_selections(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, ...]]:
    """Record each selection collected without a mutant; the add test loads and the adult test does not."""
    selections: list[tuple[str, ...]] = []

    def record_unmutated_collection(
        gremlin_session: GremlinSession,  # noqa: ARG001
        rootdir: Path,  # noqa: ARG001
        node_ids: Sequence[str],
    ) -> ControlRunOutcome:
        selections.append(tuple(node_ids))
        return UNMUTATED_OUTCOMES[tuple(node_ids)]

    monkeypatch.setattr('pytest_gremlins.verdicts._collect_unmutated', record_unmutated_collection)
    return selections


@pytest.mark.small
class DescribeBatchCommands:
    def it_gives_each_group_the_union_of_its_own_selections(self) -> None:
        g001, g002, g003 = _gremlin('g001'), _gremlin('g002'), _gremlin('g003')
        gremlin_tests = {'g001': [ADD_TEST], 'g002': [ADULT_TEST, ADD_TEST], 'g003': [ADULT_TEST]}

        commands, failures = _batch_commands([[g001, g002], [g003]], gremlin_tests, BASE_COMMAND, _session())

        assert [command.node_ids for command in commands] == [[ADD_TEST, ADULT_TEST], [ADULT_TEST]]
        assert [command.test_command for command in commands] == [
            [*BASE_COMMAND, ADD_TEST, ADULT_TEST],
            [*BASE_COMMAND, ADULT_TEST],
        ]
        assert failures == []

    def it_keeps_the_gremlins_of_each_group_together(self) -> None:
        g001, g002 = _gremlin('g001'), _gremlin('g002')

        commands, _ = _batch_commands([[g001], [g002]], {'g001': [ADD_TEST], 'g002': [ADD_TEST]}, [], _session())

        assert [command.gremlins for command in commands] == [[g001], [g002]]


@pytest.mark.medium
class DescribeGroupsWhoseNodeIdsFileCannotBeWritten:
    def it_reports_every_gremlin_of_the_group_as_a_launch_error(self, tmp_path: Path) -> None:
        g001, g002 = _gremlin('g001'), _gremlin('g002')
        session = _session(instrumented_dir=tmp_path / 'missing')

        commands, failures = _batch_commands([[g001, g002]], {'g001': [ADD_TEST], 'g002': [ADULT_TEST]}, [], session)

        assert commands == []
        assert [(failure.gremlin, failure.status) for failure in failures] == [
            (g001, GremlinResultStatus.ERROR),
            (g002, GremlinResultStatus.ERROR),
        ]
        assert [failure.selected_tests for failure in failures] == [[ADD_TEST], [ADULT_TEST]]


@pytest.mark.small
class DescribeBatchStartLine:
    def it_counts_25_gremlins_in_batches_of_10_as_3_batches(self) -> None:
        group = [_gremlin(f'g{index:03}') for index in range(25)]

        line = _batch_start_line([group], batch_size=10)

        assert line == '\npytest-gremlins: Starting batch execution (25 gremlins, 3 batches of 10)'

    def it_counts_the_batches_of_every_group(self) -> None:
        groups = [[_gremlin('g001'), _gremlin('g002'), _gremlin('g003')], [_gremlin('g004')]]

        line = _batch_start_line(groups, batch_size=2)

        assert line == '\npytest-gremlins: Starting batch execution (4 gremlins, 3 batches of 2)'


@pytest.mark.medium
class DescribeConfirmingBatchResults:
    def it_confirms_each_collection_kill_against_its_own_group_selection(
        self, tmp_path: Path, collected_selections: list[tuple[str, ...]]
    ) -> None:
        g001, g002 = _gremlin('g001'), _gremlin('g002')
        commands = [_BatchCommand([g001], ['add'], [ADD_TEST]), _BatchCommand([g002], ['adult'], [ADULT_TEST])]

        _confirm_batch_results([_collection_kill(g001), _collection_kill(g002)], set(), commands, _session(), tmp_path)

        assert sorted(collected_selections) == [(ADD_TEST,), (ADULT_TEST,)]

    def it_keeps_a_kill_whose_selection_loads_and_errors_one_whose_selection_does_not(
        self, tmp_path: Path, collected_selections: list[tuple[str, ...]]
    ) -> None:
        g001, g002 = _gremlin('g001'), _gremlin('g002')
        commands = [_BatchCommand([g001], ['add'], [ADD_TEST]), _BatchCommand([g002], ['adult'], [ADULT_TEST])]

        results = _confirm_batch_results(
            [_collection_kill(g002), _collection_kill(g001)], set(), commands, _session(), tmp_path
        )

        assert [(result.gremlin.gremlin_id, result.status) for result in results] == [
            ('g002', GremlinResultStatus.ERROR),
            ('g001', GremlinResultStatus.ZAPPED),
        ]
        assert sorted(collected_selections) == [(ADD_TEST,), (ADULT_TEST,)]
