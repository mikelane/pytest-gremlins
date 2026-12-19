"""The terminal summary states the run's score and status, and lists errored gremlins (issue #1195).

Every test drives a real ``pytest --gremlins`` run. Gremlin runs error deterministically: a test prints to the
real stderr and exits the interpreter with an unexpected code when ``ACTIVE_GREMLIN`` is set, so the unmutated
suite passes while each gremlin run that executes that test errors. Nothing depends on timing.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.console import floor_percent
from pytest_gremlins.reporting.types import JsonReport

if TYPE_CHECKING:
    from collections.abc import Mapping

    from pytest_gremlins.reporting.types import JsonSummary


pytestmark = pytest.mark.usefixtures('utf8_child_output')

_COMMON_ARGS = (
    '--gremlins',
    '--gremlin-targets=sample.py',
    '--gremlin-operators=comparison',
    '--gremlin-report=json',
    '-p',
    'no:cacheprovider',
)

_SAMPLE = """
def is_positive(x):
    return x > 0


def is_adult(age):
    return age >= 18
"""

_STRONG_POSITIVE_TESTS = """
from sample import is_positive


def test_is_positive():
    assert is_positive(1) is True
    assert is_positive(0) is False
    assert is_positive(-1) is False
"""

_WEAK_POSITIVE_TESTS = """
from sample import is_positive


def test_is_positive():
    assert is_positive(5) is True
"""

_ERRORS_UNDER_A_GREMLIN = """
import atexit
import os
import sys

import pytest
from sample import {function}


def test_{function}():
    if os.environ.get('ACTIVE_GREMLIN'):
        atexit.register(lambda: print('RuntimeError: the gremlin run cannot continue', file=sys.__stderr__))
        pytest.exit('stop', returncode=3)
    assert {function}({value}) is True
"""

_ADULT_TESTS = """
from sample import is_adult


def test_is_adult():
    assert is_adult(18) is True
    assert is_adult(17) is False
    assert is_adult(30) is True
"""

_PARDONED_SAMPLE = """
def is_positive(x):
    return x > 0  # gremlin: pardon[equivalent] sign checks are covered elsewhere
