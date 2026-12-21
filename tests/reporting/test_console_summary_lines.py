"""Tests for the lines shared by the pytest terminal summary and ``ConsoleReporter`` (issue #1195)."""

from __future__ import annotations

from io import StringIO
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.console import (
    FULL_ERROR_OUTPUT_POINTER,
    ConsoleReporter,
    errored_gremlin_lines,
    evaluation_lines,
    floor_percent,
)
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult

ZAPPED = GremlinResultStatus.ZAPPED
SURVIVED = GremlinResultStatus.SURVIVED
ERROR = GremlinResultStatus.ERROR
PARDONED = GremlinResultStatus.PARDONED


@pytest.mark.small
class DescribeEvaluationLines:
    def it_prints_the_score_for_a_complete_run(self, make_result: MakeResult) -> None:
        results = [make_result(ZAPPED)] * 4 + [make_result(SURVIVED)]

        assert evaluation_lines(MutationScore.from_results(results)) == ['Mutation score: 80.0%']

    def it_prints_a_score_of_zero_for_a_complete_run_that_killed_nothing(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(SURVIVED)])

        assert evaluation_lines(score) == ['Mutation score: 0.0%']

    def it_states_the_partial_run_with_every_number(self, make_result: MakeResult) -> None:
        results = [make_result(ZAPPED)] * 3 + [make_result(SURVIVED), make_result(ERROR), make_result(PARDONED)]

        assert evaluation_lines(MutationScore.from_results(results)) == [
            'Warning: incomplete run: 1 of 5 gremlins errored and have no verdict.',
            'Mutation score: 60.0% (conservative: errored gremlins count as not killed)',
            'Score among evaluated gremlins: 75.0%',
            'Completeness: 4 / 5 gremlins (80%)',
        ]

    def it_prints_no_score_when_every_eligible_gremlin_errored(self, make_result: MakeResult) -> None:
        results = [make_result(ERROR, error_output='boom')] * 3 + [make_result(PARDONED)]

        assert evaluation_lines(MutationScore.from_results(results)) == [
            'No gremlin reached a verdict: 3 of 3 errored. '
            'The score says nothing about the tests; fix the errors below first.'
        ]

    def it_points_to_the_report_instead_of_below_when_no_error_has_output(self, make_result: MakeResult) -> None:
        results = [make_result(ERROR)] * 2

        assert evaluation_lines(MutationScore.from_results(results)) == [
            'No gremlin reached a verdict: 2 of 2 errored without error output. '
            'The score says nothing about the tests; see the JSON or HTML report for the errors.'
        ]

    def it_prints_one_hundred_for_a_run_that_killed_every_gremlin(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(ZAPPED)] * 3)

        assert evaluation_lines(score) == ['Mutation score: 100.0%']

    def it_rounds_the_score_down_so_a_survivor_never_prints_one_hundred(self, make_result: MakeResult) -> None:
        results = [make_result(ZAPPED)] * 1999 + [make_result(SURVIVED)]

        assert evaluation_lines(MutationScore.from_results(results)) == ['Mutation score: 99.9%']

    def it_rounds_the_score_down_rather_than_to_the_nearest_tenth(self, make_result: MakeResult) -> None:
        results = [make_result(ZAPPED)] * 2 + [make_result(SURVIVED)]

        assert evaluation_lines(MutationScore.from_results(results)) == ['Mutation score: 66.6%']

    def it_rounds_completeness_down_so_an_incomplete_run_never_prints_one_hundred(
        self, make_result: MakeResult
    ) -> None:
        results = [make_result(ZAPPED)] * 199 + [make_result(ERROR)]

        assert evaluation_lines(MutationScore.from_results(results))[-1] == 'Completeness: 199 / 200 gremlins (99%)'

    def it_prints_no_score_when_every_gremlin_was_pardoned(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(PARDONED), make_result(PARDONED)])

        assert evaluation_lines(score) == [
            'No eligible gremlins: every gremlin was pardoned, so there is no mutation score.'
        ]


@pytest.mark.small
class DescribeFloorPercent:
    def it_rounds_down_to_one_decimal(self) -> None:
        assert floor_percent(66.66) == '66.6%'

    def it_keeps_a_true_one_hundred(self) -> None:
        assert floor_percent(100.0) == '100.0%'

    def it_absorbs_float_error_that_sits_just_below_a_tenth(self) -> None:
        assert floor_percent(28.999999999999996) == '29.0%'

    def it_rounds_down_to_whole_percent_when_asked_for_no_decimals(self) -> None:
        assert floor_percent(99.5, places=0) == '99%'

    def it_prints_n_a_when_there_is_no_percentage(self) -> None:
        assert floor_percent(None) == 'n/a'


