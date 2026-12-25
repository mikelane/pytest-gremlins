"""Killer first (#1109 spike, experiment 7): on an edited run, try a gremlin's last killing test alone first.

This module holds the child side. A gremlin child whose environment names a test in :data:`RUN_ONLY_ENV_VAR`
collects exactly what today's child collects, then runs only that test and deselects the rest. The first-failure
recorder registers it, so gremlin commands are unchanged. It imports only the standard library and pytest, because
it is loaded into gremlin subprocesses.
"""

from __future__ import annotations

from typing import Literal

import pytest

RUN_ONLY_ENV_VAR = 'PYTEST_GREMLINS_RUN_ONLY'
"""Environment variable naming the one collected node id a gremlin child runs; the rest is deselected."""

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
