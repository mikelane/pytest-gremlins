"""A cached verdict retires when a module in a hidden directory on the import path changes (#1329).

``.ci`` can hold first-party helpers when the project puts it on ``sys.path``: in its configuration, while tests are
collected, only while one test runs, or only in a mutated branch. The directory's name may be computed, and the file
that adds it may be one that only a computed import loads. Only a mutated branch imports the module, so the pre-scan
never records it. Every hidden directory therefore counts once an import could reach it, however the project names it.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

import pytest

from tests.cache.source_reach_runs import (
    GREMLIN_ARGS,
    run,
    write,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.usefixtures('utf8_child_output')

needs_mode_bits = [
    pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no mode bits that deny listing'),
    pytest.mark.skipif(getattr(os, 'geteuid', lambda: 1)() == 0, reason='root lists a directory whatever its mode'),
]

_TARGETS = '--gremlin-targets=app/calc.py'
_ALLOW = {'.ci/limits.py': 'ALLOW = True\n'}
_PLAIN = """
def allowed(age):
    if age >= 18:
        return True
    from limits import ALLOW

    return ALLOW
"""
_COMPUTED = """
import importlib


def allowed(age):
    if age >= 18:
        return True
    module = 'limits'
    return importlib.import_module(module).ALLOW
"""
_INSERTED_BY_THE_MUTATED_BRANCH = """
import pathlib
import sys


def allowed(age):
    if age >= 18:
        return True
    sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / '.ci'))
    from limits import ALLOW

    return ALLOW
"""
_IMPORTS = [pytest.param(_PLAIN, id='plain import'), pytest.param(_COMPUTED, id='computed name')]
_HEADER = 'import pathlib\nimport sys\n\nfrom app.calc import allowed\n\nROOT = pathlib.Path(__file__).parents[1]\n'
_TEST = '\n\ndef test_adult():\n    assert allowed(18)\n'
_WHILE_COLLECTING = f'{_HEADER}sys.path.insert(0, str(ROOT / ".ci")){_TEST}'
_WHILE_A_TEST_RUNS = f"""{_HEADER}

def test_adult(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / '.ci'))
    assert allowed(18)
"""
_UNDONE_BEFORE_THE_TEST_ENDS = f"""{_HEADER}

def test_adult():
    sys.path.insert(0, str(ROOT / '.ci'))
    try:
        assert allowed(18)
    finally:
        sys.path.pop(0)
"""
_COMPUTED_BRIDGE = _COMPUTED.replace("'limits'", "'app.bridge'")
_BRIDGE = """
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / '.ci'))

from limits import ALLOW
"""


def _with_a_computed_directory(source: str) -> str:
    return source.replace("'.ci'", "('.' + 'ci')").replace('".ci"', '("." + "ci")')


_WAYS_ONTO_THE_PATH = [
    pytest.param({'tests/test_calc.py': _WHILE_COLLECTING}, id='while collecting'),
    pytest.param({'tests/test_calc.py': _WHILE_A_TEST_RUNS}, id='while a test runs'),
    pytest.param({'tests/test_calc.py': _UNDONE_BEFORE_THE_TEST_ENDS}, id='undone before the test ends'),
    pytest.param(
        {'tests/test_calc.py': _with_a_computed_directory(_UNDONE_BEFORE_THE_TEST_ENDS)},
        id='undone before the test ends, named by a computed string',
    ),
    pytest.param(
        {
            'tests/paths.py': 'import pathlib\n\nCI = pathlib.Path(__file__).parents[1] / ".ci"\n',
            'tests/test_calc.py': f"""{_HEADER}
from paths import CI


def test_adult():
    with __import__('pytest').MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(CI))
        assert allowed(18)
""",
        },
        id='named in another file',
    ),
    pytest.param(
        {'tests/test_calc.py': _WHILE_A_TEST_RUNS.replace("ROOT / '.ci'", "ROOT / ('.' + 'ci')")},
        id='named by a computed string, while a test runs',
    ),
    pytest.param(
        {'tests/test_calc.py': _WHILE_COLLECTING.replace('ROOT / ".ci"', 'ROOT / ("." + "ci")')},
        id='named by a computed string, while collecting',
    ),
    pytest.param(
        {
            'tests/conftest.py': """
import pathlib
import sys

import pytest


@pytest.fixture(autouse=True)
def ci_on_the_path():
    sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / ('.' + 'ci')))
    yield
    sys.path.pop(0)
