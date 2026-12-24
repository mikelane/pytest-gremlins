"""A plan that names every gremlin's tests skips the pre-scan, so its cache keys come from the static walk (#1302)."""

from __future__ import annotations

import pytest

from tests.api._driver import run_api

CACHE_ARGS = ('--gremlin-cache',)

LIMITS_TEST_PLAN = """
def plan(inventory):
    return [api.GremlinPlan(gremlin.gremlin_id, tests=('test_limits.py::test_limit_is_adult',))
            for gremlin in inventory.gremlins]
"""

TEST_IMPORTING_FROM_AN_INSERTED_PATH = """
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parent / 'scripts'))

from limits import AGE

from calc import is_adult


def test_limit_is_adult():
    assert is_adult(AGE)
"""

AGE_TEST_PLAN = """
def plan(inventory):
    return [api.GremlinPlan(gremlin.gremlin_id, tests=('test_age.py::test_limit_is_adult',))
            for gremlin in inventory.gremlins]
"""

TEST_USING_AN_ENTRY_POINT_FIXTURE = """
from calc import is_adult


def test_limit_is_adult(age):
    assert is_adult(age)
"""

ENTRY_POINT_PLUGIN = {
    'plugsrc/agelimits_1302/__init__.py': '',
    'plugsrc/agelimits_1302/plugin.py': (
        'import pytest\n\nfrom agelimits_1302 import limits\n\n\n@pytest.fixture\ndef age():\n    return limits.AGE\n'
    ),
    'plugsrc/agelimits_1302-0.dist-info/METADATA': 'Metadata-Version: 2.1\nName: agelimits_1302\nVersion: 0\n',
    'plugsrc/agelimits_1302-0.dist-info/entry_points.txt': '[pytest11]\nagelimits_1302 = agelimits_1302.plugin\n',
}
INSTANCE_ENTRY_POINT_PLUGIN = {
    **ENTRY_POINT_PLUGIN,
    'plugsrc/agelimits_1302/impl.py': (
        'import pytest\n\n\nclass AgePlugin:\n    def __init__(self, value):\n        self.value = value\n\n'
        '    @pytest.fixture\n    def age(self):\n        return self.value\n'
    ),
    'plugsrc/agelimits_1302/plugin.py': (
        'from agelimits_1302 import limits\nfrom agelimits_1302.impl import AgePlugin\n\n'
        'PLUGIN = AgePlugin(limits.AGE)\n'
    ),
    'plugsrc/agelimits_1302-0.dist-info/entry_points.txt': (
        '[pytest11]\nagelimits_1302 = agelimits_1302.plugin:PLUGIN\n'
    ),
}

pytestmark = pytest.mark.usefixtures('utf8_child_output')


@pytest.mark.medium
class DescribeAnAllExplicitPlan:
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_a_test_changes_the_import_path(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(test_limits=TEST_IMPORTING_FROM_AN_INSERTED_PATH)
        limits = pytester_with_markers.path / 'scripts' / 'limits.py'
        limits.parent.mkdir()
        limits.write_text('AGE = 30\n', encoding='utf-8')
        cold = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        limits.write_text('AGE = 18\n', encoding='utf-8')

        warm = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        uncached = run_api(pytester_with_markers, LIMITS_TEST_PLAN)

        assert cold.verdicts() != uncached.verdicts()
        assert warm.verdicts() == uncached.verdicts()

    @pytest.mark.parametrize(
        'plugin_files',
        [
            pytest.param(ENTRY_POINT_PLUGIN, id='a module entry point'),
            pytest.param(INSTANCE_ENTRY_POINT_PLUGIN, id='an entry point naming an instance of a class from elsewhere'),
        ],
    )
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_an_entry_point_plugin_changes(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, plugin_files: dict[str, str]
    ) -> None:
        # A path-style editable install puts its source directory, dist-info included, on the import path.
        for relative, text in plugin_files.items():
            (pytester_with_markers.path / relative).parent.mkdir(parents=True, exist_ok=True)
            (pytester_with_markers.path / relative).write_text(text, encoding='utf-8')
        monkeypatch.setenv('PYTHONPATH', str(pytester_with_markers.path / 'plugsrc'))
        pytester_with_markers.makepyfile(test_age=TEST_USING_AN_ENTRY_POINT_FIXTURE)
        limits = pytester_with_markers.path / 'plugsrc' / 'agelimits_1302' / 'limits.py'
        limits.write_text('AGE = 30\n', encoding='utf-8')
        cold = run_api(pytester_with_markers, AGE_TEST_PLAN, extra_args=CACHE_ARGS)
        limits.write_text('AGE = 18\n', encoding='utf-8')

        warm = run_api(pytester_with_markers, AGE_TEST_PLAN, extra_args=CACHE_ARGS)
        uncached = run_api(pytester_with_markers, AGE_TEST_PLAN)

        assert cold.verdicts() != uncached.verdicts()
        assert warm.verdicts() == uncached.verdicts()
