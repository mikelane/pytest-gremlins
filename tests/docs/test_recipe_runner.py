"""Running a recipe fails when a command exits wrongly or the shown output is not printed."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from .recipes import (
    ExpectOutput,
    Recipe,
    RecipeError,
    RunCommands,
    WriteFile,
    fixture_project_names,
    run_recipe,
)

if TYPE_CHECKING:
    from pathlib import Path

PRINT_APP = ('python', 'app.py')


def _recipe(*steps: WriteFile | RunCommands | ExpectOutput) -> Recipe:
    return Recipe(name='demo', steps=steps)


@pytest.mark.medium
class DescribeRunRecipe:
    """A recipe runs in a copy of its fixture project, with the page's files written over it."""

    def it_runs_the_page_files_on_top_of_the_fixture_project(self, tmp_path: Path) -> None:
        fixture = tmp_path / 'fixture'
        fixture.mkdir()
        (fixture / 'helper.py').write_text('GREETING = "hello"\n', encoding='utf-8')
        recipe = _recipe(
            WriteFile(path='app.py', text='from helper import GREETING\nprint(GREETING)\n', append=False),
            RunCommands(commands=(PRINT_APP,), exit_code=0),
            ExpectOutput(lines=('hello',), rerun=False),
        )

        run_recipe(recipe, fixture, tmp_path / 'project', sys.executable)

    def it_adds_an_appended_block_to_the_end_of_the_file(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='print("one")\n', append=False),
            WriteFile(path='app.py', text='print("two")\n', append=True),
            RunCommands(commands=(PRINT_APP,), exit_code=0),
            ExpectOutput(lines=('one', 'two'), rerun=False),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_fails_when_a_command_exits_with_another_code(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='raise SystemExit(3)\n', append=False),
            RunCommands(commands=(PRINT_APP,), exit_code=0),
        )

        with pytest.raises(RecipeError, match='exited with 3, expected 0'):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_accepts_the_nonzero_exit_code_the_marker_expects(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='raise SystemExit(2)\n', append=False),
            RunCommands(commands=(PRINT_APP,), exit_code=2),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_fails_when_a_shown_line_is_not_printed(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='print("actual")\n', append=False),
            RunCommands(commands=(PRINT_APP,), exit_code=0),
            ExpectOutput(lines=('expected',), rerun=False),
        )

        with pytest.raises(RecipeError, match="'expected' was not printed"):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_repeats_the_last_run_for_an_output_marked_rerun(self, tmp_path: Path) -> None:
        counter = 'from pathlib import Path\np = Path("n")\nn = int(p.read_text()) + 1 if p.exists() else 1\n'
        recipe = _recipe(
            WriteFile(path='app.py', text=f'{counter}p.write_text(str(n))\nprint(f"run {{n}}")\n', append=False),
            RunCommands(commands=(PRINT_APP,), exit_code=0),
            ExpectOutput(lines=('run 2',), rerun=True),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_runs_pytest_with_the_given_interpreter(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='test_app.py', text='def test_ok():\n    assert True\n', append=False),
            RunCommands(commands=(('pytest', '-q', '-p', 'no:cacheprovider'),), exit_code=0),
            ExpectOutput(lines=('1 passed in 0.00s',), rerun=False),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    @pytest.mark.parametrize(
        'variable',
        [
            'ACTIVE_GREMLIN',
            'COVERAGE_PROCESS_START',
            'COV_CORE_SOURCE',
            'GREMLIN_ROOTDIR',
            'PYTEST_GREMLINS_SOURCES_FILE',
            'PYTEST_PLUGINS',
            'PYTHONPATH',
        ],
    )
    def it_keeps_the_outer_run_variables_out_of_the_recipe_commands(
        self, variable: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(variable, 'leaked')
        recipe = _recipe(
            WriteFile(path='app.py', text=f'import os\nprint(os.environ.get("{variable}", "unset"))\n', append=False),
            RunCommands(commands=(PRINT_APP,), exit_code=0),
            ExpectOutput(lines=('unset',), rerun=False),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_refuses_a_command_that_is_not_pytest_or_python(self, tmp_path: Path) -> None:
        recipe = _recipe(RunCommands(commands=(('open', 'htmlcov/index.html'),), exit_code=0))

        with pytest.raises(RecipeError, match="runs only pytest and python, not 'open'"):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_fails_when_output_is_expected_before_any_run(self, tmp_path: Path) -> None:
        recipe = _recipe(ExpectOutput(lines=('anything',), rerun=False))

        with pytest.raises(RecipeError, match='before any run'):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)


@pytest.mark.medium
class DescribeFixtureProjectNames:
    """Each directory under the fixture root is a recipe's project, except what Python writes there itself."""

    def it_ignores_the_bytecode_cache_of_the_fixture_root_conftest(self, tmp_path: Path) -> None:
        (tmp_path / 'tdd').mkdir()
        (tmp_path / '__pycache__').mkdir()
        (tmp_path / 'conftest.py').write_text('', encoding='utf-8')

        assert fixture_project_names(tmp_path) == {'tdd'}


def _empty_fixture(tmp_path: Path) -> Path:
    fixture = tmp_path / 'fixture'
    fixture.mkdir()
    return fixture