"""

_ERRORED_HEADER = 'Top errored gremlins:'


def _run(pytester: pytest.Pytester, **files: str) -> pytest.RunResult:
    pytester.makepyfile(**files)
    return pytester.runpytest_subprocess(*_COMMON_ARGS)


def _summary(pytester: pytest.Pytester) -> JsonSummary:
    report = JsonReport(
        **json.loads(pytester.path.joinpath('coverage/gremlins/gremlins.json').read_text(encoding='utf-8'))
    )
    return report['summary']


def _line_value(output: str, label: str) -> str:
    match = re.search(rf'^{re.escape(label)}\s*(.+)$', output, re.MULTILINE)
    assert match is not None, f'no {label!r} line in:\n{output}'
    return str(match.group(1)).strip()


def _counts(output: str) -> Mapping[str, int]:
    found = {
        label: re.search(rf'^{label}: (\d+) gremlins', output, re.MULTILINE)
        for label in ('Zapped', 'Survived', 'Timeout', 'Error', 'Pardoned')
    }
    return {label: 0 if match is None else int(match.group(1)) for label, match in found.items()}


@pytest.mark.medium
class DescribeCompleteRun:
    """Every gremlin reached a verdict: the counts are followed by the mutation score."""

    def it_prints_the_mutation_score_after_the_counts(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, sample=_SAMPLE, test_sample=_STRONG_POSITIVE_TESTS + _ADULT_TESTS)

        output = result.stdout.str()
        assert re.search(r'^Mutation score: \d+\.\d%$', output, re.MULTILINE)
        assert output.index('Zapped:') < output.index('Mutation score:')

    def it_prints_the_json_percentage_as_the_score(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, sample=_SAMPLE, test_sample=_STRONG_POSITIVE_TESTS + _ADULT_TESTS)

        json_percentage = _summary(pytester_with_markers)['percentage']
        assert _line_value(result.stdout.str(), 'Mutation score:') == floor_percent(json_percentage)

    def it_prints_a_score_below_one_hundred_for_a_survivor(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, sample=_SAMPLE, test_sample=_WEAK_POSITIVE_TESTS)

        output = result.stdout.str()
        assert _counts(output)['Survived'] > 0
        assert _line_value(output, 'Mutation score:') == floor_percent(_summary(pytester_with_markers)['percentage'])

    def it_prints_neither_an_incomplete_warning_nor_an_errored_gremlins_section(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run(pytester_with_markers, sample=_SAMPLE, test_sample=_STRONG_POSITIVE_TESTS + _ADULT_TESTS)

        output = result.stdout.str()
        assert 'incomplete run' not in output
        assert _ERRORED_HEADER not in output

    def it_reports_the_complete_status_in_the_json_report(self, pytester_with_markers: pytest.Pytester) -> None:
        _run(pytester_with_markers, sample=_SAMPLE, test_sample=_STRONG_POSITIVE_TESTS + _ADULT_TESTS)

        assert _summary(pytester_with_markers)['evaluation_status'] == 'complete'


@pytest.mark.medium
class DescribePartialRun:
    """Some gremlins errored: the score is conservative and the run says it is incomplete."""

    @pytest.fixture
    def partial_output(self, pytester_with_markers: pytest.Pytester) -> str:
        result = _run(
            pytester_with_markers,
            sample=_SAMPLE,
            test_sample=_STRONG_POSITIVE_TESTS,
            test_adult=_ERRORS_UNDER_A_GREMLIN.format(function='is_adult', value=18),
        )
        return str(result.stdout.str())

    def it_warns_that_the_run_is_incomplete_with_the_json_counts(
        self, partial_output: str, pytester_with_markers: pytest.Pytester
    ) -> None:
        summary = _summary(pytester_with_markers)
        expected = (
            f'Warning: incomplete run: {summary["error"]} of {summary["eligible"]} gremlins errored '
            'and have no verdict.'
        )
        assert expected in partial_output.splitlines()

    def it_prints_the_conservative_score_from_the_json_percentage(
        self, partial_output: str, pytester_with_markers: pytest.Pytester
    ) -> None:
        json_percentage = _summary(pytester_with_markers)['percentage']
        expected = f'{floor_percent(json_percentage)} (conservative: errored gremlins count as not killed)'
        assert _line_value(partial_output, 'Mutation score:') == expected

    def it_prints_the_score_among_evaluated_gremlins(
        self, partial_output: str, pytester_with_markers: pytest.Pytester
    ) -> None:
        evaluated_score = _summary(pytester_with_markers)['evaluated_score']
        assert _line_value(partial_output, 'Score among evaluated gremlins:') == floor_percent(evaluated_score)

    def it_prints_the_completeness_as_evaluated_over_eligible(
        self, partial_output: str, pytester_with_markers: pytest.Pytester
    ) -> None:
        summary = _summary(pytester_with_markers)
        expected = f'{summary["evaluated"]} / {summary["eligible"]} gremlins ({summary["completeness"]:.0f}%)'
        assert _line_value(partial_output, 'Completeness:') == expected

    def it_agrees_with_the_json_report_on_every_count(
        self, partial_output: str, pytester_with_markers: pytest.Pytester
    ) -> None:
        summary = _summary(pytester_with_markers)
        counts = _counts(partial_output)
        assert counts['Zapped'] + counts['Survived'] + counts['Timeout'] == summary['evaluated']
        assert counts['Error'] == summary['error']
        assert summary['evaluation_status'] == 'partial'

    def it_lists_the_errored_gremlins(self, partial_output: str) -> None:
        assert _ERRORED_HEADER in partial_output
        assert 'sample.py:6' in partial_output

    def it_points_to_the_reports_for_the_full_error_output(self, partial_output: str) -> None:
        assert '--gremlin-report=json' in partial_output.split(_ERRORED_HEADER)[1]


@pytest.mark.medium
class DescribeFailedRun:
    """Every gremlin errored: no score is printed as if it were one."""

    @pytest.fixture
    def failed_output(self, pytester_with_markers: pytest.Pytester) -> str:
        result = _run(
            pytester_with_markers,
            sample=_SAMPLE,
            test_sample=_ERRORS_UNDER_A_GREMLIN.format(function='is_positive', value=1),
            test_adult=_ERRORS_UNDER_A_GREMLIN.format(function='is_adult', value=18),
        )
        return str(result.stdout.str())

    def it_says_no_gremlin_reached_a_verdict(self, failed_output: str, pytester_with_markers: pytest.Pytester) -> None:
        errors = _summary(pytester_with_markers)['error']
        assert (
            f'No gremlin reached a verdict: {errors} of {errors} errored. '
            'The score says nothing about the tests; fix the errors below first.'
        ) in failed_output

    def it_prints_no_mutation_score(self, failed_output: str) -> None:
        assert 'Mutation score' not in failed_output

    def it_lists_the_errored_gremlins_below_the_verdict_line(self, failed_output: str) -> None:
        assert failed_output.index('No gremlin reached a verdict') < failed_output.index(_ERRORED_HEADER)

    def it_shows_the_last_line_of_each_error(self, failed_output: str) -> None:
        errored_section = failed_output.split(_ERRORED_HEADER)[1]
        assert 'RuntimeError: the gremlin run cannot continue' in errored_section

    def it_agrees_with_the_json_report_on_the_failed_status(
        self, failed_output: str, pytester_with_markers: pytest.Pytester
    ) -> None:
        summary = _summary(pytester_with_markers)
        assert _counts(failed_output)['Error'] == summary['error']
        assert summary['evaluation_status'] == 'failed'


@pytest.mark.medium
class DescribeRunWithNoEligibleGremlins:
    """Every gremlin was pardoned: there is nothing to score."""

    @pytest.fixture
    def pardoned_output(self, pytester_with_markers: pytest.Pytester) -> str:
        result = _run(pytester_with_markers, sample=_PARDONED_SAMPLE, test_sample=_STRONG_POSITIVE_TESTS)
        return str(result.stdout.str())

    def it_says_no_gremlin_was_eligible(self, pardoned_output: str) -> None:
        assert re.search(r'^No eligible gremlins: every gremlin was pardoned', pardoned_output, re.MULTILINE)

    def it_prints_no_mutation_score(self, pardoned_output: str) -> None:
        assert 'Mutation score' not in pardoned_output

    def it_agrees_with_the_json_report_on_the_no_eligible_gremlins_status(
        self, pardoned_output: str, pytester_with_markers: pytest.Pytester
    ) -> None:
        summary = _summary(pytester_with_markers)
        assert _counts(pardoned_output)['Pardoned'] == summary['pardoned']
        assert summary['evaluation_status'] == 'no_eligible_gremlins'
