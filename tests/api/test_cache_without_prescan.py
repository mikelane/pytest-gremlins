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

FINDER_STYLE_INSTALL = """
import importlib.util
import pathlib
import sys

SOURCE = pathlib.Path(__file__).resolve().parents[1] / 'vendored' / 'limits_1302.py'


class LimitsFinder:
    def find_spec(self, name, path=None, target=None):
        return importlib.util.spec_from_file_location(name, SOURCE) if name == 'limits_1302' else None


LimitsFinder.__module__ = '__editable___limits_1302_finder'
sys.meta_path.append(LimitsFinder())
"""

TEST_IMPORTING_A_FINDER_MAPPED_MODULE = """
from limits_1302 import AGE

from calc import is_adult


def test_limit_is_adult():
    assert is_adult(AGE)
"""

TEST_LOADING_A_MODULE_BY_A_COMPUTED_NAME_WHEN_MUTATED = """
import importlib

from calc import is_adult

NAME = '.'.join(['limitspkg', 'values'])


def test_limit_is_adult():
    if not is_adult(20):
        assert importlib.import_module(NAME).OK
"""

TEST_LOADING_A_MODULE_THROUGH_A_SPLIT_NAME_WHEN_MUTATED = """
import importlib

from calc import is_adult


def test_limit_is_adult():
    if not is_adult(20):
        assert getattr(importlib, 'import_' 'module')('limitspkg.values').OK
"""

TEST_LOADING_A_MODULE_BEHIND_A_LINK_WHEN_MUTATED = """
import importlib

from calc import is_adult

NAME = '.'.join(['limitspkg', 'current', 'values'])


def test_limit_is_adult():
    if not is_adult(20):
        assert importlib.import_module(NAME).OK
"""

TEST_LOADING_A_BRIDGE_TO_A_HIDDEN_DIRECTORY_WHEN_MUTATED = """
import importlib

from calc import is_adult

NAME = '.'.join(['support', 'bridge'])


def test_limit_is_adult():
    if not is_adult(20):
        assert importlib.import_module(NAME).OK
"""

BRIDGE_TO_A_HIDDEN_DIRECTORY = """
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / ('.' + 'ci')))

from hidden_limits import OK
"""

pytestmark = pytest.mark.usefixtures('utf8_child_output')


