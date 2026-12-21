"""Run a marked recipe in a copy of its fixture project and check what its commands print."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from typing import (
    TYPE_CHECKING,
    assert_never,
)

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
REQUIREMENTS_FILE_NAME = 'recipe-requires.txt'

# pytest-gremlins exits 0 with one of these lines when it mutates nothing: no source code found, every file skipped, or
# no gremlin tested.
_NOTHING_MUTATED_LINES = (
    re.compile(r'No gremlins found'),
    re.compile(r'\d+ file\(s\) skipped and not mutation tested'),
    re.compile(r'No gremlins tested\.'),
)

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
    python = venv / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    create = ['uv', 'venv', str(venv), '--quiet', '--python', sys.executable]
    install = [
        'uv',
        'pip',
        'install',
        '--quiet',
        '--python',
        str(python),
        '-e',
        str(REPO_ROOT),
        '-r',
        str(requirements),
    ]
    for command in (create, install):
        _run_uv(command, requirements)
    return str(python)


def _run_uv(command: list[str], requirements: Path) -> None:
    """Run one ``uv`` command; a failure or a hang names the recipe (its fixture directory) and its requirements."""
    recipe_name = requirements.parent.name
    try:
        subprocess.run(command, capture_output=True, text=True, check=True, timeout=COMMAND_TIMEOUT_SECONDS)
    except subprocess.CalledProcessError as error:
        msg = (
            f'recipe {recipe_name!r}: {shlex.join(command)!r} exited with {error.returncode} while setting up the '
            f'environment for {requirements}. Output:\n{_decoded(error.stdout)}{_decoded(error.stderr)}'
        )
        raise RecipeError(msg) from error
    except subprocess.TimeoutExpired as error:
        msg = (
            f'recipe {recipe_name!r}: {shlex.join(command)!r} timed out after {error.timeout:g}s while setting up the '
            f'environment for {requirements}. Output so far:\n{_decoded(error.stdout)}{_decoded(error.stderr)}'
        )
        raise RecipeError(msg) from error


def run_recipe(recipe: Recipe, fixture: Path, project_path: Path, python: str) -> None:
    """Copy ``fixture`` to ``project`` and run the recipe's steps there with the ``python`` interpreter.

    Raises:
        RecipeError: A command exited with another code than its marker expects, or shown output was not printed.
    """
    shutil.copytree(fixture, project_path, ignore=shutil.ignore_patterns(REQUIREMENTS_FILE_NAME))
    run = _RecipeRun(recipe=recipe, project_path=project_path, python=python)
    for step, following in zip(recipe.steps, (*recipe.steps[1:], None), strict=True):
        run.apply(step, following)


class _RecipeRun:
    def __init__(self, recipe: Recipe, project_path: Path, python: str) -> None:
        self._recipe = recipe
        self._project_path = project_path
        self._python = python
        self._last_run: RunCommands | None = None
        self._last_output = ''

    def apply(self, step: Step, following: Step | None) -> None:
        match step:
            case WriteFile():
                self._write(step)
            case RunCommands():
                self._run(step, following if isinstance(following, ExpectOutput) else None)
            case ExpectOutput():
                self._expect(step)
            case _:
                assert_never(step)

    def _write(self, step: WriteFile) -> None:
        target = self._project_path / step.path
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open('a' if step.append else 'w', encoding='utf-8') as file:
            file.write(step.text)

    def _run(self, step: RunCommands, shown_by: ExpectOutput | None) -> None:
        self._last_run = step
        outputs: list[str] = []
        for command in step.commands:
            output = self._run_command(command, step)
            self._refuse_nothing_mutated(output, command, step, shown_by)
            outputs.append(output)
        self._last_output = ''.join(outputs)

    def _refuse_nothing_mutated(
        self, output: str, command: tuple[str, ...], step: RunCommands, shown_by: ExpectOutput | None
    ) -> None:
        for pattern in _NOTHING_MUTATED_LINES:
            found = pattern.search(output)
            if found is not None and not _shows(shown_by, pattern):
                msg = (
                    f'{self._where(step.location)}: {shlex.join(command)!r} printed {found.group()!r}, so the example '
                    f'mutates nothing; fix its configuration, or show that line in an output block. Output:\n{output}'
                )
                raise RecipeError(msg)

    def _where(self, location: str) -> str:
        """Name the page line of the step and the recipe, so a failure points at what to fix."""
        return f'{location}: recipe {self._recipe.name!r}' if location else f'recipe {self._recipe.name!r}'

    def _run_command(self, command: tuple[str, ...], step: RunCommands) -> str:
        argv = self._argv(command, step.location)
        try:
            completed = subprocess.run(
                argv,
                cwd=self._project_path,
                env=_child_environment(),
                capture_output=True,
                text=True,
                timeout=COMMAND_TIMEOUT_SECONDS,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            partial_output = _decoded(error.stdout) + _decoded(error.stderr)
            msg = (
                f'{self._where(step.location)}: {shlex.join(command)!r} timed out after {error.timeout:g}s. '
                f'Output so far:\n{partial_output}'
            )
            raise RecipeError(msg) from error
        output = completed.stdout + completed.stderr
        if completed.returncode != step.exit_code:
            msg = (
                f'{self._where(step.location)}: {shlex.join(command)!r} exited with {completed.returncode}, '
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
        missing = first_missing_line(step.lines, self._last_output, str(self._project_path.resolve()))
        if missing is not None:
            commands = ', '.join(repr(shlex.join(command)) for command in self._last_run.commands)
            msg = (
                f'{self._where(step.location)}: {missing!r} was not printed, in page order, by {commands}. '
                f'The project path is matched as {PROJECT_PLACEHOLDER} and durations as {DURATION_PLACEHOLDER!r}. '
                f'Output:\n{self._last_output}'
            )
            raise RecipeError(msg)


def _shows(step: ExpectOutput | None, pattern: re.Pattern[str]) -> bool:
    return step is not None and any(pattern.search(line) for line in step.lines)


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
