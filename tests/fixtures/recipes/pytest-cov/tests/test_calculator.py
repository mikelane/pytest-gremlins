"""Tests for the calculator module."""

from myproject.calculator import (
    add,
    is_adult,
)


def test_add_two_positive_numbers() -> None:
    assert add(2, 3) == 5


def test_eighteen_is_adult() -> None:
    assert is_adult(18) is True


def test_seventeen_is_not_adult() -> None:
    assert is_adult(17) is False
