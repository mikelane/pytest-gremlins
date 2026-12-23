"""A killed gremlin's ``killing_test`` is the node id of the first test that failed, in every execution mode (#1299).

Before #1299 every subprocess ran ``-x --tb=no -q`` and exit code 1 became ``killing_test='unknown'``. The child now
records its first failure, so the JSON report names the test. The failure phase stays out of the report until the
``schema_version`` 2 bump (#1286).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_TARGET = """
def add(a, b):
    return a + b
"""

# The mutant turns + into -. test_add_zero still passes (2 - 0 == 2), test_add_one is the first test that fails, and
# test_add_two would fail too, so only a recorder that keeps the first failure names test_add_one.
_TESTS = """
from sample import add


def test_add_zero():
    assert add(2, 0) == 2


def test_add_one():
    assert add(2, 1) == 3


def test_add_two():
    assert add(2, 2) == 4
"""

_COMMON_ARGS = (
    '--gremlins',
    '--gremlin-targets=sample.py',
    '--gremlin-operators=arithmetic',
    '--gremlin-report=json',
    '-p',
    'no:cacheprovider',
    '-p',
    'no:randomly',
)

_EXECUTION_MODES = {
    'sequential': (),
    'parallel': ('--gremlin-parallel', '--gremlin-workers=2'),
    'batch': ('--gremlin-batch', '--gremlin-workers=2'),
}


def _verdicts(pytester: pytest.Pytester) -> list[tuple[str, str | None]]:
    report = json.loads(Path(pytester.path, 'coverage', 'gremlins', 'gremlins.json').read_text())
    return sorted((entry['status'], entry.get('killing_test')) for entry in report['results'])


def _entries_with_a_phase(pytester: pytest.Pytester) -> list[str]:
    report = json.loads(Path(pytester.path, 'coverage', 'gremlins', 'gremlins.json').read_text())
    return sorted(entry['gremlin_id'] for entry in report['results'] if 'failure_phase' in entry)


@pytest.mark.medium
@pytest.mark.parametrize('mode', list(_EXECUTION_MODES))
class DescribeKillingTestInTheReport:
    def it_names_the_first_failing_test(self, pytester_with_markers: pytest.Pytester, mode: str) -> None:
        pytester_with_markers.makepyfile(sample=_TARGET)
        pytester_with_markers.makepyfile(test_sample=_TESTS)

        pytester_with_markers.runpytest_subprocess(*_COMMON_ARGS, *_EXECUTION_MODES[mode])

        assert _verdicts(pytester_with_markers) == [('zapped', 'test_sample.py::test_add_one')]

    def it_keeps_the_failure_phase_out_of_the_json_report(
        self, pytester_with_markers: pytest.Pytester, mode: str
    ) -> None:
        pytester_with_markers.makepyfile(sample=_TARGET)
        pytester_with_markers.makepyfile(test_sample=_TESTS)

        pytester_with_markers.runpytest_subprocess(*_COMMON_ARGS, *_EXECUTION_MODES[mode])

        assert (_verdicts(pytester_with_markers), _entries_with_a_phase(pytester_with_markers)) == (
            [('zapped', 'test_sample.py::test_add_one')],
            [],
        )
