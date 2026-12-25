"""A cached verdict retires when a source file the gremlin's tests import changes (#1302).

Each case writes a cache with a cold run, edits a source file the mutated file depends on so that a verdict
changes, and checks that the warm run reports what a run without the cache reports.
"""

from __future__ import annotations

import pytest

from tests.cache.source_reach_runs import (
    run,
    write,
)

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_LIMIT_300 = 'def limit():\n    return 300\n'
_LIMIT_20 = 'def limit():\n    return 20\n'
_OVER = 'from pkg import b\n\n\ndef over(x):\n    return x > b.limit()\n'
_TEST_OVER = 'from pkg.a import over\n\n\ndef test_not_over():\n    assert over(20) is False\n'


_FLAG_FALSE = 'def flag():\n    return False\n'
_FLAG_TRUE = 'def flag():\n    return True\n'
_LIMIT_FIXTURE_PLUGIN = """
import pytest

from pkg import b


@pytest.fixture
def limit():
    return b.limit()
"""
_TEST_OVER_WITH_FIXTURE = """
from pkg.a import over


def test_not_over(limit):
    assert over(20, limit) is False
"""
_LIMIT_FIXTURE_FROM_TOOLS = (
    'import pytest\n\nfrom tools import limits\n\n\n@pytest.fixture\ndef limit():\n    return limits.LIMIT\n'
)
_TOOLS_PLUGIN_PROJECT = {
    'pytest.ini': '[pytest]\npythonpath = .\naddopts = -p tools.fixtures\n',
    'pkg/__init__.py': '',
    'pkg/a.py': 'def over(x, limit):\n    return x > limit\n',
    'tools/__init__.py': '',
    'tools/limits.py': 'LIMIT = 300\n',
    'tools/fixtures.py': _LIMIT_FIXTURE_FROM_TOOLS,
    'tests/test_a.py': _TEST_OVER_WITH_FIXTURE,
}
_TEST_READING_THE_LIMIT = 'from tools import limits\n\n\ndef test_limit():\n    assert limits.LIMIT > 0\n'
_TEST_LOADING_A_UNSEEN = """
import importlib

load = getattr(importlib, 'import_module')


def test_not_over():
    assert load('pkg.a').over(20) is False
"""
_OVER_THROUGH_A_COMPUTED_NAME = """
import importlib

_NAME = '.'.join(['pkg', 'b'])


def over(x):
    return x > importlib.import_module(_NAME).limit()
"""
_OVER_ONLY_WHEN_MUTATED = """
def over(x):
    if x > 100:
        from pkg import b

        return b.flag()
    return False
"""

