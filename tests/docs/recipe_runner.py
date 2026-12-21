"""Run a marked recipe in a copy of its fixture project and check what its commands print."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

from .docs_facts import REPO_ROOT
from .recipe_markers import (
    ExpectOutput,
    Recipe,
    RunCommands,
    Step,
    WriteFile,
)
from .recipe_output import (
    DURATION_PLACEHOLDER,
    PROJECT_PLACEHOLDER,
    first_missing_line,
)

if TYPE_CHECKING:
    from pathlib import Path

RECIPE_FIXTURES = REPO_ROOT / 'tests' / 'fixtures' / 'recipes'
# Lists the packages a recipe needs beyond pytest-gremlins; the file stays out of the recipe project.
REQUIREMENTS_FILE = 'recipe-requires.txt'

# pytest-gremlins exits 0 with this line when its configuration finds no source code to mutate.
_NO_GREMLINS = 'No gremlins found'

# A hang guard for one command, far above any recipe's real run time.
COMMAND_TIMEOUT_SECONDS = 600
TERMINAL_COLUMNS = '80'
# The repository's own test-size plugin would add a warning to every run a page shows.
CHILD_PYTEST_OPTIONS = '-p no:test_categories'
# A recipe runs as a user's own shell would: nothing from an outer pytest-gremlins, pytest or coverage run, nor this
# checkout's import path, may reach it.
_INHERITED_VARIABLE_PREFIXES_TO_DROP = ('COV_CORE_',)
_INHERITED_VARIABLES_TO_DROP = (
    'ACTIVE_GREMLIN',
    'COVERAGE_PROCESS_START',
    'GREMLIN_ROOTDIR',
    'PYTEST_GREMLINS_SOURCES_FILE',
    'PYTEST_PLUGINS',
    'PYTHONPATH',
    'FORCE_COLOR',
    'PYTEST_ADDOPTS',
    'PYTEST_XDIST_WORKER',
    'PYTEST_XDIST_WORKER_COUNT',
    'PYTEST_XDIST_TESTRUNUID',
)


class RecipeError(AssertionError):
    """A recipe step did not do what its page says."""


def fixture_project_names(root: Path = RECIPE_FIXTURES) -> set[str]:
    """Return the names of the recipe projects under ``root``; Python's own ``__pycache__`` is not one."""
    return {path.name for path in root.iterdir() if path.is_dir() and path.name != '__pycache__'}


def create_recipe_venv(requirements: Path, venv: Path) -> str:
    """Create a virtual environment with this checkout of pytest-gremlins and ``requirements``; return its python."""
    create = ['uv', 'venv', str(venv), '--quiet', '--python', sys.executable]
    subprocess.run(create, check=True, timeout=COMMAND_TIMEOUT_SECONDS)
    python = venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    install = ['uv', 'pip', 'install', '--quiet', '--python', str(python), '-e', str(REPO_ROOT)]
    subprocess.run([*install, '-r', str(requirements)], check=True, timeout=COMMAND_TIMEOUT_SECONDS)
    return str(python)


def run_recipe(recipe: Recipe, fixture: Path, project: Path, python: str) -> None:
    """Copy ``fixture`` to ``project`` and run the recipe's steps there with the ``python`` interpreter.

    Raises:
        RecipeError: A command exited with another code than its marker expects, or shown output was not printed.
    """
    shutil.copytree(fixture, project, ignore=shutil.ignore_patterns(REQUIREMENTS_FILE))
    run = _RecipeRun(recipe=recipe, project=project, python=python)
    for step, following in zip(recipe.steps, (*recipe.steps[1:], None), strict=True):
        run.apply(step, following)


