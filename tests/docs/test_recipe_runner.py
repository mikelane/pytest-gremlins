"""Running a recipe fails when a command exits wrongly or the shown output is not printed."""

from __future__ import annotations

import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from . import recipe_runner
from .docs_facts import DocsFormatError
from .recipe_markers import (
    ExpectOutput,
    Recipe,
    RunCommands,
    WriteFile,
    cookbook_recipes,
)
from .recipe_runner import (
    CHILD_PYTEST_OPTIONS,
    RECIPE_FIXTURES,
    REQUIREMENTS_FILE,
    RecipeError,
    create_recipe_venv,
    fixture_project_names,
    run_recipe,
)

if TYPE_CHECKING:
    from pathlib import Path

RUN_APP_COMMAND = ('python', 'app.py')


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
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('hello',), rerun=False),
        )

        run_recipe(recipe, fixture, tmp_path / 'project', sys.executable)

        assert sorted(path.name for path in fixture.iterdir()) == ['helper.py']

    def it_leaves_the_requirements_file_out_of_the_recipe_project(self, tmp_path: Path) -> None:
        fixture = _empty_fixture(tmp_path)
        (fixture / REQUIREMENTS_FILE).write_text('django\n', encoding='utf-8')
        check = f'from pathlib import Path\nprint(Path("{REQUIREMENTS_FILE}").exists())\n'
        recipe = _recipe(
            WriteFile(path='app.py', text=check, append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('False',), rerun=False),
        )

        run_recipe(recipe, fixture, tmp_path / 'project', sys.executable)

    def it_adds_an_appended_block_to_the_end_of_the_file(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='print("one")\n', append=False),
            WriteFile(path='app.py', text='print("two")\n', append=True),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('one', 'two'), rerun=False),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_fails_when_a_command_exits_with_another_code(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='raise SystemExit(3)\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
        )

        with pytest.raises(RecipeError, match='exited with 3, expected 0'):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_accepts_the_nonzero_exit_code_the_marker_expects(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='raise SystemExit(2)\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=2),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_fails_when_a_shown_line_is_not_printed(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='print("actual")\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('expected',), rerun=False),
        )

        with pytest.raises(RecipeError, match="'expected' was not printed"):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_names_the_page_line_of_a_command_that_exits_with_another_code(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='raise SystemExit(3)\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0, location='page.md:12'),
        )

        with pytest.raises(RecipeError, match=r"^page\.md:12: recipe 'demo': 'python app\.py' exited with 3"):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_names_the_page_line_and_the_command_of_a_shown_line_that_is_not_printed(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text='print("actual")\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('expected',), rerun=False, location='page.md:20'),
        )

        with pytest.raises(RecipeError, match=r"^page\.md:20: .*in page order, by 'python app\.py'"):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_names_the_command_and_shows_its_output_so_far_when_it_times_out(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(recipe_runner, 'COMMAND_TIMEOUT_SECONDS', 1)
        script = 'import time\nprint("started", flush=True)\ntime.sleep(30)\n'
        recipe = _recipe(
            WriteFile(path='app.py', text=script, append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0, location='page.md:7'),
        )

        with pytest.raises(RecipeError, match=r"(?s)^page\.md:7: .*'python app\.py' timed out after 1s.*started"):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_repeats_the_last_run_for_an_output_marked_rerun(self, tmp_path: Path) -> None:
        counter = 'from pathlib import Path\np = Path("n")\nn = int(p.read_text()) + 1 if p.exists() else 1\n'
        recipe = _recipe(
            WriteFile(path='app.py', text=f'{counter}p.write_text(str(n))\nprint(f"run {{n}}")\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('run 2',), rerun=True),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_runs_each_command_of_a_run_block_and_reads_the_output_of_all(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='one.py', text='print("first")\n', append=False),
            WriteFile(path='two.py', text='print("second")\n', append=False),
            RunCommands(commands=(('python', 'one.py'), ('python', 'two.py')), exit_code=0),
            ExpectOutput(lines=('first', 'second'), rerun=False),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_fails_on_the_command_of_a_run_block_that_exits_with_another_code(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='one.py', text='print("first")\n', append=False),
            WriteFile(path='two.py', text='raise SystemExit(4)\n', append=False),
            RunCommands(commands=(('python', 'one.py'), ('python', 'two.py')), exit_code=0),
        )

        with pytest.raises(RecipeError, match=r"'python two\.py' exited with 4"):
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
            'FORCE_COLOR',
            'GREMLIN_ROOTDIR',
            'PYTEST_GREMLINS_SOURCES_FILE',
            'PYTEST_PLUGINS',
            'PYTEST_XDIST_TESTRUNUID',
            'PYTEST_XDIST_WORKER',
            'PYTEST_XDIST_WORKER_COUNT',
            'PYTHONPATH',
        ],
    )
    def it_keeps_the_outer_run_variables_out_of_the_recipe_commands(
        self, variable: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(variable, 'leaked')
        recipe = _recipe(
            WriteFile(path='app.py', text=f'import os\nprint(os.environ.get("{variable}", "unset"))\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('unset',), rerun=False),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_replaces_the_outer_pytest_addopts_with_the_child_options(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_ADDOPTS', '-n auto')
        recipe = _recipe(
            WriteFile(path='app.py', text='import os\nprint(os.environ["PYTEST_ADDOPTS"])\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=(CHILD_PYTEST_OPTIONS,), rerun=False),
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
class DescribeCreateRecipeVenv:
    """A failed or hung virtual environment setup names the recipe and its requirements, not just a command."""

    def it_names_the_recipe_and_the_requirements_file_when_uv_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The fake runs a real failing command with the caller's own options, so a lost check=True lets it pass.
        failing_uv = [sys.executable, '-c', 'import sys; sys.exit("no matching distribution")']
        real_run = subprocess.run

        def fail(
            _command: list[str], *, check: bool, timeout: float, **_options: object
        ) -> subprocess.CompletedProcess[str]:
            return real_run(failing_uv, capture_output=True, text=True, check=check, timeout=timeout)

        monkeypatch.setattr(recipe_runner.subprocess, 'run', fail)
        requirements = tmp_path / 'django' / REQUIREMENTS_FILE

        with pytest.raises(RecipeError, match=r"(?s)recipe 'django'.*recipe-requires\.txt.*no matching distribution"):
            create_recipe_venv(requirements, tmp_path / 'venv')

    def it_names_the_recipe_when_uv_times_out(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        # The fake runs a real hanging command with the caller's own options, so a lost timeout hangs the test.
        hanging_uv = [sys.executable, '-c', 'import time; print("resolving", flush=True); time.sleep(30)']
        real_run = subprocess.run

        def hang(
            _command: list[str], *, check: bool, timeout: float, **_options: object
        ) -> subprocess.CompletedProcess[str]:
            return real_run(hanging_uv, capture_output=True, text=True, check=check, timeout=timeout)

        monkeypatch.setattr(recipe_runner, 'COMMAND_TIMEOUT_SECONDS', 1)
        monkeypatch.setattr(recipe_runner.subprocess, 'run', hang)
        requirements = tmp_path / 'fastapi' / REQUIREMENTS_FILE

        with pytest.raises(RecipeError, match=r"(?s)recipe 'fastapi'.*timed out.*resolving"):
            create_recipe_venv(requirements, tmp_path / 'venv')


@pytest.mark.medium
class DescribeFixtureProjectNames:
    """Each directory under the fixture root is a recipe's project, except what Python writes there itself."""

    def it_ignores_the_bytecode_cache_of_the_fixture_root_conftest(self, tmp_path: Path) -> None:
        (tmp_path / 'tdd').mkdir()
        (tmp_path / '__pycache__').mkdir()
        (tmp_path / 'conftest.py').write_text('', encoding='utf-8')

        assert fixture_project_names(tmp_path) == {'tdd'}


@pytest.mark.medium
class DescribeCookbookRecipes:
    """Recipes are collected from every page by name, and a name belongs to one page only."""

    def it_refuses_a_recipe_name_marked_on_two_pages(self, tmp_path: Path) -> None:
        marked = '<!-- recipe: demo run -->\n```bash\npytest\n```\n'
        first, second = tmp_path / 'one.md', tmp_path / 'two.md'
        first.write_text(marked, encoding='utf-8')
        second.write_text(marked, encoding='utf-8')

        with pytest.raises(DocsFormatError, match=r"two\.md: recipe 'demo' is also marked on another page"):
            cookbook_recipes([first, second])


def _empty_fixture(tmp_path: Path) -> Path:
    fixture = tmp_path / 'fixture'
    fixture.mkdir()
    return fixture


# The pytest-cov page's pyproject.toml, as a docs author might leave it after renaming the source directory.
_PAGE_PYPROJECT = next(
    step
    for step in cookbook_recipes()['pytest-cov'].steps
    if isinstance(step, WriteFile) and step.path == 'pyproject.toml'
).text
_STALE_PYPROJECT = _PAGE_PYPROJECT.replace(
    '[tool.pytest-gremlins]\npaths = ["src"]', '[tool.pytest-gremlins]\npaths = ["source"]'
)


@pytest.mark.medium
class DescribeAGremlinsRunThatMutatesNothing:
    """A page whose gremlins configuration finds no source code shows a broken example."""

    def it_uses_a_pyproject_whose_gremlins_paths_point_nowhere(self) -> None:
        assert _STALE_PYPROJECT != _PAGE_PYPROJECT

    def it_fails_the_recipe_when_pytest_gremlins_finds_no_gremlins(self, tmp_path: Path) -> None:
        recipe = Recipe(
            name='pytest-cov',
            steps=(
                WriteFile(path='pyproject.toml', text=_STALE_PYPROJECT, append=False),
                RunCommands(commands=(('pytest', '--gremlins'),), exit_code=0),
            ),
        )

        with pytest.raises(RecipeError, match='No gremlins found'):
            run_recipe(recipe, RECIPE_FIXTURES / 'pytest-cov', tmp_path / 'project', sys.executable)

    @pytest.mark.parametrize(
        'printed',
        [
            pytest.param('2 file(s) skipped and not mutation tested:', id='skipped-files'),
            pytest.param('No gremlins tested.', id='none-tested'),
        ],
    )
    def it_fails_the_recipe_when_the_run_prints_another_line_that_means_nothing_was_mutated(
        self, printed: str, tmp_path: Path
    ) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text=f'print({printed!r})\n', append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
        )

        with pytest.raises(RecipeError, match='mutates nothing'):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_accepts_a_nothing_mutated_line_the_next_output_block_shows(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text="print('No gremlins tested.')\n", append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('No gremlins tested.',), rerun=False),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_accepts_a_nothing_mutated_line_a_rerun_output_block_shows(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text="print('No gremlins tested.')\n", append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('No gremlins tested.',), rerun=True),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_reads_the_output_of_each_command_of_a_run_block_on_its_own(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='one.py', text="print('No gremlins ', end='')\n", append=False),
            WriteFile(path='two.py', text="print('found')\n", append=False),
            RunCommands(commands=(('python', 'one.py'), ('python', 'two.py')), exit_code=0),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_fails_on_the_command_of_a_run_block_that_mutates_nothing(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='one.py', text='print("fine")\n', append=False),
            WriteFile(path='two.py', text="print('No gremlins found')\n", append=False),
            RunCommands(commands=(('python', 'one.py'), ('python', 'two.py')), exit_code=0, location='page.md:3'),
        )

        with pytest.raises(RecipeError, match=r"page\.md:3: .*'python two\.py'.*mutates nothing"):
            run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)

    def it_accepts_the_line_when_the_next_output_block_shows_it(self, tmp_path: Path) -> None:
        recipe = _recipe(
            WriteFile(path='app.py', text="print('No gremlins found')\n", append=False),
            RunCommands(commands=(RUN_APP_COMMAND,), exit_code=0),
            ExpectOutput(lines=('No gremlins found',), rerun=False),
        )

        run_recipe(recipe, _empty_fixture(tmp_path), tmp_path / 'project', sys.executable)