_DEPENDENCY_PATHS = [
    pytest.param(
        {
            'pkg/__init__.py': '',
            'pkg/b.py': _LIMIT_300,
            'pkg/c.py': 'from pkg import b\n\n\ndef limit():\n    return b.limit()\n',
            'pkg/a.py': 'from pkg import c\n\n\ndef over(x):\n    return x > c.limit()\n',
            'tests/test_a.py': _TEST_OVER,
        },
        'pkg',
        {'pkg/b.py': _LIMIT_20},
        id='a chain through another module',
    ),
    pytest.param(
        {
            'pkg/__init__.py': '',
            'pkg/b.py': _LIMIT_300,
            'pkg/a.py': 'from . import b\n\n\ndef over(x):\n    return x > b.limit()\n',
            'tests/test_a.py': _TEST_OVER,
        },
        'pkg',
        {'pkg/b.py': _LIMIT_20},
        id='a relative import',
    ),
    pytest.param(
        {
            'pkg/__init__.py': '',
            'pkg/b.py': _LIMIT_300,
            'pkg/a.py': 'def over(x):\n    from pkg import b\n\n    return x > b.limit()\n',
            'tests/test_a.py': _TEST_OVER,
        },
        'pkg',
        {'pkg/b.py': _LIMIT_20},
        id='an import inside a function body',
    ),
    pytest.param(
        {
            'pkg/__init__.py': '',
            'pkg/b.py': 'LIMIT = 300\n',
            'pkg/a.py': 'from pkg.b import LIMIT\n\n\ndef over(x):\n    return x > LIMIT\n',
            'tests/test_a.py': _TEST_OVER,
        },
        'pkg',
        {'pkg/b.py': 'LIMIT = 20\n'},
        id='a constant assigned at module level',
    ),
    pytest.param(
        {
            'pkg/__init__.py': 'LIMIT = 300\n',
            'pkg/a.py': "import sys\n\n\ndef over(x):\n    return x > sys.modules['pkg'].LIMIT\n",
            'tests/test_a.py': _TEST_OVER,
        },
        'pkg/a.py',
        {'pkg/__init__.py': 'LIMIT = 20\n'},
        id='a package __init__.py that sets the value',
    ),
    pytest.param(
        {'pkg/__init__.py': '', 'pkg/b.py': _LIMIT_300, 'pkg/a.py': _OVER, 'tests/test_a.py': _TEST_OVER},
        'pkg/a.py',
        {'pkg/b.py': _LIMIT_20},
        id='a dependency outside the targets',
    ),
    pytest.param(
        {
            'pytest.ini': '[pytest]\npythonpath = src\n',
            'src/pkg/__init__.py': '',
            'src/pkg/b.py': _LIMIT_300,
            'src/pkg/a.py': _OVER,
            'tests/test_a.py': _TEST_OVER,
        },
        'src/pkg',
        {'src/pkg/b.py': _LIMIT_20},
        id='a src layout on the ini pythonpath',
    ),
    pytest.param(
        {
            'pkg/__init__.py': '',
            'pkg/b.py': _LIMIT_300,
            'pkg/a.py': _OVER_THROUGH_A_COMPUTED_NAME,
            'tests/test_a.py': _TEST_OVER,
            'tests/test_b.py': 'from pkg import b\n\n\ndef test_limit():\n    assert b.limit() > 0\n',
        },
        'pkg/a.py',
        {'pkg/b.py': _LIMIT_20},
        id='importlib.import_module with a computed name',
    ),
    pytest.param(
        {
            'pkg/__init__.py': '',
            'pkg/b.py': _FLAG_FALSE,
            'pkg/a.py': _OVER_ONLY_WHEN_MUTATED,
            'tests/test_a.py': _TEST_OVER,
        },
        'pkg',
        {'pkg/b.py': _FLAG_TRUE},
        id='a branch only the gremlin takes',
    ),
    pytest.param(
        {
            'pytest.ini': '[pytest]\naddopts = -p tests.fixtures_plugin\n',
            'pkg/__init__.py': '',
            'pkg/b.py': _LIMIT_300,
            'pkg/a.py': 'def over(x, limit):\n    return x > limit\n',
            'tests/fixtures_plugin.py': _LIMIT_FIXTURE_PLUGIN,
            'tests/test_a.py': _TEST_OVER_WITH_FIXTURE,
        },
        'pkg',
        {'pkg/b.py': _LIMIT_20},
        id='a helper in the test root that no test imports',
    ),
    pytest.param(
        {
            'pkg/__init__.py': '',
            'pkg/b.py': _LIMIT_300,
            'pkg/a.py': _OVER,
            'tests/test_a.py': _TEST_LOADING_A_UNSEEN,
        },
        'pkg',
        {'pkg/b.py': _LIMIT_20},
        id='a target that no test imports',
    ),
    pytest.param(
        {
            'pkg/__init__.py': '',
            'pkg/b.py': _LIMIT_300,
            'pkg/a.py': _OVER,
            'tests/test_a.py': _TEST_LOADING_A_UNSEEN,
            'tests/test_imports.py': 'import pkg.a\n\n\ndef test_imports():\n    assert pkg.a\n',
        },
        'pkg',
        {'pkg/b.py': _LIMIT_20},
        id='a target its covering test does not import',
    ),
    pytest.param(
        {**_TOOLS_PLUGIN_PROJECT},
        'pkg',
        {'tools/limits.py': 'LIMIT = 20\n'},
        id='a -p plugin outside the test root',
    ),
    pytest.param(
        {**_TOOLS_PLUGIN_PROJECT, 'tests/test_b.py': _TEST_READING_THE_LIMIT},
        'pkg',
        {'tools/limits.py': 'LIMIT = 20\n'},
        id='a -p plugin whose import another test imports',
    ),
]


