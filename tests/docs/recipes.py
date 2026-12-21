"""Read the runnable recipes marked on the cookbook pages.

A recipe step is a fenced block with a marker comment on the line just above its opening fence:

    <!-- recipe: <name> <action> [arguments] -->

The actions are ``file <path>``, ``append <path>``, ``run [exit=<code>]`` and ``output [rerun]``.
docs/contributing.md explains them for docs authors.
"""

from __future__ import annotations

from dataclasses import (
    dataclass,
    field,
)
import os
from pathlib import (
    PurePosixPath,
    PureWindowsPath,
)
import re
import shlex
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

from .docs_facts import (
    DOCS_ROOT,
    REPO_ROOT,
    DocsFormatError,
)
from .regex_groups import group_text

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

_COOKBOOK_RECIPE_PAGE_NAMES = ('tdd-workflow', 'django', 'fastapi', 'pytest-plugins')
COOKBOOK_RECIPE_PAGES = tuple(DOCS_ROOT / 'cookbook' / f'{page}.md' for page in _COOKBOOK_RECIPE_PAGE_NAMES)
RECIPE_FIXTURES = REPO_ROOT / 'tests' / 'fixtures' / 'recipes'
# Lists the packages a recipe needs beyond pytest-gremlins; the file stays out of the recipe project.
REQUIREMENTS_FILE = 'recipe-requires.txt'

_MARKER = re.compile(r'^\s*<!--\s*recipe:\s*(?P<name>\S+)\s+(?P<action>\S+)(?P<arguments>(?:\s+\S+)*)\s*-->\s*$')
_MARKER_START = re.compile(r'^\s*<!--\s*recipes?\b', re.IGNORECASE)
_FENCE = re.compile(r'^(?P<indent>\s*)(?P<marker>`{3,}|~{3,})(?P<info>.*)$')
_EXIT_CODE = re.compile(r'^exit=(?P<code>\d+)$')
_SHELL_OPERATORS = frozenset({'&&', '||', '|', ';', '>', '>>', '<'})
_PAGE_PROJECT_PATH = re.compile(r'/path/to/[^/\s]+')
_DURATION = re.compile(r'\bin \d+(?:\.\d+)?s\b')
_DURATION_PLACEHOLDER = 'in <t>'
# A bare separator needs three fill characters. A titled one has fill on both sides: two characters on at least one
# side, or one on each side when the title is so long that pytest shrinks the fill to the least that fits.
_BARE_SEPARATOR = re.compile(r'(?P<char>[=_!-])(?P=char){2,}')
_TITLED_SEPARATOR = re.compile(r'(?P<left>(?P<char>[=_!-])(?P=char)*) (?P<title>\S(?:.*\S)?) (?P<right>(?P=char)+)')
_LONGEST_TITLE_WITH_THE_FULL_FILL = 71
_MINIMUM_FILL_ON_ONE_SIDE = 2
_CANONICAL_FILL_WIDTH = 3
_PROJECT_PLACEHOLDER = '<project>'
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


@dataclass(frozen=True)
class WriteFile:
    """Write the block to ``path`` in the recipe project, or add it to the end of the file."""

    path: str
    text: str
    append: bool
    location: str = field(default='', compare=False)


@dataclass(frozen=True)
class RunCommands:
    """Run each command in the recipe project; every one must exit with ``exit_code``."""

    commands: tuple[tuple[str, ...], ...]
    exit_code: int
    location: str = field(default='', compare=False)


@dataclass(frozen=True)
class ExpectOutput:
    """The last run printed these lines, in this order; with ``rerun`` the last run is repeated first."""

    lines: tuple[str, ...]
    rerun: bool
    location: str = field(default='', compare=False)


Step = WriteFile | RunCommands | ExpectOutput


@dataclass(frozen=True)
class Recipe:
    """The steps of one recipe, in page order."""

    name: str
    steps: tuple[Step, ...]


class RecipeError(AssertionError):
    """A recipe step did not do what its page says."""


@dataclass(frozen=True)
class _Marker:
    location: str
    action: str
    arguments: tuple[str, ...]


def fixture_project_names(root: Path = RECIPE_FIXTURES) -> set[str]:
    """Return the names of the recipe projects under ``root``; Python's own ``__pycache__`` is not one."""
    return {path.name for path in root.iterdir() if path.is_dir() and path.name != '__pycache__'}


