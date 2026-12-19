"""Tests for the one rule that formats a displayed percentage: round down, never up."""

from __future__ import annotations

import pytest

from pytest_gremlins.reporting.percent_format import (
    floor_percent,
    floor_to,
)


@pytest.mark.small
class DescribeFloorPercent:
    """A displayed percentage never reads higher than the value it stands for."""

    @pytest.mark.parametrize(
        ('value', 'places', 'expected'),
        [
            (99.5, 0, '99'),
            (99.95, 1, '99.9'),
            (66.67, 0, '66'),
            (66.67, 1, '66.6'),
            (0.04, 1, '0.0'),
        ],
    )
    def it_rounds_down_to_the_requested_places(self, value: float, places: int, expected: str) -> None:
        assert floor_percent(value, places) == expected

    def it_shows_one_place_by_default(self) -> None:
        assert floor_percent(87.46) == '87.4'

    @pytest.mark.parametrize(('places', 'expected'), [(0, '100'), (1, '100.0')])
    def it_keeps_a_true_hundred_at_a_hundred(self, places: int, expected: str) -> None:
        assert floor_percent(100.0, places) == expected

    def it_keeps_an_exact_value_that_has_no_fraction_to_drop(self) -> None:
        assert floor_percent(75.0) == '75.0'

    def it_absorbs_float_error_just_below_a_representable_value(self) -> None:
        assert floor_percent(28.999999999999996) == '29.0'

    def it_does_not_absorb_a_real_shortfall(self) -> None:
        assert floor_percent(28.99) == '28.9'

    def it_shows_a_missing_value_as_not_available(self) -> None:
        assert floor_percent(None) == 'n/a'


@pytest.mark.small
class DescribeFloorTo:
    """The numeric twin of floor_percent: the same rounding, kept as a number for charts."""

    @pytest.mark.parametrize(
        ('value', 'expected'),
        [(99.95, 99.9), (99.9667, 99.9), (28.999999999999996, 29.0), (100.0, 100.0), (0.04, 0.0)],
    )
    def it_rounds_down_to_one_place(self, value: float, expected: float) -> None:
        assert floor_to(value) == expected

    def it_rounds_down_to_the_requested_places(self) -> None:
        assert floor_to(66.67, 0) == 66.0
