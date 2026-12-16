"""Every test that runs a child pytest in a subprocess makes that child write UTF-8.

On Windows a ``pytester.runpytest_subprocess`` child prints pytest-test-categories' bullet in cp1252, and the
parent then fails with ``UnicodeDecodeError ... byte 0x95``. The ``utf8_child_output`` fixture sets
``PYTHONIOENCODING``, but only a test that asks for it is covered, so this guard parses every module under
``tests/`` and names each ``runpytest_subprocess`` call the fixture does not reach.

A call is covered when the fixture is requested at module level (``pytestmark``), on an enclosing class
(decorator or ``pytestmark``), or on an enclosing function (decorator or parameter). A helper module that is not a
test module (``rerun_samples.py``) cannot request a fixture, so each test module that imports it must request the
fixture at module level.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parents[1]
FIXTURE_NAME = 'utf8_child_output'
SUBPROCESS_RUNNER = 'runpytest_subprocess'

MODULE_MARK = "import pytest\npytestmark = pytest.mark.usefixtures('utf8_child_output')\n"
MODULE_MARK_IN_LIST = "import pytest\npytestmark = [pytest.mark.medium, pytest.mark.usefixtures('utf8_child_output')]\n"
RUN = "def it_runs(pytester):\n    pytester.runpytest_subprocess('-q')\n"
RUN_IN_CLASS_METHOD = (
    "class DescribeRun:\n    def it_runs(self, pytester):\n        pytester.runpytest_subprocess('-q')\n"
)
RUN_IN_NESTED_FUNCTION = (
    "def it_runs(pytester):\n    def run():\n        return pytester.runpytest_subprocess('-q')\n    run()\n"
)
HELPER_IMPORT = 'from rerun_samples import run_gremlins\n'
PACKAGE_HELPER_IMPORT = 'from tests.rerun_samples import run_gremlins\n'

UNCOVERED_MODULES = {
    'a bare function': RUN,
    'a method of an unmarked class': RUN_IN_CLASS_METHOD,
    'a nested function in an unmarked function': RUN_IN_NESTED_FUNCTION,
    'a mark that names another fixture': "import pytest\npytestmark = pytest.mark.usefixtures('tmp_path')\n" + RUN,
    'a fixture defined locally under another name': (
        'import pytest\n@pytest.fixture(autouse=True)\ndef _utf8_child_output(monkeypatch):\n    pass\n' + RUN
    ),
    'an importer of a runner helper with only a function-level mark': (
        HELPER_IMPORT
        + "import pytest\n@pytest.mark.usefixtures('utf8_child_output')\ndef it_runs(pytester):\n    pass\n"
    ),
}
COVERED_MODULES = {
    'a module-level mark': MODULE_MARK + RUN,
    'a module-level mark in a list': MODULE_MARK_IN_LIST + RUN,
    'a module-level mark on a class method': MODULE_MARK + RUN_IN_CLASS_METHOD,
    'a decorator on the function': "import pytest\n@pytest.mark.usefixtures('utf8_child_output')\n" + RUN,
    'a decorator on the class': "import pytest\n@pytest.mark.usefixtures('utf8_child_output')\n" + RUN_IN_CLASS_METHOD,
    'a class-level pytestmark': (
        "import pytest\nclass DescribeRun:\n    pytestmark = pytest.mark.usefixtures('utf8_child_output')\n"
        "    def it_runs(self, pytester):\n        pytester.runpytest_subprocess('-q')\n"
    ),
    'a parameter on the function': (
        "def it_runs(pytester, utf8_child_output):\n    pytester.runpytest_subprocess('-q')\n"
    ),
    'a parameter on the enclosing function of a nested call': (
        'def it_runs(pytester, utf8_child_output):\n    def run():\n'
        "        return pytester.runpytest_subprocess('-q')\n"
        '    run()\n'
    ),
    'a module without a subprocess run': "def it_runs(pytester):\n    pytester.runpytest('-q')\n",
    'a module that only names the runner in text': "NOTE = 'runpytest_subprocess'\n",
    'an importer of a runner helper with a module-level mark': MODULE_MARK + HELPER_IMPORT,
    'a package importer of a runner helper with a module-level mark': MODULE_MARK + PACKAGE_HELPER_IMPORT,
    'a module that does not import the helper': 'from other import run_gremlins\n',
}


def _requests_fixture(node: ast.AST) -> bool:
    """Whether ``node`` holds a ``usefixtures('utf8_child_output')`` call."""
    return any(
        isinstance(call, ast.Call)
        and isinstance(call.func, ast.Attribute)
        and call.func.attr == 'usefixtures'
        and any(isinstance(arg, ast.Constant) and arg.value == FIXTURE_NAME for arg in call.args)
        for call in ast.walk(node)
    )


def _has_pytestmark_requesting_fixture(body: list[ast.stmt]) -> bool:
    return any(
        isinstance(statement, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == 'pytestmark' for target in statement.targets)
        and _requests_fixture(statement.value)
        for statement in body
    )


def _scope_requests_fixture(scope: ast.AST) -> bool:
    if isinstance(scope, ast.Module | ast.ClassDef) and _has_pytestmark_requesting_fixture(scope.body):
        return True
    if isinstance(scope, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef) and any(
        _requests_fixture(decorator) for decorator in scope.decorator_list
    ):
        return True
    if isinstance(scope, ast.FunctionDef | ast.AsyncFunctionDef):
        arguments = scope.args
        return FIXTURE_NAME in {
            argument.arg for argument in (*arguments.posonlyargs, *arguments.args, *arguments.kwonlyargs)
        }
    return False


def _subprocess_run_lines(tree: ast.Module) -> list[int]:
    """Line numbers of the ``runpytest_subprocess`` calls whose enclosing scopes do not request the fixture."""
    uncovered: list[int] = []

    def visit(node: ast.AST, covered: bool) -> None:
        for child in ast.iter_child_nodes(node):
            child_covered = covered or _scope_requests_fixture(child)
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == SUBPROCESS_RUNNER
                and not child_covered
            ):
                uncovered.append(child.lineno)
            visit(child, child_covered)

    visit(tree, _scope_requests_fixture(tree))
    return uncovered


def _imported_modules(tree: ast.Module) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names.add(node.module)
        elif isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
    return names


def _runner_helper_names(sources: dict[Path, str]) -> set[str]:
    """Module names of the non-test modules that call ``runpytest_subprocess``."""
    return {
        path.stem
        for path, source in sources.items()
        if not path.name.startswith('test_') and SUBPROCESS_RUNNER in source and _calls_runner(ast.parse(source))
    }


def _calls_runner(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == SUBPROCESS_RUNNER
        for node in ast.walk(tree)
    )


def offending_modules(sources: dict[Path, str]) -> list[str]:
    """Name each module whose ``runpytest_subprocess`` calls, or whose runner-helper imports, lack the fixture."""
    helpers = _runner_helper_names(sources)
    offenders: list[str] = []
    for path, source in sorted(sources.items()):
        tree = ast.parse(source)
        if path.name.startswith('test_'):
            lines = _subprocess_run_lines(tree)
            imports_helper = any(name.rpartition('.')[2] in helpers for name in _imported_modules(tree))
            if imports_helper and not _scope_requests_fixture(tree):
                lines = [*lines, 1]
            offenders.extend(f'{path}:{line}' for line in lines)
    return offenders


def _helper_and_test_sources(test_source: str) -> dict[Path, str]:
    helper = Path('rerun_samples.py')
    return {
        helper: f'def run_gremlins(pytester):\n    return pytester.{SUBPROCESS_RUNNER}()\n',
        Path('test_x.py'): test_source,
    }


@pytest.mark.small
class DescribeUtf8ChildOutputGuardOnSyntheticModules:
    @pytest.mark.parametrize('source', UNCOVERED_MODULES.values(), ids=UNCOVERED_MODULES.keys())
    def it_flags_a_module_whose_subprocess_run_the_fixture_does_not_reach(self, source: str) -> None:
        assert offending_modules(_helper_and_test_sources(source)) == [
            'test_x.py:' + str(_first_offending_line(source))
        ]

    @pytest.mark.parametrize('source', COVERED_MODULES.values(), ids=COVERED_MODULES.keys())
    def it_accepts_a_module_whose_subprocess_run_the_fixture_reaches(self, source: str) -> None:
        assert offending_modules(_helper_and_test_sources(source)) == []

    def it_names_every_offending_module(self) -> None:
        sources = {Path('test_a.py'): RUN, Path('test_b.py'): RUN, Path('test_c.py'): MODULE_MARK + RUN}

        assert offending_modules(sources) == ['test_a.py:2', 'test_b.py:2']


def _first_offending_line(source: str) -> int:
    helper_import_only = HELPER_IMPORT in source and SUBPROCESS_RUNNER not in source
    if helper_import_only:
        return 1
    return _subprocess_run_lines(ast.parse(source))[0]


@pytest.mark.medium
class DescribeUtf8ChildOutputGuardOnTheTestSuite:
    def it_finds_the_test_modules_to_check(self) -> None:
        assert len(_suite_sources()) > 100

    def it_finds_the_modules_that_run_a_subprocess(self) -> None:
        assert 'rerun_samples' in _runner_helper_names(_suite_sources())

    def it_requests_utf8_child_output_for_every_subprocess_pytest_run(self) -> None:
        offenders = offending_modules(_suite_sources())

        assert offenders == [], f'add pytestmark = pytest.mark.usefixtures({FIXTURE_NAME!r}) to: ' + ', '.join(
            sorted({offender.rpartition(':')[0] for offender in offenders})
        )


def _suite_sources() -> dict[Path, str]:
    return {
        path.relative_to(TESTS_DIR.parent): path.read_text(encoding='utf-8') for path in sorted(TESTS_DIR.rglob('*.py'))
    }
