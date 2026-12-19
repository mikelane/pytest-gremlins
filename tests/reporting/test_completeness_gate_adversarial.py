"""Adversarial QA (issue #1196): a run exactly at a decimal minimum must pass the completeness gate.

The docs promise that completeness exactly at the threshold passes because the gate compares counts.
``evaluated * 100 >= minimum * eligible`` multiplies the float minimum, so a decimal minimum that has no
exact binary form (64.4, 8.8, 82.4) rounds up and fails a run that meets it exactly.
"""

from __future__ import annotations

import pytest

from pytest_gremlins.reporting.console import completeness_gate_line
from pytest_gremlins.reporting.score import MutationScore


def _score(*, evaluated: int, errored: int) -> MutationScore:
    return MutationScore(
        total=evaluated + errored,
        zapped=evaluated,
        survived=0,
        timeout=0,
        error=errored,
        pardoned=0,
        results=(),
    )


@pytest.mark.small
class DescribeExactDecimalMinimum:
    """A run whose completeness equals a decimal minimum exactly meets it."""

    @pytest.mark.parametrize(
        ('evaluated', 'eligible', 'minimum'),
        [
            (161, 250, 64.4),
            (33, 375, 8.8),
            (309, 375, 82.4),
            (322, 500, 64.4),
        ],
    )
    def it_passes_a_run_exactly_at_a_decimal_minimum(self, evaluated: int, eligible: int, minimum: float) -> None:
        score = _score(evaluated=evaluated, errored=eligible - evaluated)

        assert score.meets_completeness(minimum) is True

    def it_reports_a_pass_for_161_of_250_at_a_minimum_of_64_4(self) -> None:
        score = _score(evaluated=161, errored=89)

        assert completeness_gate_line(score, 64.4).startswith('Completeness gate passed:')
