"""Find the ``with:`` keys of each ``pytest-gremlins-action`` step in the code blocks of a markdown page.

Every fenced block is parsed as YAML and walked for steps, so the spelling of a key (``"uses":``, ``uses :``,
``!!str uses:``), a comment, a quoted value or an anchored merge is read as YAML reads it. A block tagged ``yaml`` or
``yml`` that mentions the action is checked; a block tagged otherwise (or not tagged) that holds a step is an error,
because the check would skip it: tag it ``yaml``. The owner and repository match case-insensitively, as GitHub
resolves them. A block may be a whole workflow, a ``steps:`` list, or an indented fragment of one, and its fence may
be indented (inside an admonition). A yaml block that mentions the action but does not parse raises ``ValueError``
rather than being skipped, so a broken example cannot pass unchecked.
"""

from __future__ import annotations

from collections.abc import Hashable
from dataclasses import dataclass
import re
import textwrap

import yaml

from pytest_gremlins._typing_compat import override

ACTION_REF_PREFIX = 'mikelane/pytest-gremlins-action@'
FENCE_OPENER = re.compile(r'(?P<indent>[ \t]*)(?P<fence>`{3,}|~{3,})[ \t]*(?P<language>[^\s`{]*)')
YAML_LANGUAGES = frozenset({'yaml', 'yml'})
MERGE_KEY_TAG = 'tag:yaml.org,2002:merge'
ACTION_USES_LINE = re.compile(
    r'(?:^\s*(?:-\s+)?|[{,]\s*)uses:\s*[\'"]?' + re.escape(ACTION_REF_PREFIX), re.MULTILINE | re.IGNORECASE
)


@dataclass(frozen=True)
class _Block:
    language: str
    text: str

    @property
    def is_tagged_yaml(self) -> bool:
        return self.language in YAML_LANGUAGES

    @property
    def mentions_the_action(self) -> bool:
        return ACTION_REF_PREFIX in self.text.lower()


def _closes(line: str, fence: str) -> bool:
    stripped = line.strip()
    return stripped.startswith(fence) and set(stripped) == {fence[0]}


def _code_blocks(markdown: str) -> list[_Block]:
    blocks: list[_Block] = []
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
        blocks.append(_Block(language=opener['language'].lower(), text=textwrap.dedent('\n'.join(body))))
    return blocks


def _action_steps(node: object) -> list[dict[object, object]]:
    if isinstance(node, list):
        return [step for item in node for step in _action_steps(item)]
    if not isinstance(node, dict):
        return []
    uses = node.get('uses')
    if isinstance(uses, str) and uses.lower().startswith(ACTION_REF_PREFIX):
        return [node]
    return [step for value in node.values() for step in _action_steps(value)]


def _with_keys(step: dict[object, object]) -> tuple[str, ...]:
    inputs = step.get('with') or {}
    if not isinstance(inputs, dict):
        raise TypeError(f'a pytest-gremlins-action step has a `with:` that is not a mapping: {inputs!r}')
    return tuple(str(key) for key in inputs)


class _UniqueKeyLoader(yaml.SafeLoader):
    """A safe loader that refuses a mapping with the same key written twice, which PyYAML would silently collapse.

    Only keys written in the mapping itself count: an explicit key may override a merged one, and two merged
    mappings may share a key, as YAML allows.
    """

    @override
    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> dict[Hashable, object]:
        keys = [
            self.construct_object(key_node, deep=True) for key_node, _ in node.value if key_node.tag != MERGE_KEY_TAG
        ]
        duplicates = sorted({str(key) for key in keys if keys.count(key) > 1})
        if duplicates:
            raise yaml.YAMLError(f'duplicate mapping keys: {", ".join(duplicates)}')
        mapping: dict[Hashable, object] = dict(super().construct_mapping(node, deep=deep))
        return mapping


def _parsed(block: _Block) -> object:
    try:
        loader = _UniqueKeyLoader(block.text)
        try:
            return loader.get_single_data()
        finally:
            loader.dispose()
    except yaml.YAMLError as error:
        raise ValueError(f'a code block that uses pytest-gremlins-action is not valid YAML: {error}') from error


def _steps_of(block: _Block) -> list[dict[object, object]]:
    """Return the action steps of ``block``; a block that is no YAML holds none unless it is tagged yaml."""
    if not block.mentions_the_action:
        return []
    try:
        return _action_steps(_parsed(block))
    except ValueError:
        if block.is_tagged_yaml:
            raise
        return []


def action_with_keys(markdown: str) -> list[tuple[str, ...]]:
    """Return the ``with:`` keys of each action step, in page order.

    Args:
        markdown: The page's markdown source.

    Returns:
        One tuple of ``with:`` keys per action step; a step without ``with:`` gives an empty tuple.

    Raises:
        ValueError: If a yaml block that mentions the action is not valid YAML, or a block not tagged yaml holds an
            action step.
        TypeError: If an action step's ``with:`` is not a mapping.
    """
    keys: list[tuple[str, ...]] = []
    for block in _code_blocks(markdown):
        steps = _steps_of(block)
        if steps and not block.is_tagged_yaml:
            tag = block.language or 'none'
            raise ValueError(
                f'a code block with a pytest-gremlins-action step is not tagged yaml (its tag: {tag}), so its '
                'inputs would go unchecked; tag it yaml'
            )
        keys.extend(_with_keys(step) for step in steps)
    return keys


def action_step_count(markdown: str) -> int:
    """Count the action steps in the fenced blocks of the page, whatever the language tag of each block."""
    return sum(len(_steps_of(block)) for block in _code_blocks(markdown))


def action_uses_line_count(markdown: str) -> int:
    """Count the ``uses: mikelane/pytest-gremlins-action@...`` lines anywhere in the page, parsed or not.

    This count does not go through the YAML parser, so a step the parser cannot read, or never sees (a console block,
    an indented code block), is still in it. Compare it with ``action_with_keys`` to find such a step.
    """
    return len(ACTION_USES_LINE.findall(markdown))