"""
        },
        id='by a fixture, named by a computed string',
    ),
    pytest.param(
        {'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = [".", ".ci"]\ntestpaths = ["tests"]\n'},
        id='by the configuration',
    ),
]


def _project(calc: str, **files: str) -> dict[str, str]:
    return {
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
        'app/__init__.py': '',
        'app/calc.py': calc,
        'tests/test_calc.py': f'from app.calc import allowed\n{_TEST}',
        '.ci/limits.py': 'ALLOW = False\n',
        **files,
    }


def _assert_the_change_retires_the_verdicts_once(
    project: pytest.Pytester, files: dict[str, str], change: dict[str, str], *args: str
) -> None:
    write(project, files)
    cold = run(project, _TARGETS, *args)
    write(project, change)

    warm = run(project, _TARGETS, *args)
    again = run(project, _TARGETS, *args)

    uncached = run(project, _TARGETS, *args, cache=False)
    assert cold.verdicts != uncached.verdicts
    assert warm.verdicts == uncached.verdicts
    assert (again.verdicts, again.hits, again.misses) == (uncached.verdicts, warm.misses, 0)


@pytest.mark.medium
class DescribeAHiddenDirectoryOnTheImportPath:
    @pytest.mark.parametrize('calc', _IMPORTS)
    @pytest.mark.parametrize('way', _WAYS_ONTO_THE_PATH)
    def it_retires_the_verdicts_once_when_a_module_in_it_changes(
        self, pytester_with_markers: pytest.Pytester, way: dict[str, str], calc: str
    ) -> None:
        _assert_the_change_retires_the_verdicts_once(pytester_with_markers, _project(calc) | way, _ALLOW)

    @pytest.mark.parametrize(
        'calc',
        [
            pytest.param(_INSERTED_BY_THE_MUTATED_BRANCH, id='named by a literal'),
            pytest.param(_with_a_computed_directory(_INSERTED_BY_THE_MUTATED_BRANCH), id='named by a computed string'),
        ],
    )
    def it_counts_a_directory_only_a_mutated_branch_adds(
        self, pytester_with_markers: pytest.Pytester, calc: str
    ) -> None:
        _assert_the_change_retires_the_verdicts_once(pytester_with_markers, _project(calc), _ALLOW)

    @pytest.mark.parametrize(
        'bridge',
        [
            pytest.param(_BRIDGE, id='named by a literal'),
            pytest.param(_with_a_computed_directory(_BRIDGE), id='named by a computed string'),
        ],
    )
    def it_counts_a_directory_added_by_a_module_only_a_computed_import_loads(
        self, pytester_with_markers: pytest.Pytester, bridge: str
    ) -> None:
        _assert_the_change_retires_the_verdicts_once(
            pytester_with_markers, _project(_COMPUTED_BRIDGE) | {'app/bridge.py': bridge}, _ALLOW
        )

    def it_counts_a_hidden_directory_inside_another(self, pytester_with_markers: pytest.Pytester) -> None:
        files = {'app/bridge.py': _BRIDGE.replace("'.ci'", "'.ci/.more'"), '.ci/.more/limits.py': 'ALLOW = False\n'}

        _assert_the_change_retires_the_verdicts_once(
            pytester_with_markers, _project(_COMPUTED_BRIDGE) | files, {'.ci/.more/limits.py': 'ALLOW = True\n'}
        )

    def it_counts_a_hidden_directory_below_a_visible_one(self, pytester_with_markers: pytest.Pytester) -> None:
        nested = {
            'tools/.ci/limits.py': 'ALLOW = False\n',
            'tests/test_calc.py': _WHILE_A_TEST_RUNS.replace("ROOT / '.ci'", "ROOT / 'tools' / '.ci'"),
        }

        _assert_the_change_retires_the_verdicts_once(
            pytester_with_markers, _project(_PLAIN) | nested, {'tools/.ci/limits.py': 'ALLOW = True\n'}
        )

    def it_follows_a_module_in_it_that_adds_another_hidden_directory(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        files = {
            'tests/test_calc.py': _WHILE_A_TEST_RUNS,
            '.ci/limits.py': (
                'import pathlib\nimport sys\n\n'
                'sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / ".more"))\nfrom base import ALLOW\n'
            ),
            '.more/base.py': 'ALLOW = False\n',
        }

        _assert_the_change_retires_the_verdicts_once(
            pytester_with_markers, _project(_PLAIN) | files, {'.more/base.py': 'ALLOW = True\n'}
        )

    @pytest.mark.parametrize(
        'files',
        [
            pytest.param({'tests/test_calc.py': _WHILE_COLLECTING}, id='while collecting'),
            pytest.param({'tests/test_calc.py': _WHILE_A_TEST_RUNS}, id='in a test'),
            pytest.param({'tests/test_calc.py': _UNDONE_BEFORE_THE_TEST_ENDS}, id='undone before the test ends'),
            pytest.param({'app/calc.py': _COMPUTED_BRIDGE, 'app/bridge.py': _BRIDGE}, id='by a bridge'),
        ],
    )
    @pytest.mark.parametrize('args', [('-n', '2'), ('--gremlin-prescan-workers=2',)], ids=['xdist', 'two pre-scans'])
    def it_retires_the_verdicts_when_the_tests_run_in_several_processes(
        self, pytester_with_markers: pytest.Pytester, args: tuple[str, ...], files: dict[str, str]
    ) -> None:
        computed = {path: _with_a_computed_directory(source) for path, source in files.items()}
        other = {'tests/test_other.py': 'def test_other():\n    pass\n'}

        _assert_the_change_retires_the_verdicts_once(
            pytester_with_markers, _project(_PLAIN) | computed | other, _ALLOW, *args
        )

    @pytest.mark.parametrize(
        'files',
        [
            pytest.param({'tests/test_calc.py': _WHILE_A_TEST_RUNS}, id='named by a literal'),
            pytest.param(
                {'tests/test_calc.py': _with_a_computed_directory(_UNDONE_BEFORE_THE_TEST_ENDS)},
                id='undone before the test ends, named by a computed string',
            ),
            pytest.param({'app/calc.py': _COMPUTED_BRIDGE, 'app/bridge.py': _BRIDGE}, id='by a bridge'),
        ],
    )
    def it_retires_the_verdicts_a_full_run_wrote_when_one_test_file_is_selected(
        self, pytester_with_markers: pytest.Pytester, files: dict[str, str]
    ) -> None:
        other = {'tests/test_other.py': 'def test_other():\n    pass\n'}
        write(pytester_with_markers, _project(_PLAIN) | files | other)
        cold = run(pytester_with_markers, _TARGETS)
        selected = run(pytester_with_markers, _TARGETS, 'tests/test_calc.py')
        write(pytester_with_markers, _ALLOW)

        warm = run(pytester_with_markers, _TARGETS, 'tests/test_calc.py')

        uncached = run(pytester_with_markers, _TARGETS, 'tests/test_calc.py', cache=False)
        assert (selected.verdicts, selected.hits, selected.misses) == (cold.verdicts, cold.misses, 0)
        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts


@pytest.fixture
def locked_directory(pytester_with_markers: pytest.Pytester) -> Iterator[pytest.Pytester]:
    """A project whose ``.ci`` directory cannot be listed; it is opened again so pytest can remove it."""
    write(pytester_with_markers, _project(_PLAIN) | {'tests/test_calc.py': _WHILE_A_TEST_RUNS})
    (pytester_with_markers.path / '.ci').chmod(0o111)
    yield pytester_with_markers
    (pytester_with_markers.path / '.ci').chmod(0o755)


@pytest.mark.medium
class DescribeAHiddenDirectoryOnTheImportPathThatCannotBeListed:
    pytestmark = needs_mode_bits

    def it_keeps_the_results_out_of_the_cache_and_says_so(self, locked_directory: pytest.Pytester) -> None:
        cold = run(locked_directory, _TARGETS)

        result = locked_directory.runpytest_subprocess(*GREMLIN_ARGS, '--gremlin-cache', _TARGETS)

        output = result.stdout.str() + result.stderr.str()
        assert f'Cache: 0 hits, {cold.misses} misses' in output
        assert '(.ci: Permission denied)' in output


@pytest.mark.medium
class DescribeAHiddenDirectoryTheKeysLeaveOut:
    @pytest.mark.parametrize(
        'edited',
        [
            pytest.param('.ci/unused.py', id='a file no import names, in the directory on the path'),
            pytest.param('.other/unused.py', id='a file no import names, in a directory that is not on the path'),
            pytest.param('.git/limits.py', id='the repository a test names'),
            pytest.param('.venv/limits.py', id='the virtual environment a test names'),
        ],
    )
    def it_keeps_every_verdict_when_a_file_in_it_changes(
        self, pytester_with_markers: pytest.Pytester, edited: str
    ) -> None:
        names = 'IGNORED = [".git", ".venv"]\n'
        files = {'tests/test_calc.py': _WHILE_A_TEST_RUNS + names, '.venv/pyvenv.cfg': '', edited: 'X = 1\n'}
        write(pytester_with_markers, _project(_PLAIN) | files)
        cold = run(pytester_with_markers, _TARGETS)
        write(pytester_with_markers, {edited: 'X = 2\n'})

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)

    def it_keeps_every_verdict_when_no_file_changes_the_import_path_or_computes_a_name(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, _project(_PLAIN.replace('ALLOW\n\n', 'ALLOW  # .ci\n\n')))
        cold = run(pytester_with_markers, _TARGETS)
        write(pytester_with_markers, _ALLOW)

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)

    def it_reruns_the_gremlins_when_a_hidden_directory_off_the_path_holds_a_module_of_an_imported_name(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        # The walk cannot tell which hidden directory a computed string names, so each one of them counts.
        files = {'tests/test_calc.py': _WHILE_A_TEST_RUNS, '.other/limits.py': 'X = 1\n'}
        write(pytester_with_markers, _project(_PLAIN) | files)
        cold = run(pytester_with_markers, _TARGETS)
        write(pytester_with_markers, {'.other/limits.py': 'X = 2\n'})

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, 0, cold.misses)


@pytest.mark.medium
class DescribeAVisibleDirectoryOnTheImportPath:
    def it_retires_the_verdicts_once_when_a_module_in_it_changes(self, pytester_with_markers: pytest.Pytester) -> None:
        files = {'ci/limits.py': 'ALLOW = False\n', 'tests/test_calc.py': _WHILE_A_TEST_RUNS.replace('.ci', 'ci')}

        _assert_the_change_retires_the_verdicts_once(
            pytester_with_markers, _project(_PLAIN) | files, {'ci/limits.py': 'ALLOW = True\n'}
        )
