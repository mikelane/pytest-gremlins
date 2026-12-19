"""Tests for the one rule that formats a displayed percentage: round down, never up."""

from __future__ import annotations

import pytest

from pytest_gremlins.reporting.percent_format import floor_percent


@pytest.mark.small
class DescribeFloorPercent:
    """A displayed percentage never reads higher than the value it stands for."""

    @pytest.mark.parametrize(
        ('value', 'decimals', 'expected'),
        [
            (99.5, 0, '99%'),
            (99.95, 1, '99.9%'),
            (66.67, 0, '66%'),
            (66.67, 1, '66.6%'),
            (0.04, 1, '0.0%'),
        ],
    )
    def it_rounds_down_to_the_requested_decimals(self, value: float, decimals: int, expected: str) -> None:
        assert floor_percent(value, decimals) == expected

    @pytest.mark.parametrize(('decimals', 'expected'), [(0, '100%'), (1, '100.0%')])
    def it_keeps_a_true_hundred_at_a_hundred(self, decimals: int, expected: str) -> None:
        assert floor_percent(100.0, decimals) == expected

    @pytest.mark.parametrize(('decimals', 'expected'), [(0, '75%'), (1, '75.0%')])
    def it_keeps_an_exact_value_that_has_no_fraction_to_drop(self, decimals: int, expected: str) -> None:
        assert floor_percent(75.0, decimals) == expected

    def it_keeps_a_value_whose_binary_form_sits_just_below_its_decimal_form(self) -> None:
        assert floor_percent(1.15, 2) == '1.15%'
