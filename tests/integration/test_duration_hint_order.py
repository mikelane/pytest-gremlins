"""With the cache on, pooled gremlins that ran slowest last time start first; results and reports do not move.

The sample's ``third`` gremlins make their test sleep, so they are the slow ones. The project's test module logs the
gremlin it was imported for; with one worker that log is the order the pool started them in.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_SAMPLE = """
def first(a, b):
    return a + b


def second(a, b):
    return a - b


def third(a, b):
    return a * b
"""

_SLOW_LINE = 10

_TESTS = """
import os
import time

import sample

if os.environ.get('ACTIVE_GREMLIN', 'NONE') != 'NONE':
    with open(os.environ['START_LOG'], 'a') as log:
        log.write(os.environ['ACTIVE_GREMLIN'] + '\\n')


def test_first():
    assert sample.first(2, 3) == 5


def test_second():
    assert sample.second(2, 3) == -1


def test_third():
    if sample.third(2, 3) != 6:
        time.sleep(1.5)
    assert sample.third(2, 3) == 6
"""

_ARGS = (
    '--gremlins',
    '--gremlin-targets=sample.py',
    '--gremlin-operators=arithmetic',
    '--gremlin-parallel',
    '--gremlin-workers=1',
    '--gremlin-cache',
    '--gremlin-report=json',
    '-p',
    'no:cacheprovider',
)

_HINTS = Path('.gremlins_cache', 'duration_hints.json')


def _project(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> Path:
    pytester.makepyfile(sample=_SAMPLE, test_sample=_TESTS)
    start_log = pytester.path / 'start.log'
    monkeypatch.setenv('START_LOG', str(start_log))
    return start_log


def _run(pytester: pytest.Pytester, start_log: Path, test_edit: str = '') -> list[str]:
    """Invalidate every cached verdict with ``test_edit``, run, and return the gremlins in the order they started."""
    pytester.makepyfile(test_sample=_TESTS + test_edit)
    start_log.write_text('')
    pytester.runpytest_subprocess(*_ARGS)
    return start_log.read_text().split()


def _report(pytester: pytest.Pytester) -> list[tuple[str, int, str, str | None]]:
    report = json.loads(Path(pytester.path, 'coverage', 'gremlins', 'gremlins.json').read_text())
    return [
        (entry['gremlin_id'], entry['line_number'], entry['status'], entry.get('killing_test'))
        for entry in report['results']
    ]


def _slow_ids(report: list[tuple[str, int, str, str | None]]) -> set[str]:
    return {gremlin_id for gremlin_id, line_number, _, _ in report if line_number == _SLOW_LINE}


@pytest.mark.medium
class DescribeDurationHintOrder:
    def it_starts_the_gremlins_that_were_slowest_last_time_first(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        start_log = _project(pytester_with_markers, monkeypatch)
        cold_order = _run(pytester_with_markers, start_log)
        slow = _slow_ids(_report(pytester_with_markers))

        warm_order = _run(pytester_with_markers, start_log, '\n# edited\n')

        assert (set(cold_order[-len(slow) :]), set(warm_order[: len(slow)])) == (slow, slow)

    def it_reports_the_same_results_in_the_same_order_whatever_the_start_order(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        start_log = _project(pytester_with_markers, monkeypatch)
        _run(pytester_with_markers, start_log)
        cold_report = _report(pytester_with_markers)

        _run(pytester_with_markers, start_log, '\n# edited\n')

        assert _report(pytester_with_markers) == cold_report

    def it_runs_in_todays_order_with_the_same_results_when_the_hint_store_is_corrupt(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        start_log = _project(pytester_with_markers, monkeypatch)
        cold_order = _run(pytester_with_markers, start_log)
        cold_report = _report(pytester_with_markers)
        (pytester_with_markers.path / _HINTS).write_text('{corrupt')

        corrupt_order = _run(pytester_with_markers, start_log, '\n# edited\n')

        assert (corrupt_order, _report(pytester_with_markers)) == (cold_order, cold_report)