def cookbook_recipes(pages: Iterable[Path] = COOKBOOK_RECIPE_PAGES) -> dict[str, Recipe]:
    """Return the recipes marked on ``pages``, keyed by name; a name used on two pages is an error."""
    recipes: dict[str, Recipe] = {}
    for page in pages:
        for name, recipe in parse_recipes(page.read_text(encoding='utf-8'), page.name).items():
            if name in recipes:
                msg = f'{page.name}: recipe {name!r} is also marked on another page; give each recipe its own name'
                raise DocsFormatError(msg)
            if not any(isinstance(step, RunCommands) for step in recipe.steps):
                msg = f'{page.name}: recipe {name!r} has no run marker, so it checks nothing; add one or remove it'
                raise DocsFormatError(msg)
            recipes[name] = recipe
    return recipes


def parse_recipes(text: str, source: str) -> dict[str, Recipe]:
    """Return the recipes marked in ``text``, keyed by name; ``source`` names the page in error messages."""
    steps: dict[str, list[Step]] = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = _MARKER.match(line)
        if match is None:
            _refuse_malformed_marker(line, f'{source}:{index + 1}')
            continue
        marker = _Marker(
            location=f'{source}:{index + 1}',
            action=group_text(match, 'action'),
            arguments=tuple(group_text(match, 'arguments').split()),
        )
        block = _block_after(lines, index, marker.location)
        steps.setdefault(group_text(match, 'name'), []).append(_step(marker, block))
    return {name: Recipe(name=name, steps=tuple(recipe_steps)) for name, recipe_steps in steps.items()}


def _refuse_malformed_marker(line: str, location: str) -> None:
    if _MARKER_START.match(line):
        msg = (
            f'{location}: a recipe marker needs a lowercase "recipe:", a name and an action on one line: '
            '<!-- recipe: <name> <action> -->'
        )
        raise DocsFormatError(msg)


def _block_after(lines: list[str], marker_index: int, location: str) -> str:
    """Return the body of the fenced block on the line after the marker, without the fence's own indentation."""
    fence_index = marker_index + 1
    fence = _FENCE.match(lines[fence_index]) if fence_index < len(lines) else None
    if fence is None:
        msg = (
            f'{location}: the recipe marker is not followed by a fenced block on the next line; '
            'put it directly above the opening fence'
        )
        raise DocsFormatError(msg)
    closer = group_text(fence, 'marker')
    for end in range(fence_index + 1, len(lines)):
        if lines[end].strip() == closer:
            indent = group_text(fence, 'indent')
            return ''.join(f'{line.removeprefix(indent)}\n' for line in lines[fence_index + 1 : end])
    msg = f'{location}: the fenced block after the recipe marker is not closed; add the closing fence'
    raise DocsFormatError(msg)


def _step(marker: _Marker, block: str) -> Step:
    if marker.action in {'file', 'append'}:
        return _write_file(marker, block)
    if marker.action == 'run':
        return _run_commands(marker, block)
    if marker.action == 'output':
        return _expect_output(marker, block)
    msg = f'{marker.location}: unknown action {marker.action!r}; use file, append, run or output'
    raise DocsFormatError(msg)


def _write_file(marker: _Marker, block: str) -> WriteFile:
    if len(marker.arguments) != 1:
        msg = f'{marker.location}: a {marker.action} marker takes one path, got {list(marker.arguments)}'
        raise DocsFormatError(msg)
    path = marker.arguments[0]
    if _leaves_the_project(path):
        msg = f'{marker.location}: a {marker.action} path must stay inside the recipe project, got {path!r}'
        raise DocsFormatError(msg)
    return WriteFile(path=path, text=block, append=marker.action == 'append', location=marker.location)


def _leaves_the_project(path: str) -> bool:
    windows_path = PureWindowsPath(path)
    return PurePosixPath(path).is_absolute() or bool(windows_path.anchor) or '..' in windows_path.parts


def _run_commands(marker: _Marker, block: str) -> RunCommands:
    commands = tuple(_command(marker, line) for line in block.splitlines() if shlex.split(line, comments=True))
    if not commands:
        msg = f'{marker.location}: the run block has no command; add one or remove the marker'
        raise DocsFormatError(msg)
    return RunCommands(commands=commands, exit_code=_exit_code(marker), location=marker.location)


