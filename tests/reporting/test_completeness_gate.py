"""The completeness gate's decision and its console line, tested without running pytest (issue #1196)."""

from __future__ import annotations

import pytest

from pytest_gremlins.reporting.console import completeness_gate_line
from pytest_gremlins.reporting.score import MutationScore

_NOT_APPLIED = (
    'Completeness gate not applied: no eligible gremlins, so there is nothing to measure. '
    'This is not a pass on evidence.'
)


def _score(*, evaluated: int, errored: int, pardoned: int = 0) -> MutationScore:
    return MutationScore(
        total=evaluated + errored + pardoned,
        zapped=evaluated,
        survived=0,
        timeout=0,
        error=errored,
        pardoned=pardoned,
        results=(),
    )


@pytest.mark.small
class DescribeMeetsCompleteness:
    """``meets_completeness`` compares the counts, so rounding never decides the gate."""

    @pytest.mark.parametrize(
        ('evaluated', 'errored', 'minimum', 'expected'),
        [
            (29, 71, 29.0, True),
            (28, 72, 29.0, False),
            (100, 0, 100.0, True),
            (99, 1, 100.0, False),
            (0, 5, 0.0, True),
            (0, 5, 0.01, False),
            (1, 2, 33.3, True),
            (1, 2, 33.4, False),
        ],
    )
    def it_compares_the_evaluated_count_with_the_minimum(
        self, evaluated: int, errored: int, minimum: float, expected: bool
    ) -> None:
        assert _score(evaluated=evaluated, errored=errored).meets_completeness(minimum) is expected

    @pytest.mark.parametrize('minimum', [0.0, 50.0, 100.0])
    def it_returns_none_when_no_gremlin_is_eligible(self, minimum: float) -> None:
        assert _score(evaluated=0, errored=0, pardoned=3).meets_completeness(minimum) is None


@pytest.mark.small
class DescribeCompletenessGateLine:
    """The line states completeness, threshold and errors; a failure also says what to do."""

    def it_states_the_pass_without_advice(self) -> None:
        line = completeness_gate_line(_score(evaluated=9, errored=1), 80.0)

        assert line == (
            'Completeness gate passed: 90.0% of eligible gremlins reached a verdict (9 of 10), '
            'at or above the minimum of 80%; 1 errored.'
        )

    def it_states_the_failure_and_what_to_do_about_it(self) -> None:
        line = completeness_gate_line(_score(evaluated=28, errored=72), 29.0)

        assert line == (
            'Completeness gate failed: 28.0% of eligible gremlins reached a verdict (28 of 100), '
            'below the minimum of 29%; 72 errored. '
            'See "Top errored gremlins" above and the error_output field of the JSON report; '
            'to accept this, lower --gremlin-min-completeness-pct or min-completeness-pct.'
        )

    def it_says_the_gate_was_not_applied_when_no_gremlin_is_eligible(self) -> None:
        assert completeness_gate_line(_score(evaluated=0, errored=0, pardoned=3), 100.0) == _NOT_APPLIED

    @pytest.mark.parametrize(
        ('minimum', 'text'),
        [(80.0, '80%'), (99.99, '99.99%'), (50.5, '50.5%'), (0.00001, '0.00001%'), (0.0, '0%'), (100, '100%')],
    )
    def it_writes_the_threshold_as_a_plain_decimal(self, minimum: float, text: str) -> None:
        line = completeness_gate_line(_score(evaluated=1, errored=1), minimum)

        assert f'the minimum of {text};' in line
