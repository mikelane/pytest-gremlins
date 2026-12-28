"""``--gremlin-batch`` shares one test command only among gremlins that may run against the same tests."""

from __future__ import annotations

import ast

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import (
    GremlinSession,
    _batch_groups,
)

ADD_TEST = 'test_calc.py::test_add'
ADULT_TEST = 'test_calc.py::test_is_adult'


def _gremlin(gremlin_id: str) -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='calc.py',
        line_number=2,
        original_node=ast.parse('a + b').body[0],
        mutated_node=ast.parse('a - b').body[0],
        operator_name='arithmetic',
        description=f'{gremlin_id}: + to -',
    )


def _group_ids(groups: list[list[Gremlin]]) -> list[list[str]]:
    return [[gremlin.gremlin_id for gremlin in group] for group in groups]


@pytest.mark.small
class DescribeBatchGroups:
    def it_keeps_every_gremlin_of_a_command_line_run_in_one_group(self) -> None:
        gremlins = [_gremlin('g001'), _gremlin('g002')]
        gremlin_tests = {'g001': [ADD_TEST], 'g002': [ADULT_TEST]}

        groups = _batch_groups(gremlins, gremlin_tests, GremlinSession())

        assert _group_ids(groups) == [['g001', 'g002']]

    def it_puts_a_gremlin_with_named_tests_in_a_group_of_its_own(self) -> None:
        gremlins = [_gremlin('g001'), _gremlin('g002'), _gremlin('g003')]
        gremlin_tests = {'g001': [ADD_TEST], 'g002': [ADULT_TEST], 'g003': [ADD_TEST]}
        session = GremlinSession(explicit_selections={'g003': (ADD_TEST,)})

        groups = _batch_groups(gremlins, gremlin_tests, session)

        assert _group_ids(groups) == [['g001', 'g002'], ['g003']]

    def it_groups_gremlins_given_the_same_tests_in_the_same_order(self) -> None:
        gremlins = [_gremlin('g001'), _gremlin('g002'), _gremlin('g003')]
        gremlin_tests = {'g001': [ADD_TEST, ADULT_TEST], 'g002': [ADULT_TEST, ADD_TEST], 'g003': [ADD_TEST, ADULT_TEST]}
        session = GremlinSession(
            explicit_selections={
                'g001': (ADD_TEST, ADULT_TEST),
                'g002': (ADULT_TEST, ADD_TEST),
                'g003': (ADD_TEST, ADULT_TEST),
            }
        )

        groups = _batch_groups(gremlins, gremlin_tests, session)

        assert _group_ids(groups) == [['g001', 'g003'], ['g002']]

    def it_returns_no_group_when_there_is_nothing_to_run(self) -> None:
        assert _batch_groups([], {}, GremlinSession()) == []