def _command(marker: _Marker, line: str) -> tuple[str, ...]:
    words = tuple(shlex.split(line, comments=True))
    if _SHELL_OPERATORS.intersection(words):
        msg = f'{marker.location}: each line of a run block must be one command without shell operators: {line!r}'
        raise DocsFormatError(msg)
    return words


def _exit_code(marker: _Marker) -> int:
    if not marker.arguments:
        return 0
    match = _EXIT_CODE.match(marker.arguments[0]) if len(marker.arguments) == 1 else None
    if match is None:
        msg = f'{marker.location}: a run marker takes only exit=<code>, got {list(marker.arguments)}'
        raise DocsFormatError(msg)
    return int(group_text(match, 'code'))


def _expect_output(marker: _Marker, block: str) -> ExpectOutput:
    if marker.arguments not in {(), ('rerun',)}:
        msg = f'{marker.location}: an output marker takes only the word rerun, got {list(marker.arguments)}'
        raise DocsFormatError(msg)
    lines = tuple(line.strip() for line in block.splitlines() if line.strip())
    if not lines:
        msg = f'{marker.location}: the output block shows no output; show a printed line or remove the marker'
        raise DocsFormatError(msg)
    return ExpectOutput(lines=lines, rerun=marker.arguments == ('rerun',), location=marker.location)


def first_missing_line(shown: tuple[str, ...], printed: str, project: str) -> str | None:
    """Return the first ``shown`` line not found, in order, in the ``printed`` output, or None when all are there.

    A shown line matches a printed line that contains it, but not inside a longer word or number: ``1 passed``
    does not match ``11 passed``. The page writes the project directory as ``/path/to/<name>`` and a run's
    duration as any number of seconds, so both are normalized first. A shown pytest separator line matches only a
    printed line that is a separator too, with the same fill character and title, whatever its width.
    """
    printed_lines = [_normalized_printed(line, project) for line in printed.splitlines()]
    remaining = iter(printed_lines)
    for line in shown:
        wanted = _normalized_shown(line)
        if not any(_line_matches(wanted, candidate) for candidate in remaining):
            return line
    return None


def _normalized_shown(line: str) -> str:
    return _DURATION.sub(_DURATION_PLACEHOLDER, _PAGE_PROJECT_PATH.sub(_PROJECT_PLACEHOLDER, line))


def _line_matches(wanted: str, candidate: str) -> bool:
    wanted_separator = _canonical_separator(wanted)
    if wanted_separator is not None:
        return wanted_separator == _canonical_separator(candidate)
    if _TITLED_SEPARATOR.fullmatch(wanted.strip()):
        return wanted.strip() == candidate.strip()
    return _whole_word_pattern(wanted).search(candidate) is not None


def _whole_word_pattern(text: str) -> re.Pattern[str]:
    return re.compile(rf'(?<!\w){re.escape(text)}(?!\w)')


def _normalized_printed(line: str, project: str) -> str:
    with_placeholder = line.replace('\\', '/').replace(project.replace('\\', '/'), _PROJECT_PLACEHOLDER)
    return _DURATION.sub(_DURATION_PLACEHOLDER, with_placeholder)


def _canonical_separator(line: str) -> str | None:
    """Return a pytest separator line with a fixed fill width, or None when the line is not a separator.

    pytest draws the fill one column narrower on Windows, so the width is not part of what a page shows.
    """
    text = line.strip()
    if _BARE_SEPARATOR.fullmatch(text):
        return text[0] * _CANONICAL_FILL_WIDTH
    match = _TITLED_SEPARATOR.fullmatch(text)
    if match is None:
        return None
    fill_character = group_text(match, 'char')
    title = group_text(match, 'title')
    if not title.strip(f'{fill_character} ') or not _has_separator_fill(match, title):
        return None
    fill = fill_character * _CANONICAL_FILL_WIDTH
    return f'{fill} {title} {fill}'


def _has_separator_fill(match: re.Match[str], title: str) -> bool:
    widest_side = max(len(group_text(match, 'left')), len(group_text(match, 'right')))
    return widest_side >= _MINIMUM_FILL_ON_ONE_SIDE or len(title) > _LONGEST_TITLE_WITH_THE_FULL_FILL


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
                f'The project path is matched as {_PROJECT_PLACEHOLDER} and durations as {_DURATION_PLACEHOLDER!r}. '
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
