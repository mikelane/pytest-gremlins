"""An integer option is read as an int, and anything else counts as not given (#1147).

argparse stores each ``--gremlin-*`` count as an int, or leaves it ``None``. Reading goes through ``isinstance``, so
a value of another type never reaches the range checks as if it were a number.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from pytest_gremlins.plugin import _read_int_option


@pytest.mark.small
class DescribeIntegerOptionReading:
    def it_returns_the_int_the_option_holds(self) -> None:
        option = SimpleNamespace(gremlin_workers=4)

        assert _read_int_option(option, 'gremlin_workers') == 4

    @pytest.mark.parametrize('stored', [None, 'four', 2.5])
    def it_returns_none_for_a_value_that_is_not_an_int(self, stored: object) -> None:
        option = SimpleNamespace(gremlin_workers=stored)

        assert _read_int_option(option, 'gremlin_workers') is None

    def it_returns_none_for_an_option_that_was_never_registered(self) -> None:
        option = SimpleNamespace()

        assert _read_int_option(option, 'gremlin_workers') is None