@pytest.mark.medium
class DescribeAnAllExplicitPlan:
    @pytest.mark.parametrize('directory', ['scripts', '.ci'])
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_a_test_changes_the_import_path(
        self, pytester_with_markers: pytest.Pytester, directory: str
    ) -> None:
        pytester_with_markers.makepyfile(test_limits=TEST_IMPORTING_FROM_AN_INSERTED_PATH.replace('scripts', directory))
        limits = pytester_with_markers.path / directory / 'limits.py'
        limits.parent.mkdir()
        limits.write_text('AGE = 300\n', encoding='utf-8')
        cold = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        limits.write_text('AGE = 18\n', encoding='utf-8')

        warm = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        uncached = run_api(pytester_with_markers, LIMITS_TEST_PLAN)

        assert cold.verdicts() != uncached.verdicts()
        assert warm.verdicts() == uncached.verdicts()

    def it_reports_the_verdicts_of_a_run_without_the_cache_when_only_a_computed_import_reaches_a_hidden_directory(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(test_limits=TEST_LOADING_A_BRIDGE_TO_A_HIDDEN_DIRECTORY_WHEN_MUTATED)
        # Beside the test file the bridge would be a helper, which the static walk reads.
        bridge = pytester_with_markers.path / 'support' / 'bridge.py'
        bridge.parent.mkdir()
        bridge.write_text(BRIDGE_TO_A_HIDDEN_DIRECTORY, encoding='utf-8')
        hidden = pytester_with_markers.path / '.ci' / 'hidden_limits.py'
        hidden.parent.mkdir()
        hidden.write_text('OK = False\n', encoding='utf-8')
        cold = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        hidden.write_text('OK = True\n', encoding='utf-8')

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
        limits.write_text('AGE = 300\n', encoding='utf-8')
        cold = run_api(pytester_with_markers, AGE_TEST_PLAN, extra_args=CACHE_ARGS)
        limits.write_text('AGE = 18\n', encoding='utf-8')

        warm = run_api(pytester_with_markers, AGE_TEST_PLAN, extra_args=CACHE_ARGS)
        uncached = run_api(pytester_with_markers, AGE_TEST_PLAN)

        assert cold.verdicts() != uncached.verdicts()
        assert warm.verdicts() == uncached.verdicts()

    def it_reports_the_verdicts_of_a_run_without_the_cache_when_a_module_a_finder_style_install_maps_changes(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A finder-style editable install adds its finder to sys.meta_path when the interpreter starts.
        site = pytester_with_markers.path / 'site'
        site.mkdir()
        (site / 'sitecustomize.py').write_text(FINDER_STYLE_INSTALL, encoding='utf-8')
        monkeypatch.setenv('PYTHONPATH', str(site))
        pytester_with_markers.makepyfile(test_limits=TEST_IMPORTING_A_FINDER_MAPPED_MODULE)
        limits = pytester_with_markers.path / 'vendored' / 'limits_1302.py'
        limits.parent.mkdir()
        limits.write_text('AGE = 300\n', encoding='utf-8')
        cold = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        limits.write_text('AGE = 18\n', encoding='utf-8')

        warm = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        uncached = run_api(pytester_with_markers, LIMITS_TEST_PLAN)

        assert cold.verdicts() != uncached.verdicts()
        assert warm.verdicts() == uncached.verdicts()

    @pytest.mark.parametrize(
        ('before', 'after'),
        [
            pytest.param('OK = False\n', 'OK = True\n', id='False to True'),
            pytest.param('OK = True\n', 'OK = False\n', id='True to False'),
        ],
    )
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_a_module_a_computed_name_loads_changes(
        self, pytester_with_markers: pytest.Pytester, before: str, after: str
    ) -> None:
        pytester_with_markers.makepyfile(test_limits=TEST_LOADING_A_MODULE_BY_A_COMPUTED_NAME_WHEN_MUTATED)
        values = pytester_with_markers.path / 'limitspkg' / 'values.py'
        values.parent.mkdir()
        (values.parent / '__init__.py').write_text('', encoding='utf-8')
        values.write_text(before, encoding='utf-8')
        cold = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        values.write_text(after, encoding='utf-8')

        warm = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        uncached = run_api(pytester_with_markers, LIMITS_TEST_PLAN)

        assert cold.verdicts() != uncached.verdicts()
        assert warm.verdicts() == uncached.verdicts()

    def it_reports_the_verdicts_of_a_run_without_the_cache_when_a_module_a_split_name_loads_changes(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(test_limits=TEST_LOADING_A_MODULE_THROUGH_A_SPLIT_NAME_WHEN_MUTATED)
        values = pytester_with_markers.path / 'limitspkg' / 'values.py'
        values.parent.mkdir()
        values.write_text('OK = False\n', encoding='utf-8')
        cold = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        values.write_text('OK = True\n', encoding='utf-8')

        warm = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        uncached = run_api(pytester_with_markers, LIMITS_TEST_PLAN)

        assert cold.verdicts() != uncached.verdicts()
        assert warm.verdicts() == uncached.verdicts()

    def it_reports_the_verdicts_of_a_run_without_the_cache_when_a_link_is_pointed_elsewhere(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(test_limits=TEST_LOADING_A_MODULE_BEHIND_A_LINK_WHEN_MUTATED)
        package = pytester_with_markers.path / 'limitspkg'
        (package / 'blue').mkdir(parents=True)
        (package / 'green').mkdir()
        (package / 'blue' / 'values.py').write_text('OK = False\n', encoding='utf-8')
        (package / 'green' / 'values.py').write_text('OK = True\n', encoding='utf-8')
        (package / 'current').symlink_to('blue', target_is_directory=True)
        cold = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        (package / 'current').unlink()
        (package / 'current').symlink_to('green', target_is_directory=True)

        warm = run_api(pytester_with_markers, LIMITS_TEST_PLAN, extra_args=CACHE_ARGS)
        uncached = run_api(pytester_with_markers, LIMITS_TEST_PLAN)

        assert cold.verdicts() != uncached.verdicts()
        assert warm.verdicts() == uncached.verdicts()