@pytest.mark.medium
class DescribeADependencyReachedAnyWay:
    @pytest.mark.parametrize(('files', 'targets', 'edit'), _DEPENDENCY_PATHS)
    def it_reports_the_verdicts_of_a_run_without_the_cache(
        self, pytester_with_markers: pytest.Pytester, files: dict[str, str], targets: str, edit: dict[str, str]
    ) -> None:
        write(pytester_with_markers, files)
        cold = run(pytester_with_markers, f'--gremlin-targets={targets}')
        write(pytester_with_markers, edit)

        warm = run(pytester_with_markers, f'--gremlin-targets={targets}')
        uncached = run(pytester_with_markers, f'--gremlin-targets={targets}', cache=False)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts


@pytest.fixture
def issue_project(pytester_with_markers: pytest.Pytester) -> pytest.Pytester:
    write(
        pytester_with_markers,
        {'pkg/__init__.py': '', 'pkg/b.py': _LIMIT_300, 'pkg/a.py': _OVER, 'tests/test_a.py': _TEST_OVER},
    )
    return pytester_with_markers


@pytest.mark.medium
class DescribeEditingAnImportedSourceFile:
    def it_names_the_survivor_a_run_without_the_cache_names(self, issue_project: pytest.Pytester) -> None:
        cold = run(issue_project, '--gremlin-targets=pkg')
        write(issue_project, {'pkg/b.py': _LIMIT_20})

        warm = run(issue_project, '--gremlin-targets=pkg')
        uncached = run(issue_project, '--gremlin-targets=pkg', cache=False)

        assert cold.survivors == ['a.py:5 > to >=']
        assert warm.survivors == ['a.py:5 > to <']
        assert warm.verdicts == uncached.verdicts


_UNDER = 'def under(x):\n    return x < 5\n'
_TEST_UNDER = 'from pkg.other import under\n\n\ndef test_under():\n    assert under(4) is True\n'
_FLAT_PROJECT = {
    'pkg/__init__.py': '',
    'pkg/b.py': _LIMIT_300,
    'pkg/a.py': _OVER,
    'pkg/other.py': _UNDER,
    'tests/test_a.py': _TEST_OVER,
    'tests/test_other.py': _TEST_UNDER,
}
_SRC_PROJECT = {
    'pytest.ini': '[pytest]\npythonpath = src\n',
    'src/pkg/__init__.py': '',
    'src/pkg/b.py': _LIMIT_300,
    'src/pkg/a.py': _OVER,
    'src/pkg/other.py': _UNDER,
    'tests/test_a.py': _TEST_OVER,
    'tests/test_other.py': _TEST_UNDER,
}
_LAYOUTS = [
    pytest.param(_FLAT_PROJECT, 'pkg', id='a flat layout'),
    pytest.param(_SRC_PROJECT, 'src/pkg', id='a src layout on the ini pythonpath'),
]


_TWO_TEST_ROOTS = {
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    'pkg/__init__.py': '',
    'pkg/a.py': 'def over(x):\n    return x > 30\n',
    'pkg/b.py': 'def under(x):\n    return x < 5\n',
    'tests/test_a.py': 'from pkg.a import over\n\n\ndef test_not_over():\n    assert over(20) is False\n',
    'itests/test_b.py': 'from pkg.b import under\n\n\ndef test_under():\n    assert under(1) and not under(5)\n',
}


