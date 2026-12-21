"""Find the ``with:`` keys of each ``pytest-gremlins-action`` step in the YAML code blocks of a markdown page.

A code block counts when it mentions the action. It may be a whole workflow, a ``steps:`` list, or an indented
fragment of one, and its fence may be indented (inside an admonition). A block that mentions the action but does not
parse as YAML raises ``ValueError`` rather than being skipped, so a broken example cannot pass unchecked.
"""

from __future__ import annotations

import re
import textwrap

import yaml

ACTION_REF_PREFIX = 'mikelane/pytest-gremlins-action@'
FENCE_OPENER = re.compile(r'(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})')
ACTION_USES_LINE = re.compile(r'^\s*(?:-\s+)?uses:\s*[\'"]?' + re.escape(ACTION_REF_PREFIX), re.MULTILINE)


def _closes(line: str, fence: str) -> bool:
    stripped = line.strip()
    return stripped.startswith(fence) and set(stripped) == {fence[0]}


def _code_blocks(markdown: str) -> list[str]:
    blocks: list[str] = []
    lines = iter(markdown.splitlines())
    for line in lines:
        opener = FENCE_OPENER.match(line)
        if opener is None:
            continue
        body: list[str] = []
        for inner in lines:
            if _closes(inner, opener['fence']):
                break
            body.append(inner)
        blocks.append(textwrap.dedent('\n'.join(body)))
    return blocks


def _action_steps(node: object) -> list[dict[object, object]]:
    if isinstance(node, list):
        return [step for item in node for step in _action_steps(item)]
    if not isinstance(node, dict):
        return []
    uses = node.get('uses')
    if isinstance(uses, str) and uses.startswith(ACTION_REF_PREFIX):
        return [node]
    return [step for value in node.values() for step in _action_steps(value)]


def _with_keys(step: dict[object, object]) -> tuple[str, ...]:
    inputs = step.get('with') or {}
    if not isinstance(inputs, dict):
        raise TypeError(f'a pytest-gremlins-action step has a `with:` that is not a mapping: {inputs!r}')
    return tuple(str(key) for key in inputs)


def _parsed(block: str) -> object:
    try:
        return yaml.safe_load(block)
    except yaml.YAMLError as error:
        raise ValueError(f'a code block that uses pytest-gremlins-action is not valid YAML: {error}') from error


def action_with_keys(markdown: str) -> list[tuple[str, ...]]:
    """Return the ``with:`` keys of each action step, in page order.

    Args:
        markdown: The page's markdown source.

    Returns:
        One tuple of ``with:`` keys per action step; a step without ``with:`` gives an empty tuple.

    Raises:
        ValueError: If a code block that mentions the action is not valid YAML.
        TypeError: If an action step's ``with:`` is not a mapping.
    """
    blocks = [block for block in _code_blocks(markdown) if ACTION_REF_PREFIX in block]
    return [_with_keys(step) for block in blocks for step in _action_steps(_parsed(block))]


def action_uses_line_count(markdown: str) -> int:
    """Count the ``uses: mikelane/pytest-gremlins-action@...`` lines anywhere in the page, parsed or not."""
    return len(ACTION_USES_LINE.findall(markdown))
