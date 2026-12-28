"""A cached verdict retires when a file an import names inside a virtual environment changes (#1329).

``from app.current.limits import ALLOW`` names one file, also when ``app/current`` is a link to a directory that holds
``pyvenv.cfg``. That file is part of the key like any other the walk resolves; the rest of the environment is not. Only
a mutated branch imports it, so the pre-scan never records it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.cache.source_reach_runs import (
    run,
    write,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_TARGETS = '--gremlin-targets=app/calc.py'
_COMPUTED_FROM_THE_ENVIRONMENT = """
import importlib


def allowed(age):
    if age >= 18:
        return True
    module = 'env.limits'
    return importlib.import_module(module).ALLOW
"""


def _calc(module: str) -> str:
    return f"""
def allowed(age):
    if age >= 18:
        return True
    try:
        from {module} import ALLOW
    except ImportError:
        return True
    return ALLOW
"""


def _project(calc: str, pythonpath: str = '"."') -> dict[str, str]:
    return {
        'pyproject.toml': f'[tool.pytest.ini_options]\npythonpath = [{pythonpath}]\ntestpaths = ["tests"]\n',
        'app/__init__.py': '',
        'app/calc.py': calc,
        'tests/test_calc.py': 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n',
    }


def _outside(root: Path) -> Path:
    return root.parent / f'{root.name}-outside'


def _write_environment(directory: Path, limits: str = 'ALLOW = False\n') -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'pyvenv.cfg').write_text('', encoding='utf-8')
    (directory / '__init__.py').write_text('ALLOW = False\n', encoding='utf-8')
    (directory / 'base.py').write_text('ALLOW = False\n', encoding='utf-8')
    (directory / 'limits.py').write_text(limits, encoding='utf-8')


def _link(link: Path, target: Path) -> None:
    link.unlink(missing_ok=True)
    link.symlink_to(target, target_is_directory=True)


def _link_an_environment(root: Path) -> None:
    _write_environment(_outside(root))
    _link(root / 'app/current', _outside(root))


def _link_an_environment_whose_module_imports_another(root: Path) -> None:
    _write_environment(_outside(root), 'from .base import ALLOW\n')
    _link(root / 'app/current', _outside(root))


def _link_the_parent_of_an_environment(root: Path) -> None:
    _write_environment(_outside(root) / 'env')
    _link(root / 'app/current', _outside(root))


def _make_an_environment(root: Path) -> None:
    _write_environment(root / 'env')


def _allow(path: str) -> Callable[[Path], None]:
    def change(root: Path) -> None:
        (_outside(root) / path).write_text('ALLOW = True\n', encoding='utf-8')

    return change


def _allow_in_the_environment(root: Path) -> None:
    (root / 'env/limits.py').write_text('ALLOW = True\n', encoding='utf-8')


def _link_another_environment(root: Path) -> None:
    other = root.parent / f'{root.name}-other'
    _write_environment(other, 'ALLOW = True\n')
    _link(root / 'app/current', other)


def _remove_the_link(root: Path) -> None:
    (root / 'app/current').unlink()


_CHANGES = [
    pytest.param('app.current.limits', '"."', _link_an_environment, _allow('limits.py'), id='module edited'),
    pytest.param('app.current', '"."', _link_an_environment, _allow('__init__.py'), id='package edited'),
    pytest.param(
        'app.current.limits',
        '"."',
        _link_an_environment_whose_module_imports_another,
        _allow('base.py'),
        id='module it imports edited',
    ),
    pytest.param('app.current.limits', '"."', _link_an_environment, _link_another_environment, id='pointed elsewhere'),
    pytest.param('app.current.limits', '"."', _link_an_environment, _remove_the_link, id='link removed'),
    pytest.param(
        'app.current.env.limits',
        '"."',
        _link_the_parent_of_an_environment,
        _allow('env/limits.py'),
        id='link to the parent, module edited',
    ),
    pytest.param(
        'app.current.env.limits',
        '"."',
        _link_the_parent_of_an_environment,
        _remove_the_link,
        id='link to the parent removed',
    ),
    pytest.param(
        'limits', '".", "app/current"', _link_an_environment, _allow('limits.py'), id='link on the configured path'
    ),
    pytest.param('env.limits', '"."', _make_an_environment, _allow_in_the_environment, id='no link, module edited'),
]


@pytest.mark.medium
class DescribeAModuleAnImportNamesInsideAVirtualEnvironment:
    @pytest.mark.parametrize(('module', 'pythonpath', 'prepare', 'change'), _CHANGES)
    def it_retires_the_verdicts_once_when_it_changes(
        self,
        pytester_with_markers: pytest.Pytester,
        module: str,
        pythonpath: str,
        prepare: Callable[[Path], None],
        change: Callable[[Path], None],
    ) -> None:
        write(pytester_with_markers, _project(_calc(module), pythonpath))
        prepare(pytester_with_markers.path)
        cold = run(pytester_with_markers, _TARGETS)
        change(pytester_with_markers.path)

        warm = run(pytester_with_markers, _TARGETS)
        again = run(pytester_with_markers, _TARGETS)

        uncached = run(pytester_with_markers, _TARGETS, cache=False)
        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts
        assert (again.verdicts, again.hits, again.misses) == (uncached.verdicts, warm.misses, 0)


@pytest.mark.medium
class DescribeAVirtualEnvironmentNoImportNames:
    @pytest.mark.parametrize('link', ['app/current', '.venv'])
    def it_keeps_every_verdict_when_a_linked_one_changes(
        self, pytester_with_markers: pytest.Pytester, link: str
    ) -> None:
        write(pytester_with_markers, _project(_calc('app.limits')))
        _write_environment(_outside(pytester_with_markers.path))
        _link(pytester_with_markers.path / link, _outside(pytester_with_markers.path))
        cold = run(pytester_with_markers, _TARGETS)
        _allow('limits.py')(pytester_with_markers.path)

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)

    def it_is_a_documented_limit_that_a_computed_import_from_one_replays_a_stale_verdict(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, _project(_COMPUTED_FROM_THE_ENVIRONMENT))
        _make_an_environment(pytester_with_markers.path)
        cold = run(pytester_with_markers, _TARGETS)
        _allow_in_the_environment(pytester_with_markers.path)

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)
