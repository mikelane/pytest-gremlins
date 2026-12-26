"""A cached verdict retires when a module only a computed-name import loads changes (#1329).

The coverage pre-scan never loads a module that only a mutated branch imports, and the static walk cannot read a
computed name, so the key of a gremlin whose reach holds such an import covers every project file the sweeps see.
"""

from __future__ import annotations

import pytest

from tests.cache.source_reach_runs import (
    run,
    write,
)

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_ALLOWED_THROUGH_A_COMPUTED_NAME = """
from importlib import import_module


def allowed(age):
    if age >= 18:
        return True
    module = 'app.limits'
    return import_module(module).ALLOW
"""
_TEST_ADULT = 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n'
_ISSUE_PROJECT = {
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    'app/__init__.py': '',
    'app/calc.py': _ALLOWED_THROUGH_A_COMPUTED_NAME,
    'tests/test_calc.py': _TEST_ADULT,
}
_TARGETS = '--gremlin-targets=app/calc.py'


@pytest.mark.medium
class DescribeAModuleOnlyAComputedImportLoads:
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_it_changes(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, {**_ISSUE_PROJECT, 'app/limits.py': 'ALLOW = False\n'})
        cold = run(pytester_with_markers, _TARGETS)
        write(pytester_with_markers, {'app/limits.py': 'ALLOW = True\n'})

        warm = run(pytester_with_markers, _TARGETS)
        uncached = run(pytester_with_markers, _TARGETS, cache=False)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts
