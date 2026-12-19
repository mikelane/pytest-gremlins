"""The opt-in completeness gate fails a run when too few gremlins reach a verdict (issue #1196).

Every test in the medium classes drives a real ``pytest --gremlins`` run. Gremlin runs error deterministically: a
test exits the interpreter with an unexpected code when ``ACTIVE_GREMLIN`` is set, so the unmutated suite passes
while each gremlin run that executes that test errors. Nothing depends on timing.
"""

from __future__ import annotations

from unittest.mock import (
    AsyncMock,
    MagicMock,
    patch,
)

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.plugin import (
    GremlinSession,
    pytest_terminal_summary,
)
from pytest_gremlins.reporting.score import MutationScore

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

_ERRORS_UNDER_A_GREMLIN = """
import os

import pytest
from sample import {function}


def test_{function}():
    if os.environ.get('ACTIVE_GREMLIN'):
        pytest.exit('stop', returncode=3)
    assert {function}({value}) is True
"""

_ALL_ERROR_FILES = {
    'sample': _SAMPLE,
    'test_positive': _ERRORS_UNDER_A_GREMLIN.format(function='is_positive', value=1),
    'test_adult': _ERRORS_UNDER_A_GREMLIN.format(function='is_adult', value=18),
}


def _run(pytester: pytest.Pytester, files: dict[str, str], *args: str) -> pytest.RunResult:
    pytester.makepyfile(**files)
    return pytester.runpytest_subprocess(*_COMMON_ARGS, *args)


@pytest.mark.medium
class DescribeFailedRunUnderTheGate:
    """Every gremlin errored, so completeness is 0% and any threshold above 0 fails the session."""

    def it_exits_non_zero_when_the_gate_is_set(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _ALL_ERROR_FILES, '--gremlin-min-completeness-pct=50')

        assert result.ret == pytest.ExitCode.TESTS_FAILED


_NOT_APPLIED_LINE = (
    'Completeness gate not applied: no eligible gremlins, so there is nothing to measure. '
    'This is not a pass on evidence.'
)


def _score(*, evaluated: int, errored: int, pardoned: int = 0) -> MutationScore:
    total = evaluated + errored + pardoned
    return MutationScore(
        total=total, zapped=evaluated, survived=0, timeout=0, error=errored, pardoned=pardoned, results=()
    )


def _summarize(
    monkeypatch: pytest.MonkeyPatch, score: MutationScore, *, min_completeness_pct: float | None, exitstatus: int = 0
) -> tuple[MagicMock | AsyncMock, list[str]]:
    """Run the terminal summary over ``score`` and return the stand-in ``pytest.exit`` and the printed lines."""
    filler_gremlin = MagicMock()  # opaque filler: attrs never accessed (from_results is patched); bare-mock: ok
    session = GremlinSession(
        enabled=True, gremlins=[filler_gremlin], report_formats=[], min_completeness_pct=min_completeness_pct
    )
    monkeypatch.setattr(plugin, '_session_for', lambda _config: session)
    reporter = MagicMock(spec=pytest.TerminalReporter)
    with (
        patch('pytest_gremlins.plugin.MutationScore.from_results', return_value=score),
        patch('pytest_gremlins.plugin.pytest.exit') as stand_in_exit,
    ):
        pytest_terminal_summary(reporter, exitstatus=exitstatus, config=MagicMock())  # dynamic attrs; bare-mock: ok
    lines = [str(call.args[0]) for call in reporter.write_line.call_args_list if call.args]
    return stand_in_exit, lines


@pytest.mark.small
class DescribeGateThreshold:
    """The gate compares completeness with the threshold; reaching it exactly passes."""

    def it_passes_a_run_exactly_at_the_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        exit_call, _ = _summarize(monkeypatch, _score(evaluated=29, errored=71), min_completeness_pct=29.0)

        exit_call.assert_not_called()

    def it_fails_a_run_just_below_the_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        exit_call, _ = _summarize(monkeypatch, _score(evaluated=28, errored=72), min_completeness_pct=29.0)

        assert exit_call.call_args.kwargs['returncode'] == 1

    def it_passes_a_partial_run_above_the_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        exit_call, _ = _summarize(monkeypatch, _score(evaluated=9, errored=1), min_completeness_pct=80.0)

        exit_call.assert_not_called()


@pytest.mark.small
class DescribeGateLine:
    """The gate states its outcome in one line: completeness, threshold and error count."""

    def it_names_the_completeness_threshold_and_error_count_when_it_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _, lines = _summarize(monkeypatch, _score(evaluated=28, errored=72), min_completeness_pct=29.0)

        assert (
            'Completeness gate failed: 28.0% of eligible gremlins reached a verdict (28 of 100), '
            'below the minimum of 29%; 72 errored.'
        ) in lines

    def it_exits_with_the_printed_gate_line_as_its_message(self, monkeypatch: pytest.MonkeyPatch) -> None:
        exit_call, lines = _summarize(monkeypatch, _score(evaluated=1, errored=2), min_completeness_pct=50.5)

        assert exit_call.call_args.args[0] in lines
        assert '50.5%' in exit_call.call_args.args[0]

    def it_states_the_pass_with_the_completeness_and_threshold(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _, lines = _summarize(monkeypatch, _score(evaluated=9, errored=1), min_completeness_pct=80.0)

        assert (
            'Completeness gate passed: 90.0% of eligible gremlins reached a verdict (9 of 10), '
            'at or above the minimum of 80%; 1 errored.'
        ) in lines

    def it_prints_no_gate_line_when_the_gate_is_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        exit_call, lines = _summarize(monkeypatch, _score(evaluated=0, errored=5), min_completeness_pct=None)

        exit_call.assert_not_called()
        assert not [line for line in lines if 'Completeness gate' in line]


@pytest.mark.small
class DescribeNoEligibleGremlins:
    """With nothing eligible there is nothing to be incomplete: the gate is not applied, and says so."""

    def it_does_not_fail_an_all_pardoned_run(self, monkeypatch: pytest.MonkeyPatch) -> None:
        exit_call, _ = _summarize(monkeypatch, _score(evaluated=0, errored=0, pardoned=3), min_completeness_pct=100.0)

        exit_call.assert_not_called()

    def it_says_the_gate_was_not_applied(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _, lines = _summarize(monkeypatch, _score(evaluated=0, errored=0, pardoned=3), min_completeness_pct=100.0)

        assert _NOT_APPLIED_LINE in lines


@pytest.mark.small
class DescribeExistingFailure:
    """An exit status that is already non-zero is kept, never replaced."""

    @pytest.mark.parametrize(
        'exitstatus', [pytest.ExitCode.TESTS_FAILED, pytest.ExitCode.INTERRUPTED, pytest.ExitCode.NO_TESTS_COLLECTED]
    )
    def it_does_not_replace_a_non_zero_exit_status(
        self, monkeypatch: pytest.MonkeyPatch, exitstatus: pytest.ExitCode
    ) -> None:
        exit_call, _ = _summarize(
            monkeypatch, _score(evaluated=0, errored=5), min_completeness_pct=50.0, exitstatus=exitstatus
        )

        exit_call.assert_not_called()

    def it_still_reports_the_gate_failure(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _, lines = _summarize(
            monkeypatch,
            _score(evaluated=0, errored=5),
            min_completeness_pct=50.0,
            exitstatus=pytest.ExitCode.INTERRUPTED,
        )

        assert [line for line in lines if line.startswith('Completeness gate failed:')]


_STRONG_TESTS = """
from sample import is_adult, is_positive


def test_is_positive():
    assert is_positive(1) is True
    assert is_positive(0) is False
    assert is_positive(-1) is False


def test_is_adult():
    assert is_adult(18) is True
    assert is_adult(17) is False
    assert is_adult(30) is True
"""

_PARTIAL_FILES = {
    'sample': _SAMPLE,
    'test_positive': _STRONG_TESTS.replace('test_is_adult', 'unused_is_adult'),
    'test_adult': _ERRORS_UNDER_A_GREMLIN.format(function='is_adult', value=18),
}

_COMPLETE_FILES = {'sample': _SAMPLE, 'test_sample': _STRONG_TESTS}


def _gate_lines(result: pytest.RunResult) -> list[str]:
    return [line for line in result.stdout.lines if line.startswith('Completeness gate')]


@pytest.mark.medium
class DescribeGateOnRealRuns:
    """The gate's outcome on real runs, with the reports it leaves behind."""

    def it_passes_a_complete_run_at_a_threshold_of_100(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _COMPLETE_FILES, '--gremlin-min-completeness-pct=100')

        assert result.ret == pytest.ExitCode.OK
        assert _gate_lines(result)[0].startswith('Completeness gate passed: 100.0%')

    def it_fails_a_partial_run_below_the_threshold(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _PARTIAL_FILES, '--gremlin-min-completeness-pct=100')

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        assert _gate_lines(result)[0].startswith('Completeness gate failed:')

    def it_passes_a_partial_run_above_the_threshold(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _PARTIAL_FILES, '--gremlin-min-completeness-pct=1')

        assert result.ret == pytest.ExitCode.OK
        assert _gate_lines(result)[0].startswith('Completeness gate passed:')

    def it_writes_the_json_and_html_reports_before_failing(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(
            pytester_with_markers, _ALL_ERROR_FILES, '--gremlin-min-completeness-pct=50', '--gremlin-report=json,html'
        )

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        assert pytester_with_markers.path.joinpath('coverage/gremlins/gremlins.json').is_file()
        assert pytester_with_markers.path.joinpath('coverage/gremlins/index.html').is_file()

    def it_keeps_the_exit_code_of_an_all_error_run_when_the_gate_is_unset(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run(pytester_with_markers, _ALL_ERROR_FILES)

        assert result.ret == pytest.ExitCode.OK
        assert _gate_lines(result) == []

    def it_does_not_fail_a_run_with_no_gremlins(self, pytester_with_markers: pytest.Pytester) -> None:
        files = {'sample': 'def name():\n    return "gremlin"\n', 'test_sample': _NO_GREMLIN_TESTS}

        result = _run(pytester_with_markers, files, '--gremlin-min-completeness-pct=100')

        assert result.ret == pytest.ExitCode.OK
        assert _gate_lines(result) == [_NOT_APPLIED_LINE]


_NO_GREMLIN_TESTS = """
from sample import name


def test_name():
    assert name() == 'gremlin'
"""


@pytest.mark.medium
class DescribeExecutionModes:
    """Serial, parallel and batch execution reach the same gate outcome."""

    @pytest.mark.parametrize(
        'mode_args',
        [(), ('--gremlin-parallel', '--gremlin-workers=2'), ('--gremlin-batch', '--gremlin-batch-size=2')],
        ids=['serial', 'parallel', 'batch'],
    )
    def it_fails_an_all_error_run_in_every_execution_mode(
        self, pytester_with_markers: pytest.Pytester, mode_args: tuple[str, ...]
    ) -> None:
        result = _run(pytester_with_markers, _ALL_ERROR_FILES, '--gremlin-min-completeness-pct=50', *mode_args)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        assert _gate_lines(result) == [
            'Completeness gate failed: 0.0% of eligible gremlins reached a verdict (0 of 4), '
            'below the minimum of 50%; 4 errored.'
        ]


@pytest.mark.medium
class DescribeInvalidThreshold:
    """A threshold outside 0 to 100, or not a number, is a usage error."""

    @pytest.mark.parametrize('value', ['-1', '100.5', 'nan', 'inf'])
    def it_rejects_an_out_of_range_value(self, pytester_with_markers: pytest.Pytester, value: str) -> None:
        result = _run(pytester_with_markers, _COMPLETE_FILES, f'--gremlin-min-completeness-pct={value}')

        assert result.ret == pytest.ExitCode.USAGE_ERROR
        assert '--gremlin-min-completeness-pct must be between 0 and 100' in result.stderr.str()

    def it_rejects_a_non_numeric_value(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _COMPLETE_FILES, '--gremlin-min-completeness-pct=most')

        assert result.ret == pytest.ExitCode.USAGE_ERROR
        assert '--gremlin-min-completeness-pct' in result.stderr.str()


@pytest.mark.medium
class DescribePyprojectThreshold:
    """``min-completeness-pct`` in ``[tool.pytest-gremlins]`` sets the gate; the command line overrides it."""

    def it_fails_an_all_error_run_from_the_pyproject_key(self, pytester_with_markers: pytest.Pytester) -> None:
        pytester_with_markers.makepyprojecttoml('[tool.pytest-gremlins]\nmin-completeness-pct = 50\n')

        result = _run(pytester_with_markers, _ALL_ERROR_FILES)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        assert _gate_lines(result)[0].startswith('Completeness gate failed:')

    def it_lets_the_command_line_override_the_pyproject_key(self, pytester_with_markers: pytest.Pytester) -> None:
        pytester_with_markers.makepyprojecttoml('[tool.pytest-gremlins]\nmin-completeness-pct = 100\n')

        result = _run(pytester_with_markers, _PARTIAL_FILES, '--gremlin-min-completeness-pct=1')

        assert result.ret == pytest.ExitCode.OK

    def it_rejects_an_out_of_range_pyproject_value(self, pytester_with_markers: pytest.Pytester) -> None:
        pytester_with_markers.makepyprojecttoml('[tool.pytest-gremlins]\nmin-completeness-pct = 101\n')

        result = _run(pytester_with_markers, _COMPLETE_FILES)

        assert result.ret == pytest.ExitCode.USAGE_ERROR
        assert 'min-completeness-pct must be between 0 and 100' in result.stderr.str()
