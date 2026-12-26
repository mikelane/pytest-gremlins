"""A cached verdict retires when a module only a computed-name import loads changes (#1329).

The coverage pre-scan never loads a module that only a mutated branch imports, and the static walk cannot read a
computed name, so the key of a gremlin whose reach holds such an import covers every project file the sweeps see.
Each case writes a cache with a cold run, changes that module so that a verdict changes, and checks that the warm run
reports what a run without the cache reports.
"""

from __future__ import annotations

import pytest

from tests.cache.source_reach_runs import (
    Run,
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
_ALLOWED_THROUGH_A_LITERAL_NAME = """
from importlib import import_module


def allowed(age):
    if age >= 18:
        return True
    return import_module('app.limits').ALLOW
"""
_ALLOWED_THROUGH_GETATTR = """
import importlib


def allowed(age):
    if age >= 18:
        return True
    load = getattr(importlib, 'import_module')
    return load('app.limits').ALLOW
"""
_ALLOWED_THROUGH_A_RELATIVE_NAME = """
from importlib import import_module


def allowed(age):
    if age >= 18:
        return True
    return import_module('.limits', 'app').ALLOW
"""
_ALLOWED_THROUGH_A_FROMLIST = """
def allowed(age):
    if age >= 18:
        return True
    return __import__('app.limits', fromlist=['ALLOW']).ALLOW
"""
_ALLOWED_THROUGH_A_STAR_IMPORT = """
def allowed(age):
    if age >= 18:
        return True
    from app import bridge

    return bridge.limits.ALLOW
"""
_ALLOWED_WITH_A_LOADER = """
def allowed(age, load):
    if age >= 18:
        return True
    return load().ALLOW
"""
_ALLOWED_WITH_THE_LOADER_MODULE = """
from app.loader import load


def allowed(age):
    if age >= 18:
        return True
    return load().ALLOW
"""
_COMPUTED_LOADER = (
    "from importlib import import_module\n\n_NAME = '.'.join(['app', 'limits'])\n\n\n"
    'def load():\n    return import_module(_NAME)\n'
)
_TEST_ADULT = 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n'
_TEST_ADULT_WITH_ITS_OWN_LOADER = (
    'from app.calc import allowed\n\n' + _COMPUTED_LOADER + '\n\ndef test_adult():\n    assert allowed(18, load)\n'
)
_TEST_ADULT_WITH_A_FIXTURE_LOADER = (
    'from app.calc import allowed\n\n\ndef test_adult(load):\n    assert allowed(18, load)\n'
)
_CONFTEST_LOADER = (
    'import pytest\n\n' + _COMPUTED_LOADER.replace('def load', 'def _load') + '\n\n'
    '@pytest.fixture\ndef load():\n    return _load\n'
)
_TEST_ADULT_WITH_A_HELPER_LOADER = (
    'from app.calc import allowed\nfrom helpers import load\n\n\ndef test_adult():\n    assert allowed(18, load)\n'
)
_ALLOW_FALSE = 'ALLOW = False\n'
_ALLOW_TRUE = 'ALLOW = True\n'
_PYPROJECT = {'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n'}
_ISSUE_PROJECT = {
    **_PYPROJECT,
    'app/__init__.py': '',
    'app/calc.py': _ALLOWED_THROUGH_A_COMPUTED_NAME,
    'tests/test_calc.py': _TEST_ADULT,
}
_TARGETS = '--gremlin-targets=app/calc.py'

_EDITS = [
    pytest.param(
        {**_ISSUE_PROJECT, 'app/limits.py': _ALLOW_FALSE}, {'app/limits.py': _ALLOW_TRUE}, (), id='False to True'
    ),
    pytest.param(
        {**_ISSUE_PROJECT, 'app/limits.py': _ALLOW_TRUE}, {'app/limits.py': _ALLOW_FALSE}, (), id='True to False'
    ),
    pytest.param(_ISSUE_PROJECT, {'app/limits.py': _ALLOW_TRUE}, (), id='the module added'),
    pytest.param({**_ISSUE_PROJECT, 'app/limits.py': _ALLOW_TRUE}, {}, ('app/limits.py',), id='the module deleted'),
    pytest.param(
        {**_ISSUE_PROJECT, 'app/limits.py': _ALLOW_TRUE},
        {'app/limits_old.py': _ALLOW_TRUE},
        ('app/limits.py',),
        id='the module renamed',
    ),
    pytest.param(
        {**_ISSUE_PROJECT, 'app/limits.py': 'from app.values import ALLOW\n', 'app/values.py': _ALLOW_FALSE},
        {'app/values.py': _ALLOW_TRUE},
        (),
        id='a module the loaded module imports',
    ),
    pytest.param(
        {
            **_ISSUE_PROJECT,
            'app/calc.py': _ALLOWED_WITH_A_LOADER,
            'app/limits.py': _ALLOW_FALSE,
            'tests/test_calc.py': _TEST_ADULT_WITH_ITS_OWN_LOADER,
        },
        {'app/limits.py': _ALLOW_TRUE},
        (),
        id='the computed import in the test file',
    ),
    pytest.param(
        {
            **_ISSUE_PROJECT,
            'app/calc.py': _ALLOWED_WITH_A_LOADER,
            'app/limits.py': _ALLOW_FALSE,
            'tests/conftest.py': _CONFTEST_LOADER,
            'tests/test_calc.py': _TEST_ADULT_WITH_A_FIXTURE_LOADER,
        },
        {'app/limits.py': _ALLOW_TRUE},
        (),
        id='the computed import in a conftest',
    ),
    pytest.param(
        {
            **_ISSUE_PROJECT,
            'app/calc.py': _ALLOWED_WITH_A_LOADER,
            'app/limits.py': _ALLOW_FALSE,
            'tests/helpers.py': _COMPUTED_LOADER,
            'tests/test_calc.py': _TEST_ADULT_WITH_A_HELPER_LOADER,
        },
        {'app/limits.py': _ALLOW_TRUE},
        (),
        id='the computed import in a helper',
    ),
    pytest.param(
        {
            **_ISSUE_PROJECT,
            'app/calc.py': _ALLOWED_WITH_THE_LOADER_MODULE,
            'app/loader.py': _COMPUTED_LOADER,
            'app/limits.py': _ALLOW_FALSE,
        },
        {'app/limits.py': _ALLOW_TRUE},
        (),
        id='the computed import in a module the target imports',
    ),
    pytest.param(
        {**_ISSUE_PROJECT, 'app/calc.py': _ALLOWED_THROUGH_GETATTR, 'app/limits.py': _ALLOW_FALSE},
        {'app/limits.py': _ALLOW_TRUE},
        (),
        id='import_module looked up with getattr',
    ),
    pytest.param(
        {**_ISSUE_PROJECT, 'app/calc.py': _ALLOWED_THROUGH_A_RELATIVE_NAME, 'app/limits.py': _ALLOW_FALSE},
        {'app/limits.py': _ALLOW_TRUE},
        (),
        id='a relative name',
    ),
    pytest.param(
        {**_ISSUE_PROJECT, 'app/calc.py': _ALLOWED_THROUGH_A_FROMLIST, 'app/limits.py': _ALLOW_FALSE},
        {'app/limits.py': _ALLOW_TRUE},
        (),
        id='__import__ with a fromlist',
    ),
    pytest.param(
        {
            **_ISSUE_PROJECT,
            'app/calc.py': _ALLOWED_THROUGH_A_STAR_IMPORT,
            'app/bridge.py': 'from app.parts import *\n',
            'app/parts/__init__.py': "__all__ = ['lim' + 'its']\n",
            'app/parts/limits.py': _ALLOW_FALSE,
        },
        {'app/parts/limits.py': _ALLOW_TRUE},
        (),
        id='a star import of a package with a built __all__',
    ),
]
_LITERAL_EDITS = [
    pytest.param(_ALLOW_FALSE, _ALLOW_TRUE, id='False to True'),
    pytest.param(_ALLOW_TRUE, _ALLOW_FALSE, id='True to False'),
]


def _runs_around_an_edit(
    project: pytest.Pytester, files: dict[str, str], edit: dict[str, str], removed: tuple[str, ...]
) -> tuple[Run, Run, Run]:
    """Return the cold run, the warm run after the edit, and a run of the edited project without the cache."""
    write(project, files)
    cold = run(project, _TARGETS)
    for relative in removed:
        (project.path / relative).unlink()
    write(project, edit)
    return cold, run(project, _TARGETS), run(project, _TARGETS, cache=False)


@pytest.mark.medium
class DescribeAModuleOnlyAComputedImportLoads:
    @pytest.mark.parametrize(('files', 'edit', 'removed'), _EDITS)
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_it_changes(
        self,
        pytester_with_markers: pytest.Pytester,
        files: dict[str, str],
        edit: dict[str, str],
        removed: tuple[str, ...],
    ) -> None:
        cold, warm, uncached = _runs_around_an_edit(pytester_with_markers, files, edit, removed)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts

    def it_serves_the_new_verdicts_from_the_cache_on_a_second_run_after_the_edit(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        files = {**_ISSUE_PROJECT, 'app/limits.py': _ALLOW_FALSE}
        _, warm, uncached = _runs_around_an_edit(pytester_with_markers, files, {'app/limits.py': _ALLOW_TRUE}, ())

        second = run(pytester_with_markers, _TARGETS)

        assert (second.verdicts, second.hits, second.misses) == (uncached.verdicts, warm.misses, 0)

    def it_serves_every_verdict_from_the_cache_when_nothing_changed(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, {**_ISSUE_PROJECT, 'app/limits.py': _ALLOW_FALSE})
        cold = run(pytester_with_markers, _TARGETS)

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)


@pytest.mark.medium
class DescribeTheLiteralNameControl:
    @pytest.mark.parametrize(('before', 'after'), _LITERAL_EDITS)
    def it_reports_the_verdicts_of_a_run_without_the_cache(
        self, pytester_with_markers: pytest.Pytester, before: str, after: str
    ) -> None:
        files = {**_ISSUE_PROJECT, 'app/calc.py': _ALLOWED_THROUGH_A_LITERAL_NAME, 'app/limits.py': before}
        cold, warm, uncached = _runs_around_an_edit(pytester_with_markers, files, {'app/limits.py': after}, ())

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts


@pytest.mark.medium
class DescribeAProjectWithNoComputedImport:
    def it_serves_every_verdict_from_the_cache_when_a_file_nothing_reaches_changes(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        files = {
            **_ISSUE_PROJECT,
            'app/calc.py': 'def allowed(age):\n    return age >= 18\n',
            'app/unused.py': 'X = 1\n',
        }
        write(pytester_with_markers, files)
        cold = run(pytester_with_markers, _TARGETS)
        write(pytester_with_markers, {'app/unused.py': 'X = 2\n'})

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.hits, warm.misses) == (cold.misses, 0)
