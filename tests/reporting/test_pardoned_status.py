"""Tests for PARDONED status in GremlinResultStatus and GremlinResult."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.results import GremlinResultStatus

if TYPE_CHECKING:
    from tests.reporting.factories import MakeResultFactory


# Declared as the enum, not the literal member, so mypy compares two statuses instead of two distinct literals.
PARDONED_STATUS: GremlinResultStatus = GremlinResultStatus.PARDONED


@pytest.mark.small
class DescribeGremlinResultStatusPardoned:
    """Tests for the PARDONED enum value."""

    def it_has_pardoned_status(self) -> None:
        assert GremlinResultStatus.PARDONED.value == 'pardoned'

    def it_pardoned_is_distinct_from_survived(self) -> None:
        assert PARDONED_STATUS != GremlinResultStatus.SURVIVED

    def it_pardoned_is_distinct_from_zapped(self) -> None:
        assert PARDONED_STATUS != GremlinResultStatus.ZAPPED


@pytest.mark.small
class DescribeGremlinResultWithPardonedStatus:
    """Tests for GremlinResult using PARDONED status."""

    def it_is_not_zapped_when_pardoned(self, make_result: MakeResultFactory) -> None:
        result = make_result(GremlinResultStatus.PARDONED)
        assert result.is_zapped is False

    def it_is_not_survived_when_pardoned(self, make_result: MakeResultFactory) -> None:
        result = make_result(GremlinResultStatus.PARDONED)
        assert result.is_survived is False
