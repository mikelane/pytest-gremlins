"""Typed access to the text a regular expression captured."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import re


def group_text(match: re.Match[str], group: int | str) -> str:
    """Return the text of ``group``, failing the test when the group did not take part in the match."""
    text = match.group(group)
    assert isinstance(text, str), f'group {group!r} did not match'
    return text
