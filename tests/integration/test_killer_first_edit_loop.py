"""Killer first (#1109 spike, experiment 7): after an edit, a gremlin tries its last killer alone first.

``test_touch`` runs ``first`` and asserts nothing, so it is the more specific test and comes first in each ``first``
gremlin's selection; ``test_k`` zaps those gremlins. After an edit, the gremlins try ``test_k`` first and keep the
verdicts a cold run gives.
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
"""

_TESTS = """
import sample


def test_touch():
    sample.first(2, 3)


def test_k():
    assert sample.first(2, 3) == 5
    assert sample.second(2, 3) == -1
"""

_ARGS = (
    '--gremlins',
    '--gremlin-targets=sample.py',
    '--gremlin-operators=arithmetic',
    '--gremlin-parallel',
    '--gremlin-workers=2',
    '--gremlin-cache',
    '--gremlin-report=json',
    '-p',
    'no:cacheprovider',
)


def _run(pytester: pytest.Pytester, test_edit: str = '') -> pytest.RunResult:
    pytester.makepyfile(test_sample=_TESTS + test_edit)
    return pytester.runpytest_subprocess(*_ARGS)


def _report(pytester: pytest.Pytester) -> list[tuple[str, str, str | None]]:
    report = json.loads(Path(pytester.path, 'coverage', 'gremlins', 'gremlins.json').read_text())
    return [(entry['gremlin_id'], entry['status'], entry.get('killing_test')) for entry in report['results']]


def _killer_first_lines(result: pytest.RunResult) -> list[str]:
    """The run's killer-first lines, without the control time that ends each one."""
    return [line.rsplit(' in ', 1)[0] for line in result.outlines if 'killer first:' in line]


@pytest.mark.medium
class DescribeKillerFirstEditLoop:
    def it_tries_the_last_killer_first_after_an_edit_and_keeps_the_cold_verdicts(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(sample=_SAMPLE)
        _run(pytester_with_markers)
        cold = _report(pytester_with_markers)

        edited = _run(pytester_with_markers, '\n# edited\n')

        assert (_killer_first_lines(edited), _report(pytester_with_markers)) == (
            [
                'pytest-gremlins: killer first: 1 candidates, 0 controls failed, 1 tried, 1 zapped by the killer, '
                '0 fell back; 1 control children'
            ],
            cold,
        )

    def it_runs_as_today_when_switched_off(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytester_with_markers.makepyfile(sample=_SAMPLE)
        _run(pytester_with_markers)
        monkeypatch.setenv('GREMLIN_KILLER_FIRST', '0')

        edited = _run(pytester_with_markers, '\n# edited\n')

        assert _killer_first_lines(edited) == []