@pytest.mark.medium
class DescribeAnEditNoGremlinDependsOn:
    def it_serves_the_other_file_s_gremlins_from_the_cache(self, pytester_with_markers: pytest.Pytester) -> None:
        write(pytester_with_markers, _FLAT_PROJECT)
        run(pytester_with_markers, '--gremlin-targets=pkg')
        write(pytester_with_markers, {'pkg/other.py': 'def under(x):\n    return x < 6\n'})

        warm = run(pytester_with_markers, '--gremlin-targets=pkg')

        assert (warm.hits, warm.misses) == (2, 2)


@pytest.mark.medium
class DescribeANarrowerTestSelection:
    def it_serves_the_selected_tests_gremlins_from_a_full_run_s_cache(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, _FLAT_PROJECT)
        run(pytester_with_markers, '--gremlin-targets=pkg')

        narrow = run(pytester_with_markers, '--gremlin-targets=pkg', 'tests/test_a.py')

        assert (narrow.hits, narrow.misses) == (2, 2)

    def it_serves_a_full_run_s_verdicts_when_another_test_root_is_left_out(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, _TWO_TEST_ROOTS)
        run(pytester_with_markers, '--gremlin-targets=pkg', 'tests', 'itests')

        narrow = run(pytester_with_markers, '--gremlin-targets=pkg', 'tests')

        assert narrow.hits == 2

    def it_leaves_the_full_run_s_cache_whole(self, pytester_with_markers: pytest.Pytester) -> None:
        write(pytester_with_markers, _FLAT_PROJECT)
        cold = run(pytester_with_markers, '--gremlin-targets=pkg')
        run(pytester_with_markers, '--gremlin-targets=pkg', 'tests/test_a.py')

        full = run(pytester_with_markers, '--gremlin-targets=pkg')

        assert (full.hits, full.misses) == (cold.misses, 0)


@pytest.mark.medium
class DescribeAnUnchangedProject:
    @pytest.mark.parametrize(('files', 'targets'), _LAYOUTS)
    def it_serves_every_gremlin_from_the_cache(
        self, pytester_with_markers: pytest.Pytester, files: dict[str, str], targets: str
    ) -> None:
        write(pytester_with_markers, files)
        cold = run(pytester_with_markers, f'--gremlin-targets={targets}')

        warm = run(pytester_with_markers, f'--gremlin-targets={targets}')

        assert (warm.hits, warm.misses) == (cold.misses, 0)

    @pytest.mark.parametrize(('files', 'targets'), _LAYOUTS)
    def it_serves_every_gremlin_from_a_cache_written_without_xdist_when_run_with_xdist(
        self, pytester_with_markers: pytest.Pytester, files: dict[str, str], targets: str
    ) -> None:
        write(pytester_with_markers, files)
        cold = run(pytester_with_markers, f'--gremlin-targets={targets}')

        warm = run(pytester_with_markers, f'--gremlin-targets={targets}', '-n', '2')

        assert (warm.hits, warm.misses) == (cold.misses, 0)


_SITE_CUSTOMIZE = 'import site\n\nsite.addsitedir({site_dir!r})\n'
_EDITABLE_FINDER = """
from importlib.machinery import PathFinder
import sys


class _EditableFinder:
    @classmethod
    def find_spec(cls, fullname, path=None, target=None):
        if fullname == 'pkg':
            return PathFinder.find_spec(fullname, [{src!r}])
        return None


def install():
    sys.meta_path.append(_EditableFinder)
"""
_TEST_OVER_THE_LIMIT_IT_IMPORTS = """
from pkg import b
from pkg.a import over


def test_not_over():
    assert over(20, b.limit()) is False
"""
_EDITABLE_PROJECT = {
    'src/pkg/__init__.py': '',
    'src/pkg/b.py': _LIMIT_300,
    'src/pkg/a.py': 'def over(x, limit):\n    return x > limit\n',
    'tests/test_a.py': _TEST_OVER_THE_LIMIT_IT_IMPORTS,
}


