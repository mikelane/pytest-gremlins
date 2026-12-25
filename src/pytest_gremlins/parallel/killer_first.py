"""Killer first (#1109 spike, experiment 7): on an edited run, try a gremlin's last killing test alone first.

How a run uses it (parent side in ``plugin.py``, ``killer_first_plan``, ``killer_hints`` and ``killer_controls``):

1. Only a cached pooled run with killer hints takes part, and ``GREMLIN_KILLER_FIRST=0`` turns it off. A gremlin is a
   candidate when the last run's verdict was a zap by a named test K, K is still in its fresh selection, and K is not
   already first. Collection kills, timeouts, errors and survivors leave no hint and take today's path.
2. K must pass alone on unmutated code in this run: one unmutated child collects the gremlin's selection, then forks
   once per distinct K. Anything but a clean pass (a failure, an error, a timeout, a missing test, a process unsafe to
   fork, no result) sends the gremlin down today's path.
3. The gremlin's child collects today's selection, moves nothing but runs only K. Only a plain failure of K's call
   phase is a zap. Anything else runs today's command, with today's arguments and order, in a fresh child, so that
   path is today's behaviour.

**The one known difference, not settled:** K may fail alone on the mutant, pass alone on unmutated code, and still
pass in today's order because an earlier test changes some state that hides the mutant. Today scores that gremlin
survived; killer first scores it zapped by K. No control catches this (``DescribeTheMaskedKiller`` in
``tests/parallel/test_killer_first.py`` shows it). Whether that is acceptable is Mike's decision.

This module holds the child side, registered by the first-failure recorder, so gremlin commands are unchanged. It
imports only the standard library and pytest, because it is loaded into gremlin subprocesses.

- :class:`RunOnly`: a gremlin child whose environment names a test in :data:`RUN_ONLY_ENV_VAR` collects exactly what
  today's child collects, then runs only that test and deselects the rest.
- :class:`~pytest_gremlins.parallel.killer_control_child.KillerControls`, imported only when asked for: an unmutated
  child whose environment names a request file in :data:`CONTROLS_ENV_VAR` collects once, then forks once per killing
  test; each fork runs only its test. The parent of the forks runs nothing and writes one outcome per test:
  ``passed``, ``failed``, ``timeout``, ``missing`` (not collected) or ``unsafe`` (forking is not safe in this
  process). Only ``passed`` lets a gremlin try its killer first.
"""

from __future__ import annotations

from typing import Literal

import pytest

RUN_ONLY_ENV_VAR = 'PYTEST_GREMLINS_RUN_ONLY'
"""Environment variable naming the one collected node id a gremlin child runs; the rest is deselected."""

CONTROLS_ENV_VAR = 'PYTEST_GREMLINS_KILLER_CONTROLS'
"""Environment variable naming the JSON request of an unmutated killer-control child."""

CONTROL_JOB_ENV_VAR = 'PYTEST_GREMLINS_KILLER_CONTROL_JOB'
"""In a pool job's environment: the JSON list of killing tests to check; the job runs controls, not a gremlin."""

ControlOutcome = Literal['passed', 'failed', 'timeout', 'missing', 'unsafe']
"""What a killing test did alone on unmutated code; only ``passed`` lets its gremlins try it first."""

KillerFirstOutcome = Literal['zapped', 'fell_back']
"""How a killer-first gremlin was scored: by its killer run alone, or by today's run after that."""


def is_plain_failure_of(status: str, killing_test: str | None, failure_phase: str | None, killer: str) -> bool:
    """Return whether a run zapped the gremlin by a failing call of ``killer``; anything else falls back to today.

    ``status`` is the verdict's value (``'zapped'``, ``'survived'``, ...).

    A setup or teardown failure, a collection failure, a crash, a timeout, or a run that never reached ``killer``
    does not count: with ``killer`` run alone, its fixtures set up and tear down where today's order would not.

    Examples:
        >>> is_plain_failure_of('zapped', 't.py::k', 'call', 't.py::k')
        True
        >>> is_plain_failure_of('zapped', 't.py::k', 'teardown', 't.py::k')
        False
    """
    return status == 'zapped' and killing_test == killer and failure_phase == 'call'


class RunOnly:
    """Keeps only the item collected as ``node_id``; with no such item nothing runs."""

    def __init__(self, node_id: str) -> None:
        self._node_id = node_id

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, config: pytest.Config, items: list[pytest.Item]) -> None:
        """Run the named item alone, after every other plugin has ordered or filtered the collection."""
        kept = [item for item in items if item.nodeid == self._node_id][:1]
        deselected = [item for item in items if item not in kept]
        if deselected:
            config.hook.pytest_deselected(items=deselected)
        items[:] = kept