class _RecipeRun:
    def __init__(self, recipe: Recipe, project: Path, python: str) -> None:
        self._recipe = recipe
        self._project = project
        self._python = python
        self._last_run: RunCommands | None = None
        self._last_output = ''

    def apply(self, step: Step, following: Step | None) -> None:
        if isinstance(step, WriteFile):
            self._write(step)
        elif isinstance(step, RunCommands):
            self._run(step, following if isinstance(following, ExpectOutput) else None)
        else:
            self._expect(step)

    def _write(self, step: WriteFile) -> None:
        target = self._project / step.path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('a' if step.append else 'w', encoding='utf-8') as file:
            file.write(step.text)

    def _run(self, step: RunCommands, shown_by: ExpectOutput | None) -> None:
        self._last_run = step
        self._last_output = ''.join(self._run_command(command, step) for command in step.commands)
        if _NO_GREMLINS in self._last_output and not _shows_no_gremlins(shown_by):
            msg = (
                f'{self._where(step.location)}: the run printed {_NO_GREMLINS!r}, so the example mutates nothing; '
                f'fix its configuration, or show that line in an output block. Output:\n{self._last_output}'
            )
            raise RecipeError(msg)

    def _where(self, location: str) -> str:
        """Name the page line of the step and the recipe, so a failure points at what to fix."""
        return f'{location}: recipe {self._recipe.name!r}' if location else f'recipe {self._recipe.name!r}'

    def _run_command(self, command: tuple[str, ...], step: RunCommands) -> str:
        argv = self._argv(command, step.location)
        try:
            result = subprocess.run(
                argv,
                cwd=self._project,
                env=_child_environment(),
                capture_output=True,
                text=True,
                timeout=COMMAND_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            partial = _decoded(error.stdout) + _decoded(error.stderr)
            msg = (
                f'{self._where(step.location)}: {shlex.join(command)!r} timed out after {error.timeout:g}s. '
                f'Output so far:\n{partial}'
            )
            raise RecipeError(msg) from error
        output = result.stdout + result.stderr
        if result.returncode != step.exit_code:
            msg = (
                f'{self._where(step.location)}: {shlex.join(command)!r} exited with {result.returncode}, '
                f'expected {step.exit_code}. Output:\n{output}'
            )
            raise RecipeError(msg)
        return output

    def _argv(self, command: tuple[str, ...], location: str) -> list[str]:
        program, *arguments = command
        if program == 'pytest':
            return [self._python, '-m', 'pytest', *arguments]
        if program == 'python':
            return [self._python, *arguments]
        msg = f'{self._where(location)} runs only pytest and python, not {program!r}'
        raise RecipeError(msg)

    def _expect(self, step: ExpectOutput) -> None:
        if self._last_run is None:
            msg = (
                f'{self._where(step.location)} shows output before any run marker; '
                'mark the command that prints it with a run marker'
            )
            raise RecipeError(msg)
        if step.rerun:
            self._run(self._last_run, step)
        missing = first_missing_line(step.lines, self._last_output, str(self._project.resolve()))
        if missing is not None:
            commands = ', '.join(repr(shlex.join(command)) for command in self._last_run.commands)
            msg = (
                f'{self._where(step.location)}: {missing!r} was not printed, in page order, by {commands}. '
                f'The project path is matched as {PROJECT_PLACEHOLDER} and durations as {DURATION_PLACEHOLDER!r}. '
                f'Output:\n{self._last_output}'
            )
            raise RecipeError(msg)


def _shows_no_gremlins(step: ExpectOutput | None) -> bool:
    return step is not None and any(_NO_GREMLINS in line for line in step.lines)


def _decoded(stream: str | bytes | None) -> str:
    """Return a timed-out command's captured stream as text; it can be bytes or None even with ``text=True``."""
    if stream is None:
        return ''
    return stream.decode(errors='replace') if isinstance(stream, bytes) else stream


def _belongs_to_the_outer_run(name: str) -> bool:
    return name in _INHERITED_VARIABLES_TO_DROP or name.startswith(_INHERITED_VARIABLE_PREFIXES_TO_DROP)


def _child_environment() -> dict[str, str]:
    environment = {name: value for name, value in os.environ.items() if not _belongs_to_the_outer_run(name)}
    environment.update(
        COLUMNS=TERMINAL_COLUMNS,
        NO_COLOR='1',
        PY_COLORS='0',
        PYTEST_ADDOPTS=CHILD_PYTEST_OPTIONS,
    )
    return environment