def _install_editable(project: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, pth_line: str) -> None:
    """Put ``src`` on the import path the way an editable install does: a ``.pth`` file in a site directory."""
    site_dir = project.path.parent / f'{project.path.name}-editable-site'
    startup_dir = project.path.parent / f'{project.path.name}-editable-startup'
    site_dir.mkdir()
    startup_dir.mkdir()
    (site_dir / '_editable_pkg.pth').write_text(pth_line, encoding='utf-8')
    (site_dir / '_editable_finder.py').write_text(
        _EDITABLE_FINDER.format(src=str(project.path / 'src')), encoding='utf-8'
    )
    (startup_dir / 'sitecustomize.py').write_text(_SITE_CUSTOMIZE.format(site_dir=str(site_dir)), encoding='utf-8')
    monkeypatch.setenv('PYTHONPATH', str(startup_dir))


@pytest.mark.medium
class DescribeASrcLayoutThroughAnEditableInstall:
    @pytest.mark.parametrize(
        'pth_line',
        [
            pytest.param('{src}\n', id='a path entry'),
            pytest.param('import _editable_finder; _editable_finder.install()\n', id='a finder'),
        ],
    )
    def it_reports_the_verdicts_of_a_run_without_the_cache(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, pth_line: str
    ) -> None:
        write(pytester_with_markers, _EDITABLE_PROJECT)
        _install_editable(pytester_with_markers, monkeypatch, pth_line.format(src=pytester_with_markers.path / 'src'))
        cold = run(pytester_with_markers, '--gremlin-targets=src/pkg/a.py')
        write(pytester_with_markers, {'src/pkg/b.py': _LIMIT_20})

        warm = run(pytester_with_markers, '--gremlin-targets=src/pkg/a.py')
        uncached = run(pytester_with_markers, '--gremlin-targets=src/pkg/a.py', cache=False)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts

    @pytest.mark.parametrize(
        'pth_line',
        [
            pytest.param('{src}\n', id='a path entry'),
            pytest.param('import _editable_finder; _editable_finder.install()\n', id='a finder'),
        ],
    )
    def it_serves_every_gremlin_from_a_cache_written_without_xdist_when_run_with_xdist(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, pth_line: str
    ) -> None:
        write(pytester_with_markers, _EDITABLE_PROJECT)
        _install_editable(pytester_with_markers, monkeypatch, pth_line.format(src=pytester_with_markers.path / 'src'))
        cold = run(pytester_with_markers, '--gremlin-targets=src/pkg/a.py')

        warm = run(pytester_with_markers, '--gremlin-targets=src/pkg/a.py', '-n', '2')

        assert (warm.hits, warm.misses) == (cold.misses, 0)


_TEST_INSERTING_SCRIPTS = (
    'import pathlib\nimport sys\n\nsys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "scripts"))\n\n'
    'from limits import LIMIT\n\nfrom pkg.a import over\n\n\n'
    'def test_not_over():\n    assert over(20, LIMIT) is False\n'
)
_CONFTEST_INSERTING_LIBS = (
    'import pathlib\nimport sys\n\nroot = pathlib.Path(__file__).parents[2]\n'
    'sys.path.insert(0, str(root / "libs"))\nsys.path.insert(0, str(root))\n'
)
_TEST_IMPORTING_LIMITS = (
    'from limits import LIMIT\n\nfrom pkg.a import over\n\n\n'
    'def test_not_over():\n    assert over(20, LIMIT) is False\n'
)
_PATH_ENTRY_PROJECTS = [
    pytest.param(
        {
            'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
            'pkg/__init__.py': '',
            'pkg/a.py': 'def over(x, limit):\n    return x > limit\n',
            'scripts/limits.py': 'LIMIT = 300\n',
            'tests/test_a.py': _TEST_INSERTING_SCRIPTS,
        },
        {'scripts/limits.py': 'LIMIT = 20\n'},
        id='a test file that inserts a sys.path entry',
    ),
    pytest.param(
        {
            'pyproject.toml': '[tool.pytest.ini_options]\ntestpaths = ["tests"]\n',
            'pkg/__init__.py': '',
            'pkg/a.py': 'def over(x, limit):\n    return x > limit\n',
            'libs/limits.py': 'LIMIT = 300\n',
            'tests/sub/conftest.py': _CONFTEST_INSERTING_LIBS,
            'tests/sub/test_a.py': _TEST_IMPORTING_LIMITS,
        },
        {'libs/limits.py': 'LIMIT = 20\n'},
        id='a nested conftest that inserts a sys.path entry',
    ),
]
_PRESCAN_MODES = [
    pytest.param((), id='a serial pre-scan'),
    pytest.param(('--gremlin-prescan-workers=2',), id='a sharded pre-scan'),
    pytest.param(('-n', '2'), id='an xdist session'),
]


