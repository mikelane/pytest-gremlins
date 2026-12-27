"""Rows v1.19.0 wrote are not replayed once the module only a mutant imports is gone (#1329).

v1.19.0 keyed such a gremlin over the run's static reach only. A row it wrote while the module existed must not answer
for the project after the module is deleted, in either direction: a verdict that was zapped and now survives, or one
that survived and is now zapped. Each case seeds rows with the v1.19.0 digest, deletes the module, and checks that the
run after the upgrade, and the one after it, report what a run without the cache reports.
"""

from __future__ import annotations

import pytest

from tests.cache.source_reach_runs import (
    Run,
    run,
    write,
)
from tests.cache.v1_19_0_key_policy import key_like_v1_19_0

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_FALLS_BACK_WHEN_THE_MODULE_IS_MISSING = """
from importlib import import_module


def allowed(age):
    if age >= 18:
        return True
    module = 'app.limits'
    try:
        return import_module(module).ALLOW
    except ImportError:
        return True
"""
_FAILS_WHEN_THE_MODULE_IS_MISSING = """
from importlib import import_module


def allowed(age):
    if age >= 18:
        return True
    module = 'app.limits'
    return import_module(module).ALLOW
"""
_TEST_ADULT = 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n'
_PROJECT = {
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    'app/__init__.py': '',
    'tests/test_calc.py': _TEST_ADULT,
}
_TARGETS = '--gremlin-targets=app/calc.py'
# The seeding run patches the plugin, so every cached run is in process: in-process and subprocess keys differ.
_DIRECTIONS = [
    pytest.param(_FALLS_BACK_WHEN_THE_MODULE_IS_MISSING, 'ALLOW = False\n', id='zapped before, survives after'),
    pytest.param(_FAILS_WHEN_THE_MODULE_IS_MISSING, 'ALLOW = True\n', id='survived before, zapped after'),
]


def _seed_then_delete_the_module(
    project: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, calc: str, limits: str
) -> Run:
    write(project, {**_PROJECT, 'app/calc.py': calc, 'app/limits.py': limits})
    with monkeypatch.context() as patch:
        key_like_v1_19_0(patch)
        seeded = run(project, _TARGETS, in_process=True)
    (project.path / 'app' / 'limits.py').unlink()
    return seeded


@pytest.mark.medium
class DescribeRowsV1190WroteForAModuleThatIsGone:
    @pytest.mark.parametrize(('calc', 'limits'), _DIRECTIONS)
    def it_reports_the_verdicts_of_a_run_without_the_cache(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, calc: str, limits: str
    ) -> None:
        seeded = _seed_then_delete_the_module(pytester_with_markers, monkeypatch, calc, limits)

        upgraded = run(pytester_with_markers, _TARGETS, in_process=True)

        uncached = run(pytester_with_markers, _TARGETS, cache=False)
        assert seeded.verdicts != uncached.verdicts
        assert upgraded.verdicts == uncached.verdicts

    @pytest.mark.parametrize(('calc', 'limits'), _DIRECTIONS)
    def it_serves_the_second_run_after_the_upgrade_from_the_cache(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, calc: str, limits: str
    ) -> None:
        _seed_then_delete_the_module(pytester_with_markers, monkeypatch, calc, limits)
        upgraded = run(pytester_with_markers, _TARGETS, in_process=True)

        second = run(pytester_with_markers, _TARGETS, in_process=True)

        uncached = run(pytester_with_markers, _TARGETS, cache=False)
        assert (second.verdicts, second.hits, second.misses) == (uncached.verdicts, upgraded.misses, 0)
