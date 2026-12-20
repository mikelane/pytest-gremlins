"""Report files are written in ``pytest_sessionfinish``, so they exist without the terminal reporter (issue #1208).

pytest calls ``pytest_terminal_summary`` only when the terminal reporter is loaded. With ``-p no:terminal`` a report
that is written there is never written, and nothing says so. The medium tests drive a real ``pytest --gremlins`` run
in a child process; the small tests pin the completeness gate's pointer text.
"""

from __future__ import annotations

import pytest

from pytest_gremlins.reporting.console import completeness_gate_line
from pytest_gremlins.reporting.score import MutationScore

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_COMMON_ARGS = ('--gremlins', '--gremlin-targets=sample.py', '-p', 'no:cacheprovider')

_SAMPLE = """
def is_positive(x):
    return x > 0
"""

_ERRORING_TEST = """
import os

import pytest
from sample import is_positive


def test_is_positive():
    if os.environ.get('ACTIVE_GREMLIN'):
        pytest.exit('stop', returncode=3)
    assert is_positive(1) is True
"""

_PASSING_TEST = """
from sample import is_positive


def test_is_positive():
    assert is_positive(1) is True
    assert is_positive(-1) is False
    assert is_positive(0) is False
"""


def _run(pytester: pytest.Pytester, test_source: str, *args: str) -> pytest.RunResult:
    pytester.makepyfile(sample=_SAMPLE, test_sample=test_source)
    return pytester.runpytest_subprocess(*_COMMON_ARGS, *args)


@pytest.mark.medium
class DescribeReportFilesWithoutTheTerminalReporter:
    """Each ``--gremlin-report`` format writes its file whether or not the terminal reporter is loaded."""

    @pytest.mark.parametrize(
        ('report_format', 'expected_file'),
        [
            pytest.param('json', 'coverage/gremlins/gremlins.json', id='json'),
            pytest.param('html', 'coverage/gremlins/index.html', id='html'),
        ],
    )
    def it_writes_the_report_file(
        self, pytester_with_markers: pytest.Pytester, report_format: str, expected_file: str
    ) -> None:
        result = _run(pytester_with_markers, _PASSING_TEST, '-p', 'no:terminal', f'--gremlin-report={report_format}')

        assert result.ret == pytest.ExitCode.OK
        assert (pytester_with_markers.path / expected_file).is_file()

    def it_says_on_stderr_where_each_report_went(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _PASSING_TEST, '-p', 'no:terminal', '--gremlin-report=html,json')

        errors = result.stderr.str()
        assert 'HTML report written to:' in errors
        assert 'JSON report written to:' in errors

    def it_writes_the_report_of_a_run_that_fails_a_gate(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(
            pytester_with_markers,
            _ERRORING_TEST,
            '-p',
            'no:terminal',
            '--gremlin-report=json',
            '--gremlin-min-completeness-pct=50',
        )

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        assert (pytester_with_markers.path / 'coverage/gremlins/gremlins.json').is_file()


@pytest.mark.medium
class DescribeReportFilesWithTheTerminalReporter:
    """With the terminal reporter loaded the files are written as before and the summary prints their locations."""

    def it_writes_the_files_and_prints_their_locations_in_the_summary(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run(pytester_with_markers, _PASSING_TEST, '--gremlin-report=html,json')

        assert (pytester_with_markers.path / 'coverage/gremlins/gremlins.json').is_file()
        assert (pytester_with_markers.path / 'coverage/gremlins/index.html').is_file()
        result.stdout.fnmatch_lines(
            [
                'HTML report written to: *coverage/gremlins/index.html',
                'JSON report written to: *coverage/gremlins/gremlins.json',
            ]
        )

    def it_prints_the_locations_once_and_not_on_stderr(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _PASSING_TEST, '--gremlin-report=json')

        assert result.stdout.str().count('JSON report written to:') == 1
        assert 'JSON report written to:' not in result.stderr.str()


@pytest.mark.medium
class DescribeCompletenessMessageWithoutTheTerminalReporter:
    """Without the terminal reporter there is no ``Top errored gremlins`` section to point at."""

    _GATE = '--gremlin-min-completeness-pct=50'

    def it_does_not_point_at_a_top_errored_section(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _ERRORING_TEST, '-p', 'no:terminal', self._GATE)

        assert 'Completeness gate failed' in result.stderr.str()
        assert 'Top errored gremlins' not in result.stderr.str()

    def it_does_not_point_at_the_json_report_when_none_was_written(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run(pytester_with_markers, _ERRORING_TEST, '-p', 'no:terminal', self._GATE)

        assert 'error_output' not in result.stderr.str()

    def it_points_at_the_json_report_when_one_was_written(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _ERRORING_TEST, '-p', 'no:terminal', '--gremlin-report=json', self._GATE)

        assert 'error_output field of the JSON report' in result.stderr.str()
        assert 'Top errored gremlins' not in result.stderr.str()


_SCORE_WITH_ERRORS = MutationScore(total=4, zapped=0, survived=0, timeout=0, error=4, pardoned=0, results=())
_MINIMUM_ADVICE = 'to accept this, lower --gremlin-min-completeness-pct or min-completeness-pct.'


@pytest.mark.small
class DescribeCompletenessGateAdvice:
    """A failing gate points only at output that exists."""

    def it_points_at_both_by_default(self) -> None:
        line = completeness_gate_line(_SCORE_WITH_ERRORS, 50.0)

        assert 'See "Top errored gremlins" above and the error_output field of the JSON report; ' in line

    def it_drops_the_top_errored_section_when_the_summary_does_not_print(self) -> None:
        line = completeness_gate_line(_SCORE_WITH_ERRORS, 50.0, top_errored_section=False)

        assert 'See the error_output field of the JSON report; ' in line
        assert 'Top errored gremlins' not in line

    def it_drops_the_json_report_when_none_was_written(self) -> None:
        line = completeness_gate_line(_SCORE_WITH_ERRORS, 50.0, json_error_output=False)

        assert 'See "Top errored gremlins" above; ' in line
        assert 'error_output' not in line

    def it_gives_only_the_threshold_advice_when_there_is_nothing_to_see(self) -> None:
        line = completeness_gate_line(_SCORE_WITH_ERRORS, 50.0, top_errored_section=False, json_error_output=False)

        assert line.endswith(f'4 errored. {_MINIMUM_ADVICE[0].upper()}{_MINIMUM_ADVICE[1:]}')
        assert 'See' not in line