@pytest.mark.medium
class DescribeAModuleATestPutsOnTheImportPath:
    @pytest.mark.parametrize('mode', _PRESCAN_MODES)
    @pytest.mark.parametrize(('files', 'edit'), _PATH_ENTRY_PROJECTS)
    def it_reports_the_verdicts_of_a_run_without_the_cache(
        self,
        pytester_with_markers: pytest.Pytester,
        files: dict[str, str],
        edit: dict[str, str],
        mode: tuple[str, ...],
    ) -> None:
        write(pytester_with_markers, files)
        cold = run(pytester_with_markers, '--gremlin-targets=pkg', *mode)
        write(pytester_with_markers, edit)

        warm = run(pytester_with_markers, '--gremlin-targets=pkg', *mode)
        uncached = run(pytester_with_markers, '--gremlin-targets=pkg', *mode, cache=False)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts


def _test_importing_a_module_written_to(directory: str, module: str) -> str:
    return (
        'import pathlib\nimport sys\nimport tempfile\n\nfrom pkg.a import over\n\n\n'
        'def test_not_over(tmp_path):\n'
        f'    where = pathlib.Path({directory})\n'
        f"    (where / '{module}.py').write_text('LIMIT = 300\\n')\n"
        '    sys.path.insert(0, str(where))\n'
        f'    import {module}\n\n'
        f'    assert over(20, {module}.LIMIT) is False\n'
    )


_WRITTEN_MODULE_DIRECTORIES = [
    pytest.param(_test_importing_a_module_written_to('tmp_path', 'gen_1302'), id='tmp_path'),
    pytest.param(_test_importing_a_module_written_to('tempfile.mkdtemp()', 'gen_1302'), id='tempfile.mkdtemp'),
]
_WRITTEN_MODULE_MODES = [
    pytest.param((), id='a serial pre-scan'),
    pytest.param(('--gremlin-prescan-workers=2',), id='a sharded pre-scan'),
]
_GONE_BY_SESSION_END = (
    'import pathlib\nimport sys\nimport tempfile\n\nfrom pkg.a import over\n\n\n'
    'def test_not_over():\n'
    '    with tempfile.TemporaryDirectory() as where:\n'
    "        (pathlib.Path(where) / 'gone_1302.py').write_text('LIMIT = 300\\n')\n"
    '        sys.path.insert(0, where)\n'
    '        import gone_1302\n\n'
    '    assert over(20, gone_1302.LIMIT) is False\n'
)
_PROJECT_WITH_A_SECOND_TEST = {
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    'pkg/__init__.py': '',
    'pkg/a.py': 'def over(x, limit):\n    return x > limit\n',
    'tests/test_other.py': 'def test_other():\n    assert True\n',
}


