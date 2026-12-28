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
from pathlib import (
    PurePosixPath,
    PureWindowsPath,
)
import re
import shlex
from typing import TYPE_CHECKING

from .docs_facts import (
    DOCS_ROOT,
    DocsFormatError,
)
from .regex_groups import group_text

if TYPE_CHECKING:
    from collections.abc import Iterable
    from pathlib import Path

_COOKBOOK_RECIPE_PAGE_NAMES = ('tdd-workflow', 'django', 'fastapi', 'pytest-plugins')
COOKBOOK_ROOT = DOCS_ROOT / 'cookbook'
COOKBOOK_RECIPE_PAGES = tuple(COOKBOOK_ROOT / f'{page}.md' for page in _COOKBOOK_RECIPE_PAGE_NAMES)

_MARKER = re.compile(r'^\s*<!--\s*recipe:\s*(?P<name>\S+)\s+(?P<action>\S+)(?P<arguments>(?:\s+\S+)*)\s*-->\s*$')
_MARKER_START = re.compile(r'^\s*(?:(?:[-*+]|\d+[.)])\s+)?<!-{2,}\s*recipes?\b', re.IGNORECASE)
_FENCE = re.compile(r'^(?P<indent>\s*)(?P<marker>`{3,}|~{3,})(?P<info>.*)$')
_EXIT_CODE = re.compile(r'^exit=(?P<code>\d+)$')
_SHELL_OPERATORS = frozenset({'&&', '||', '|', ';', '>', '>>', '<'})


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


@dataclass(frozen=True)
class _Marker:
    location: str
    action: str
    arguments: tuple[str, ...]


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
            if isinstance(recipe.steps[-1], WriteFile):
                msg = (
                    f'{page.name}: the last step of recipe {name!r} only writes a file, so nothing checks it; '
                    'end the recipe with a run or output marker'
                )
                raise DocsFormatError(msg)
            recipes[name] = recipe
    return recipes


def unlisted_recipe_pages(cookbook_root: Path, listed_pages: Iterable[Path]) -> list[Path]:
    """Return the pages under ``cookbook_root`` that have a recipe marker but are not in ``listed_pages``.

    A marker on an unlisted page is never read, so its recipe would never run.
    """
    listed_page_set = set(listed_pages)
    return [
        page
        for page in sorted(cookbook_root.glob('*.md'))
        if page not in listed_page_set
        and any(_MARKER_START.match(line) for line in page.read_text('utf-8').splitlines())
    ]


def parse_recipes(text: str, page_name: str) -> dict[str, Recipe]:
    """Return the recipes marked in ``text``, keyed by name; ``page_name`` names the page in error messages."""
    steps: dict[str, list[Step]] = {}
    lines = text.splitlines()
    for index, line in enumerate(lines):
        match = _MARKER.match(line)
        if match is None:
            _refuse_malformed_marker(line, f'{page_name}:{index + 1}')
            continue
        marker = _Marker(
            location=f'{page_name}:{index + 1}',
            action=group_text(match, 'action'),
            arguments=tuple(group_text(match, 'arguments').split()),
        )
        block = _block_after(lines, index, marker.location)
        steps.setdefault(group_text(match, 'name'), []).append(_parse_step(marker, block))
    return {name: Recipe(name=name, steps=tuple(recipe_steps)) for name, recipe_steps in steps.items()}


def _refuse_malformed_marker(line: str, location: str) -> None:
    if _MARKER_START.match(line):
        msg = (
            f'{location}: a recipe marker needs a lowercase "recipe:", a name and an action on one line, and the '
            'line starts with the comment (no list marker, exactly two dashes): <!-- recipe: <name> <action> -->'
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


def _parse_step(marker: _Marker, block: str) -> Step:
    if marker.action in {'file', 'append'}:
        return _write_file_step(marker, block)
    if marker.action == 'run':
        return _run_commands_step(marker, block)
    if marker.action == 'output':
        return _expect_output_step(marker, block)
    msg = f'{marker.location}: unknown action {marker.action!r}; use file, append, run or output'
    raise DocsFormatError(msg)


def _write_file_step(marker: _Marker, block: str) -> WriteFile:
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


def _run_commands_step(marker: _Marker, block: str) -> RunCommands:
    commands = tuple(_command_words(marker, line) for line in block.splitlines() if shlex.split(line, comments=True))
    if not commands:
        msg = f'{marker.location}: the run block has no command; add one or remove the marker'
        raise DocsFormatError(msg)
    return RunCommands(commands=commands, exit_code=_exit_code(marker), location=marker.location)


def _command_words(marker: _Marker, line: str) -> tuple[str, ...]:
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


def _expect_output_step(marker: _Marker, block: str) -> ExpectOutput:
    if marker.arguments not in {(), ('rerun',)}:
        msg = f'{marker.location}: an output marker takes only the word rerun, got {list(marker.arguments)}'
        raise DocsFormatError(msg)
    lines = tuple(line.strip() for line in block.splitlines() if line.strip())
    if not lines:
        msg = f'{marker.location}: the output block shows no output; show a printed line or remove the marker'
        raise DocsFormatError(msg)
    return ExpectOutput(lines=lines, rerun=marker.arguments == ('rerun',), location=marker.location)