@pytest.mark.small
class DescribeErroredGremlinLines:
    def it_lists_each_location_with_the_last_line_of_its_error(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [make_result(ERROR, file_path='a.py', line_number=7, error_output='Traceback\n  ...\nValueError: bad\n')]
        )

        lines = errored_gremlin_lines(score)

        assert lines == [
            'Top errored gremlins:',
            f'  {"a.py:7":<40} ValueError: bad',
            FULL_ERROR_OUTPUT_POINTER,
        ]

    def it_ends_with_the_pointer_to_the_full_output(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(ERROR, error_output='boom')])

        assert errored_gremlin_lines(score)[-1] == FULL_ERROR_OUTPUT_POINTER

    def it_returns_nothing_when_no_gremlin_errored(self, make_result: MakeResult) -> None:
        assert errored_gremlin_lines(MutationScore.from_results([make_result(ZAPPED)])) == []

    def it_returns_only_the_pointer_when_the_errors_have_no_output(self, make_result: MakeResult) -> None:
        assert errored_gremlin_lines(MutationScore.from_results([make_result(ERROR)])) == [FULL_ERROR_OUTPUT_POINTER]

    def it_lists_no_gremlin_whose_error_output_is_only_whitespace(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(ERROR, error_output='  \n \t ')])

        assert errored_gremlin_lines(score) == [FULL_ERROR_OUTPUT_POINTER]

    def it_ends_a_cut_error_line_with_an_ellipsis_within_one_hundred_twenty_characters(
        self, make_result: MakeResult
    ) -> None:
        score = MutationScore.from_results([make_result(ERROR, error_output='x' * 500)])

        assert errored_gremlin_lines(score)[1] == f'  {"test.py:1":<40} {"x" * 117}...'

    def it_leaves_an_error_line_of_exactly_one_hundred_twenty_characters_uncut(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(ERROR, error_output='x' * 120)])

        assert errored_gremlin_lines(score)[1] == f'  {"test.py:1":<40} {"x" * 120}'

    def it_counts_the_errored_gremlins_not_listed_in_the_singular(self, make_result: MakeResult) -> None:
        results = [make_result(ERROR, line_number=n, error_output='e') for n in range(1, 12)]

        lines = errored_gremlin_lines(MutationScore.from_results(results))

        assert lines[-2] == '... and 1 more errored gremlin not listed.'

    def it_counts_the_errored_gremlins_not_listed_in_the_plural(self, make_result: MakeResult) -> None:
        results = [make_result(ERROR, line_number=n, error_output='e') for n in range(1, 13)]

        lines = errored_gremlin_lines(MutationScore.from_results(results))

        assert lines[-2] == '... and 2 more errored gremlins not listed.'

    def it_counts_errored_gremlins_without_output_as_not_listed(self, make_result: MakeResult) -> None:
        results = [make_result(ERROR, error_output='boom'), make_result(ERROR), make_result(ERROR)]

        lines = errored_gremlin_lines(MutationScore.from_results(results))

        assert lines == [
            'Top errored gremlins:',
            f'  {"test.py:1":<40} boom',
            '... and 2 more errored gremlins not listed.',
            FULL_ERROR_OUTPUT_POINTER,
        ]

    def it_prints_no_count_line_when_every_errored_gremlin_is_listed(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(ERROR, error_output='boom')])

        assert not any('not listed' in line for line in errored_gremlin_lines(score))

    def it_prints_only_the_pointer_when_no_errored_gremlin_has_output(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(ERROR), make_result(ERROR)])

        assert errored_gremlin_lines(score) == [FULL_ERROR_OUTPUT_POINTER]

    def it_neutralizes_control_characters_in_the_error(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(ERROR, error_output='\x1b[31mred')])

        line = errored_gremlin_lines(score)[1]
        assert '\x1b' not in line
        assert line.endswith('red')

    def it_lists_at_most_ten(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [make_result(ERROR, file_path='e.py', line_number=n, error_output='e') for n in range(1, 13)]
        )

        listed = [line.split()[0] for line in errored_gremlin_lines(score)[1:-2]]

        assert listed == [f'e.py:{n}' for n in range(1, 11)]

    def it_matches_the_lines_the_console_reporter_prints(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(ERROR, error_output='boom'), make_result(ZAPPED)])
        output = StringIO()

        ConsoleReporter(output=output).write_report(score)

        assert '\n'.join(errored_gremlin_lines(score)) in output.getvalue()