@pytest.mark.medium
class DescribeAModuleATestWritesOutsideTheRootdir:
    @pytest.mark.parametrize('mode', _WRITTEN_MODULE_MODES)
    @pytest.mark.parametrize('test_source', _WRITTEN_MODULE_DIRECTORIES)
    def it_serves_every_verdict_from_the_cache_on_a_second_run(
        self, pytester_with_markers: pytest.Pytester, test_source: str, mode: tuple[str, ...]
    ) -> None:
        # pytester's subprocess runs put a fresh basetemp under the rootdir; pytest's own default is outside it.
        outside = pytester_with_markers.path.parent
        write(pytester_with_markers, {**_PROJECT_WITH_A_SECOND_TEST, 'tests/test_a.py': test_source})
        cold = run(pytester_with_markers, '--gremlin-targets=pkg', f'--basetemp={outside / "cold"}', *mode)

        warm = run(pytester_with_markers, '--gremlin-targets=pkg', f'--basetemp={outside / "warm"}', *mode)

        assert (warm.hits, warm.misses) == (cold.misses, 0)

    def it_serves_every_verdict_from_the_cache_when_the_module_is_gone_by_session_end(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, {**_PROJECT_WITH_A_SECOND_TEST, 'tests/test_a.py': _GONE_BY_SESSION_END})
        cold = run(pytester_with_markers, '--gremlin-targets=pkg')

        warm = run(pytester_with_markers, '--gremlin-targets=pkg')

        assert (warm.hits, warm.misses) == (cold.misses, 0)


_TEST_COPYING_A_PROJECT_MODULE = (
    'import pathlib\nimport shutil\nimport sys\n\nfrom pkg.a import over\n\n\n'
    'def test_not_over(tmp_path):\n'
    "    shutil.copy(pathlib.Path(__file__).parents[1] / 'data' / 'plugin_1302.py', tmp_path)\n"
    '    sys.path.insert(0, str(tmp_path))\n'
    '    import plugin_1302\n\n'
    '    assert over(20, plugin_1302.LIMIT) is False\n'
)
_GENERATED_MODULE_IMPORTING_A_HIDDEN_FILE = (
    'import pathlib\nimport sys\n\nfrom pkg.a import over\n\n\n'
    'def test_not_over(tmp_path):\n'
    "    sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'hidden'))\n"
    "    (tmp_path / 'gen_1302.py').write_text('from helper_1302 import LIMIT\\n')\n"
    '    sys.path.insert(0, str(tmp_path))\n'
    '    import gen_1302\n\n'
    '    assert over(20, gen_1302.LIMIT) is False\n'
)
_WRITTEN_MODULE_DEPENDENCIES = [
    pytest.param(
        {'data/plugin_1302.py': 'LIMIT = 300\n', 'tests/test_a.py': _TEST_COPYING_A_PROJECT_MODULE},
        {'data/plugin_1302.py': 'LIMIT = 20\n'},
        id='a project module a test copies outside the rootdir',
    ),
    pytest.param(
        {'hidden/helper_1302.py': 'LIMIT = 300\n', 'tests/test_a.py': _GENERATED_MODULE_IMPORTING_A_HIDDEN_FILE},
        {'hidden/helper_1302.py': 'LIMIT = 20\n'},
        id='a project file only a written module imports',
    ),
]


@pytest.mark.medium
class DescribeWhatAModuleWrittenOutsideTheRootdirDependsOn:
    @pytest.mark.parametrize(('files', 'edit'), _WRITTEN_MODULE_DEPENDENCIES)
    def it_reports_the_verdicts_of_a_run_without_the_cache(
        self, pytester_with_markers: pytest.Pytester, files: dict[str, str], edit: dict[str, str]
    ) -> None:
        write(pytester_with_markers, {**_PROJECT_WITH_A_SECOND_TEST, **files})
        cold = run(pytester_with_markers, '--gremlin-targets=pkg')
        write(pytester_with_markers, edit)

        warm = run(pytester_with_markers, '--gremlin-targets=pkg')
        uncached = run(pytester_with_markers, '--gremlin-targets=pkg', cache=False)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts


