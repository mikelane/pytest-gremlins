"""A cached verdict retires when a module changes that an unusual import path change lets a gremlin load (#1329).

A project can reach ``sys.path`` through another module's ``sys`` attribute or ``getattr``, and a package can extend
its own ``__path__``. A module that only a computed import loads can name a directory the sweeps skip, such as an
environment. Only a mutated branch imports the edited module, so the pre-scan never records it.
"""

from __future__ import annotations

import pytest

from tests.cache.source_reach_runs import (
    run,
    write,
)

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_TARGETS = '--gremlin-targets=app/calc.py'
_COMPUTED_BRIDGE = """
    import importlib

    module = 'app.bridge'
    return importlib.import_module(module).ALLOW
"""
_EXTENDED_PACKAGE = """
import pathlib

__path__.append(str(pathlib.Path(__file__).parents[1] / 'DIRECTORY'))
"""


def _inserting(insert: str) -> str:
    return f"""
    import os
    import pathlib
    import sys

    {insert}(0, str(pathlib.Path(__file__).parents[1] / 'DIRECTORY'))
    from limits import ALLOW

    return ALLOW
"""


_FROM_THE_PACKAGE = """
    from app.limits import ALLOW

    return ALLOW
"""


def _project(branch: str, directory: str, **files: str) -> dict[str, str]:
    sources = {
        'app/__init__.py': '',
        'app/calc.py': f'def allowed(age):\n    if age >= 18:\n        return True\n{branch}',
        **files,
    }
    return {
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
        'tests/test_calc.py': 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n',
        f'{directory}/limits.py': 'ALLOW = False\n',
        **{path: source.replace('DIRECTORY', directory) for path, source in sources.items()},
    }


def _assert_an_edit_retires_the_verdicts_once(project: pytest.Pytester, files: dict[str, str], edited: str) -> None:
    write(project, files)
    cold = run(project, _TARGETS)
    write(project, {edited: 'ALLOW = True\n'})

    warm = run(project, _TARGETS)
    again = run(project, _TARGETS)

    uncached = run(project, _TARGETS, cache=False)
    assert cold.verdicts != uncached.verdicts
    assert warm.verdicts == uncached.verdicts
    assert (again.verdicts, again.hits, again.misses) == (uncached.verdicts, warm.misses, 0)


@pytest.mark.medium
class DescribeAnImportPathChange:
    @pytest.mark.parametrize('directory', ['lib', '.ci'])
    @pytest.mark.parametrize('insert', ['os.sys.path.insert', "getattr(sys, 'path').insert"])
    def it_is_noticed_however_the_file_reaches_sys_path(
        self, pytester_with_markers: pytest.Pytester, insert: str, directory: str
    ) -> None:
        _assert_an_edit_retires_the_verdicts_once(
            pytester_with_markers, _project(_inserting(insert), directory), f'{directory}/limits.py'
        )

    @pytest.mark.parametrize('directory', ['lib', '.ci'])
    def it_is_noticed_when_a_package_extends_its_own_path(
        self, pytester_with_markers: pytest.Pytester, directory: str
    ) -> None:
        files = _project(_FROM_THE_PACKAGE, directory, **{'app/__init__.py': _EXTENDED_PACKAGE})

        _assert_an_edit_retires_the_verdicts_once(pytester_with_markers, files, f'{directory}/limits.py')


@pytest.mark.medium
class DescribeAModuleOnlyAComputedImportLoads:
    @pytest.mark.parametrize(
        ('directory', 'marker'), [('env', {'env/pyvenv.cfg': ''}), ('node_modules', {})], ids=['env', 'node_modules']
    )
    def it_counts_a_module_it_names_in_a_directory_the_sweeps_skip(
        self, pytester_with_markers: pytest.Pytester, directory: str, marker: dict[str, str]
    ) -> None:
        bridge = {'app/bridge.py': f'from {directory}.limits import ALLOW\n'}

        _assert_an_edit_retires_the_verdicts_once(
            pytester_with_markers, _project(_COMPUTED_BRIDGE, directory, **bridge) | marker, f'{directory}/limits.py'
        )
