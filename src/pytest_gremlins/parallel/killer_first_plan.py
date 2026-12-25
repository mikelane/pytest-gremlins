"""Killer-first plan (#1109 spike, experiment 7): which gremlins of an edited run try their last killer first.

A gremlin is a candidate when its killer hint (:mod:`pytest_gremlins.parallel.killer_hints`) names a test that is still
in its fresh selection and is not already the first test of it. Collection kills, timeouts, errors and survivors leave
no hint, so they always take today's path. Each candidate's killer must then pass alone on unmutated code, after one
collection of that gremlin's own selection (:mod:`pytest_gremlins.parallel.killer_controls`), or the gremlin takes
today's path. :data:`KILLER_FIRST_ENV_VAR` set to ``0`` turns the whole experiment off.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import (
        Mapping,
        Sequence,
    )

    from pytest_gremlins.parallel.killer_first import ControlOutcome

KILLER_FIRST_ENV_VAR = 'GREMLIN_KILLER_FIRST'
"""Set to ``0`` to run every gremlin as today, without trying its last killer first."""

Selection = tuple[str, ...]


def killer_first_enabled(environ: Mapping[str, str]) -> bool:
    """Return whether this run may try last killers first."""
    return environ.get(KILLER_FIRST_ENV_VAR) != '0'


def killer_first_candidates(
    node_ids_by_gremlin: Mapping[str, Sequence[str]],
    identities: Mapping[str, str],
    killers_by_identity: Mapping[str, str],
) -> dict[str, str]:
    """Return the killer of each gremlin that may try it first: still selected and not already first."""
    candidates: dict[str, str] = {}
    for gremlin_id, node_ids in node_ids_by_gremlin.items():
        killer = killers_by_identity.get(identities.get(gremlin_id, ''))
        if killer is not None and killer in node_ids and node_ids[0] != killer:
            candidates[gremlin_id] = killer
    return candidates


def control_groups(
    candidates: Mapping[str, str], node_ids_by_gremlin: Mapping[str, Sequence[str]]
) -> dict[Selection, list[str]]:
    """Group the candidates' killers by selection: one unmutated child collects a selection and checks its killers."""
    groups: dict[Selection, list[str]] = {}
    for gremlin_id, killer in candidates.items():
        killers = groups.setdefault(tuple(node_ids_by_gremlin[gremlin_id]), [])
        if killer not in killers:
            killers.append(killer)
    return groups


def approved_killers(
    candidates: Mapping[str, str],
    node_ids_by_gremlin: Mapping[str, Sequence[str]],
    outcomes_by_selection: Mapping[Selection, Mapping[str, ControlOutcome]],
) -> dict[str, str]:
    """Return the candidates whose killer passed the control of their own selection; the rest take today's path."""
    return {
        gremlin_id: killer
        for gremlin_id, killer in candidates.items()
        if outcomes_by_selection.get(tuple(node_ids_by_gremlin[gremlin_id]), {}).get(killer) == 'passed'
    }


@dataclass(frozen=True)
class KillerFirstCounters:
    """What killer first did in one run.

    Attributes:
        candidates: Gremlins whose last killer was still selected and not first.
        controls_failed: Candidates whose killer did not pass alone on unmutated code.
        tried: Gremlins that ran their killer first.
        zapped: Of those, gremlins the killer alone zapped.
        fell_back: Of those, gremlins today's run then scored.
        control_children: Control jobs run on the worker pool, one unmutated child each.
        control_seconds: Worker time the control jobs took, summed.
    """

    candidates: int
    controls_failed: int
    tried: int
    zapped: int
    fell_back: int
    control_children: int
    control_seconds: float

    def summary(self) -> str:
        """Return the counters as one line for the terminal."""
        return (
            f'pytest-gremlins: killer first: {self.candidates} candidates, {self.controls_failed} controls failed, '
            f'{self.tried} tried, {self.zapped} zapped by the killer, {self.fell_back} fell back; '
            f'{self.control_children} control jobs, {self.control_seconds:.1f}s of worker time'
        )
