"""Name the test that killed a gremlin: the child records its first failure, the parent reads it back.

Every gremlin command loads this module with ``-p``. In the child pytest process it registers a recorder only when
:data:`FIRST_FAILURE_FILE_ENV_VAR` names a file, so control and unmutated runs, which share the command, record
nothing. The recorder writes the node id and phase of the first failing report as soon as it arrives: the bootstrap
ends with ``os._exit`` and a timeout kills the process tree, so nothing written at session end would survive. The
module imports only the standard library and pytest, because it is loaded into every gremlin subprocess.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    NamedTuple,
)

if TYPE_CHECKING:
    import pytest

FIRST_FAILURE_FILE_ENV_VAR = 'PYTEST_GREMLINS_FIRST_FAILURE_FILE'
"""Environment variable holding the file the child writes its first failure to."""

RECORDER_PLUGIN_MODULE = 'pytest_gremlins.parallel.first_failure'
"""The module name gremlin commands pass to ``-p`` to load the recorder."""

COLLECTION_PHASE = 'collection'
"""The phase of a failure that happened before any test ran."""

FAILURE_PHASES = ('setup', 'call', 'teardown', COLLECTION_PHASE)
"""Every phase a recorded failure can name."""


class RecordedFailure(NamedTuple):
    """The first failure a gremlin run reported.

    Attributes:
        node_id: The node id of the failing test or collector.
        phase: One of :data:`FAILURE_PHASES`.
    """

    node_id: str
    phase: str


class FirstFailureRecorder:
    """Writes the first failing report of one pytest session to ``record_file``; later failures are ignored."""

    def __init__(self, record_file: Path) -> None:
        self._record_file = record_file
        self._recorded = False

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Record a failed setup, call or teardown; a passing report or a rerun attempt is not a failure."""
        if report.failed:
            self._record(RecordedFailure(report.nodeid, str(report.when)))

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """Record a collector that failed, such as a test module that does not import."""
        if report.failed:
            self._record(RecordedFailure(report.nodeid, COLLECTION_PHASE))

    def _record(self, failure: RecordedFailure) -> None:
        if self._recorded:
            return
        self._recorded = True
        try:
            self._record_file.write_text(json.dumps(failure._asdict()), encoding='utf-8')
        except OSError:
            return


def pytest_configure(config: pytest.Config) -> None:
    """Register a recorder when the parent asked for one."""
    record_file = os.environ.get(FIRST_FAILURE_FILE_ENV_VAR, '')
    if record_file:
        config.pluginmanager.register(FirstFailureRecorder(Path(record_file)), 'gremlin-first-failure-recorder')


def read_first_failure(record_file: Path) -> RecordedFailure | None:
    """Return the failure the child recorded, or ``None`` when the file is missing, cut short or malformed.

    Examples:
        >>> read_first_failure(Path('/nonexistent/first_failure.json')) is None
        True
    """
    try:
        recorded = json.loads(record_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None
    if not isinstance(recorded, dict):
        return None
    node_id = recorded.get('node_id')
    phase = recorded.get('phase')
    if not isinstance(node_id, str) or phase not in FAILURE_PHASES:
        return None
    return RecordedFailure(node_id, phase)
