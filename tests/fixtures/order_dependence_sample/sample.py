"""One gremlin that a test really kills, and one whose test fails only because of the order the tests run in."""

from __future__ import annotations

_limit = 0


def add(first: int, second: int) -> int:
    return first + second


def set_limit(limit: int) -> None:
    global _limit  # noqa: PLW0603
    _limit = limit


def is_at_limit(amount: int) -> bool:
    return amount == _limit
