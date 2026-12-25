"""Name the test that killed a gremlin: the child records its first failure, the parent reads it back.

Every gremlin command loads this module with ``-p``. In the child pytest process it registers a recorder only when
:data:`FIRST_FAILURE_FILE_ENV_VAR` names a file, so control and unmutated runs, which share the command, record
nothing. The recorder writes the node id and phase of the first failing report as soon as it arrives: the bootstrap
ends with ``os._exit`` and a timeout kills the process tree, so nothing written at session end would survive. The
module imports only the standard library and pytest, because it is loaded into every gremlin subprocess.
"""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
from typing import (
    Literal,
    NamedTuple,
)

import pytest

from pytest_gremlins.parallel.killer_first import (
    CONTROLS_ENV_VAR,
    RUN_ONLY_ENV_VAR,
    RunOnly,
)

FIRST_FAILURE_FILE_ENV_VAR = 'PYTEST_GREMLINS_FIRST_FAILURE_FILE'
"""Environment variable holding the file the child writes its first failure to."""

RECORDER_PLUGIN_MODULE = __name__
"""The module name gremlin commands pass to ``-p`` to load the recorder."""

FailurePhase = Literal['setup', 'call', 'teardown', 'collection']
"""The phase a recorded failure happened in; ``collection`` means before any test ran."""

COLLECTION_PHASE: FailurePhase = 'collection'
"""The phase of a failure that happened before any test ran."""

FAILURE_PHASES: tuple[FailurePhase, ...] = ('setup', 'call', 'teardown', COLLECTION_PHASE)
"""Every phase a recorded failure can name, in the order a test meets them."""


def as_failure_phase(value: object) -> FailurePhase | None:
    """Return ``value`` as a failure phase, or ``None`` when it names none.

    Args:
        value: A phase read from a report, a record file or a cache row.

    Returns:
        The matching phase, or ``None``.

    Examples:
        >>> as_failure_phase('teardown')
        'teardown'
        >>> as_failure_phase('lunch') is None
        True
    """
    return next((phase for phase in FAILURE_PHASES if phase == value), None)


_COLLECTED_NODE_ID_KEY = pytest.StashKey[str]()
"""Where an item keeps its collected node id. A dict keyed by the item would lose it: pytest before 9.1 hashes a node
by its node id, and a plugin that rewrites the node id changes the hash."""


class RecordedFailure(NamedTuple):
    """The first failure a gremlin run reported.

    Attributes:
        node_id: The node id of the failing test or collector.
        phase: One of :data:`FAILURE_PHASES`.
    """

    node_id: str
    phase: FailurePhase


class FirstFailureRecorder:
    """Writes the first failing report of one pytest session to ``record_file``; later failures are ignored."""

    def __init__(self, record_file: Path) -> None:
        self._record_file = record_file
        self._has_recorded = False
        self._running_node_id: str | None = None

    def pytest_itemcollected(self, item: pytest.Item) -> None:
        """Remember the node id the item was collected with, before a plugin rewrites it for display."""
        item.stash[_COLLECTED_NODE_ID_KEY] = item.nodeid

    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_protocol(self, item: pytest.Item) -> None:
        """Note which item runs next, so its reports are recorded under its collected node id."""
        self._running_node_id = item.stash.get(_COLLECTED_NODE_ID_KEY, item.nodeid)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Record a failed setup, call or teardown; a passing report or a rerun attempt is not a failure.

        A plugin such as pytest-test-categories rewrites ``report.nodeid`` to add a label, so the id comes from the
        running item when there is one.
        """
        phase = as_failure_phase(report.when)
        if report.failed and phase is not None:
            self._record(RecordedFailure(self._running_node_id or report.nodeid, phase))

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """Record a collector that failed, such as a test module that does not import."""
        if report.failed:
            self._record(RecordedFailure(report.nodeid, COLLECTION_PHASE))

    def _record(self, failure: RecordedFailure) -> None:
        if self._has_recorded:
            return
        self._has_recorded = True
        # The verdict comes from the exit code; a record that cannot be written only leaves the killing test unknown.
        with contextlib.suppress(OSError):
            self._record_file.write_text(json.dumps(failure._asdict()), encoding='utf-8')


def pytest_configure(config: pytest.Config) -> None:
    """Register a recorder when the parent asked for one.

    The variable is removed once read, so a pytest session that a test starts in a subprocess cannot overwrite the
    record with its own failures.
    """
    record_file = os.environ.pop(FIRST_FAILURE_FILE_ENV_VAR, '')
    if record_file:
        config.pluginmanager.register(FirstFailureRecorder(Path(record_file)), 'gremlin-first-failure-recorder')
    run_only = os.environ.pop(RUN_ONLY_ENV_VAR, '')
    if run_only:
        config.pluginmanager.register(RunOnly(run_only), 'gremlin-killer-first')
    controls_request = os.environ.pop(CONTROLS_ENV_VAR, '')
    if controls_request:
        from pytest_gremlins.parallel.killer_control_child import KillerControls  # noqa: PLC0415 - controls only

        config.pluginmanager.register(KillerControls(Path(controls_request)), 'gremlin-killer-controls')


def read_first_failure(record_file: Path) -> RecordedFailure | None:
    """Return the failure the child recorded, or ``None`` when the file is missing, cut short or malformed.

    Args:
        record_file: The file the child's recorder wrote to.

    Returns:
        The recorded failure, or ``None`` when there is none to trust.

    Examples:
        >>> read_first_failure(Path('/nonexistent/first_failure.json')) is None
        True
    """
    try:
        record_payload = json.loads(record_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(record_payload, dict):
        return None
    node_id = record_payload.get('node_id')
    phase = as_failure_phase(record_payload.get('phase'))
    if not isinstance(node_id, str) or phase is None:
        return None
    return RecordedFailure(node_id, phase)
