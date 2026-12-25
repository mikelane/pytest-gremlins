"""Killer-first plan (#1109 spike, experiment 7): which gremlins try their last killer first, and the run's counters."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.parallel.killer_first_plan import (
    KillerFirstCounters,
    approved_killers,
    control_groups,
    killer_first_candidates,
    killer_first_enabled,
)

if TYPE_CHECKING:
    from pytest_gremlins.parallel.killer_first import ControlOutcome

IDENTITIES = {'g1': 'id-1', 'g2': 'id-2', 'g3': 'id-3', 'g4': 'id-4'}


@pytest.mark.small
class DescribeKillerFirstCandidates:
    def it_offers_a_gremlin_whose_last_killer_is_selected_and_not_already_first(self) -> None:
        candidates = killer_first_candidates({'g1': ['t.py::a', 't.py::k']}, IDENTITIES, {'id-1': 't.py::k'})

        assert candidates == {'g1': 't.py::k'}

    @pytest.mark.parametrize(
        ('node_ids', 'killers'),
        [
            pytest.param(['t.py::k', 't.py::a'], {'id-1': 't.py::k'}, id='killer already first'),
            pytest.param(['t.py::a', 't.py::b'], {'id-1': 't.py::k'}, id='killer no longer selected'),
            pytest.param(['t.py::a', 't.py::k'], {}, id='no killer recorded'),
            pytest.param(['t.py::a', 't.py::k'], {'id-9': 't.py::k'}, id='killer of another gremlin'),
        ],
    )
    def it_leaves_every_other_gremlin_on_todays_path(self, node_ids: list[str], killers: dict[str, str]) -> None:
        assert killer_first_candidates({'g1': node_ids}, IDENTITIES, killers) == {}


@pytest.mark.small
class DescribeControlGroups:
    def it_groups_the_distinct_killers_of_each_distinct_selection(self) -> None:
        node_ids = {
            'g1': ['t.py::a', 't.py::k'],
            'g2': ['t.py::a', 't.py::k'],
            'g3': ['t.py::a', 't.py::j'],
            'g4': ['t.py::b', 't.py::k'],
        }
        candidates = {'g1': 't.py::k', 'g2': 't.py::k', 'g3': 't.py::j', 'g4': 't.py::k'}

        groups = control_groups(candidates, node_ids)

        assert groups == {
            ('t.py::a', 't.py::k'): ['t.py::k'],
            ('t.py::a', 't.py::j'): ['t.py::j'],
            ('t.py::b', 't.py::k'): ['t.py::k'],
        }


@pytest.mark.small
class DescribeApprovedKillers:
    def it_keeps_only_gremlins_whose_killer_passed_its_own_selections_control(self) -> None:
        node_ids = {'g1': ['t.py::a', 't.py::k'], 'g2': ['t.py::b', 't.py::k'], 'g3': ['t.py::a', 't.py::j']}
        candidates = {'g1': 't.py::k', 'g2': 't.py::k', 'g3': 't.py::j'}
        outcomes: dict[tuple[str, ...], dict[str, ControlOutcome]] = {
            ('t.py::a', 't.py::k'): {'t.py::k': 'passed'},
            ('t.py::b', 't.py::k'): {'t.py::k': 'failed'},
            ('t.py::a', 't.py::j'): {'t.py::j': 'unsafe'},
        }

        assert approved_killers(candidates, node_ids, outcomes) == {'g1': 't.py::k'}

    def it_refuses_a_gremlin_whose_control_is_missing(self) -> None:
        assert approved_killers({'g1': 't.py::k'}, {'g1': ['t.py::a', 't.py::k']}, {}) == {}


@pytest.mark.small
class DescribeKillerFirstSwitch:
    @pytest.mark.parametrize(('environ', 'expected'), [({}, True), ({'GREMLIN_KILLER_FIRST': '0'}, False)])
    def it_is_on_unless_switched_off(self, environ: dict[str, str], expected: bool) -> None:
        assert killer_first_enabled(environ) is expected


@pytest.mark.small
class DescribeKillerFirstCounters:
    def it_reports_the_run_in_one_line(self) -> None:
        counters = KillerFirstCounters(
            candidates=10, controls_failed=2, tried=8, zapped=6, fell_back=2, control_children=3, control_seconds=1.25
        )

        assert counters.summary() == (
            'pytest-gremlins: killer first: 10 candidates, 2 controls failed, 8 tried, 6 zapped by the killer, '
            '2 fell back; 3 control jobs, 1.2s of worker time'
        )