_OVER_WITH_A_BRANCH_IMPORT = (
    'def over(x):\n    if x > 100:\n        from limits import flag\n\n        return flag()\n    return False\n'
)
_OVER_WITH_A_BRANCH_STAR_IMPORT = (
    'def over(x):\n    if x > 100:\n        from pkg import bridge\n\n'
    '        return bridge.limits.flag()\n    return False\n'
)
_ALL_NAMING_LIMITS = "__all__ = ['limits']\n"
_TEST_PUTTING_SCRIPTS_ON_THE_PATH = (
    'import pathlib\nimport sys\n\n'
    "sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'scripts'))\n\n"
    'from pkg.a import over\n\n\ndef test_boundary():\n    assert over(100) is False\n'
)
_TEST_PUTTING_OTHER_ON_THE_PATH = (
    'import pathlib\nimport sys\n\n'
    "sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / 'other'))\n\n"
    'import limits\n\n\ndef test_other():\n    assert limits.flag() is False\n'
)
_BRANCH_IMPORT_PROJECT = {
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    'pkg/__init__.py': '',
    'pkg/a.py': _OVER_WITH_A_BRANCH_IMPORT,
    'tests/test_a.py': _TEST_PUTTING_SCRIPTS_ON_THE_PATH,
}
_MODULES_ONLY_A_GREMLIN_IMPORTS = [
    pytest.param(
        {'scripts/limits.py': _FLAG_FALSE},
        {'scripts/limits.py': _FLAG_TRUE},
        id='a module on a path a test adds',
    ),
    pytest.param(
        {'limits.py': _FLAG_FALSE, 'scripts/limits.py': _FLAG_FALSE},
        {'scripts/limits.py': _FLAG_TRUE},
        id='a module that shadows the one the walk finds',
    ),
    pytest.param({}, {'scripts/limits.py': _FLAG_FALSE}, id='a module added after the first run'),
    pytest.param(
        {
            'scripts/limits.py': _FLAG_FALSE,
            'other/limits.py': _FLAG_FALSE,
            'tests/test_other.py': _TEST_PUTTING_OTHER_ON_THE_PATH,
        },
        {'scripts/limits.py': _FLAG_TRUE},
        id='a module whose name the pre-scan loaded from another directory',
    ),
    pytest.param(
        {
            'pkg/a.py': _OVER_WITH_A_BRANCH_STAR_IMPORT,
            'pkg/bridge.py': 'from helpers import *\n',
            'helpers/__init__.py': _ALL_NAMING_LIMITS,
            'helpers/limits.py': _FLAG_FALSE,
            'scripts/helpers/__init__.py': _ALL_NAMING_LIMITS,
            'scripts/helpers/limits.py': _FLAG_FALSE,
        },
        {'scripts/helpers/limits.py': _FLAG_TRUE},
        id='a submodule a star import loads by its package __all__',
    ),
]


@pytest.mark.medium
class DescribeAModuleOnlyAGremlinImports:
    @pytest.mark.parametrize(('files', 'edit'), _MODULES_ONLY_A_GREMLIN_IMPORTS)
    def it_reports_the_verdicts_of_a_run_without_the_cache(
        self, pytester_with_markers: pytest.Pytester, files: dict[str, str], edit: dict[str, str]
    ) -> None:
        write(pytester_with_markers, {**_BRANCH_IMPORT_PROJECT, **files})
        cold = run(pytester_with_markers, '--gremlin-targets=pkg')
        write(pytester_with_markers, edit)

        warm = run(pytester_with_markers, '--gremlin-targets=pkg')
        uncached = run(pytester_with_markers, '--gremlin-targets=pkg', cache=False)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts

    def it_serves_every_verdict_from_the_cache_when_an_optional_import_exists_nowhere(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        optional = 'try:\n    import tomli_1302\nexcept ImportError:\n    tomli_1302 = None\n\n\n'
        write(
            pytester_with_markers,
            {
                **_BRANCH_IMPORT_PROJECT,
                'scripts/limits.py': _FLAG_FALSE,
                'pkg/a.py': optional + _OVER_WITH_A_BRANCH_IMPORT,
            },
        )
        cold = run(pytester_with_markers, '--gremlin-targets=pkg')

        warm = run(pytester_with_markers, '--gremlin-targets=pkg')

        assert (warm.hits, warm.misses) == (cold.misses, 0)
