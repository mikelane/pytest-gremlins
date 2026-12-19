"""The exit-status gates decide in ``pytest_sessionfinish``, so they hold without the terminal reporter (issue #1204).

The medium tests drive a real ``pytest --gremlins`` run in a child process. With ``-p no:terminal`` pytest never calls
``pytest_terminal_summary``, so a gate that lives there neither fails the run nor prints anything. The small tests pin
what ``_decide_exit_gates`` and its printing helpers do with each outcome, message for message.
"""

from __future__ import annotations

from unittest.mock import (
    MagicMock,
    patch,
)

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.plugin import (
    GateOutcome,
    GremlinSession,
    _decide_exit_gates,
    _print_gate_failure,
    _write_gate_outcomes,
)
from pytest_gremlins.reporting.score import MutationScore

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_COMMON_ARGS = ('--gremlins', '--gremlin-targets=sample.py', '-p', 'no:cacheprovider')

_PARDONED_SAMPLE = """
def add(a, b):
    return a + b  # gremlin: pardon[equivalent] addition is equivalent here
"""

_PARDONED_TEST = """
from sample import add


def test_add():
    assert add(2, 3) == 5
"""

_PARDONED_AND_ERRORING_SAMPLE = """
def is_positive(x):
    return x > 0


def add(a, b):
    return a + b  # gremlin: pardon[equivalent] addition is equivalent here
"""

_PARDONED_AND_ERRORING_TEST = """
import os

import pytest
from sample import add, is_positive


def test_is_positive():
    if os.environ.get('ACTIVE_GREMLIN'):
        pytest.exit('stop', returncode=3)
    assert is_positive(1) is True


def test_add():
    assert add(2, 3) == 5
"""

_ERRORING_SAMPLE = """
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

_PARDONED_FILES = {'sample': _PARDONED_SAMPLE, 'test_sample': _PARDONED_TEST}
_ERRORING_FILES = {'sample': _ERRORING_SAMPLE, 'test_sample': _ERRORING_TEST}
_BOTH_FILES = {'sample': _PARDONED_AND_ERRORING_SAMPLE, 'test_sample': _PARDONED_AND_ERRORING_TEST}


def _run(pytester: pytest.Pytester, files: dict[str, str], *args: str) -> pytest.RunResult:
    pytester.makepyfile(**files)
    return pytester.runpytest_subprocess(*_COMMON_ARGS, *args)


@pytest.mark.medium
class DescribeGatesWithoutTheTerminalReporter:
    """A failing gate exits non-zero and says which gate failed on stderr, whatever the terminal reporter does."""

    @pytest.mark.parametrize(
        ('files', 'gate_args', 'expected_stderr'),
        [
            pytest.param(_PARDONED_FILES, ('--strict-pardons',), '--strict-pardons', id='strict-pardons'),
            pytest.param(_PARDONED_FILES, ('--max-pardons=0',), '--max-pardons=0', id='max-pardons'),
            pytest.param(
                _PARDONED_FILES, ('--gremlin-max-pardons-pct=0',), 'exceed the 0.0% limit', id='max-pardons-pct'
            ),
            pytest.param(
                _ERRORING_FILES, ('--gremlin-min-completeness-pct=50',), 'Completeness gate failed', id='completeness'
            ),
        ],
    )
    def it_exits_non_zero_and_names_the_failed_gate_on_stderr(
        self,
        pytester_with_markers: pytest.Pytester,
        files: dict[str, str],
        gate_args: tuple[str, ...],
        expected_stderr: str,
    ) -> None:
        result = _run(pytester_with_markers, files, '-p', 'no:terminal', *gate_args)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        assert expected_stderr in result.stderr.str()

    def it_exits_zero_and_prints_nothing_when_no_gate_fails(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _PARDONED_FILES, '-p', 'no:terminal', '--max-pardons=5')

        assert result.ret == pytest.ExitCode.OK
        errors = result.stderr.str()
        assert 'Exit:' not in errors
        assert 'exceeded' not in errors


@pytest.mark.medium
class DescribeEveryFailingGateIsPrinted:
    """A run that fails a pardon gate and the completeness gate prints both gates' lines."""

    _GATES = ('--max-pardons=0', '--gremlin-min-completeness-pct=50')

    def it_prints_both_lines_with_the_terminal_reporter(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _BOTH_FILES, *self._GATES)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        output = result.stdout.str()
        assert 'Max pardons exceeded' in output
        assert 'Completeness gate failed' in output

    def it_prints_both_lines_to_stderr_without_the_terminal_reporter(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run(pytester_with_markers, _BOTH_FILES, '-p', 'no:terminal', *self._GATES)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        errors = result.stderr.str()
        assert 'Max pardons exceeded' in errors
        assert errors.count('Completeness gate failed') == 1


@pytest.mark.medium
class DescribeGatesWithTheTerminalReporter:
    """With the terminal reporter on, a failing gate still exits 1 and writes its exit message to stderr."""

    @pytest.mark.parametrize(
        ('gate_args', 'expected_exit_line_start'),
        [
            pytest.param(('--strict-pardons',), 'Exit: --strict-pardons: ', id='strict-pardons'),
            pytest.param(('--max-pardons=0',), 'Exit: --max-pardons=0 exceeded', id='max-pardons'),
            pytest.param(
                ('--gremlin-max-pardons-pct=0',), 'Exit: Pardoned gremlins (100.0%) exceed the 0.0% limit.', id='pct'
            ),
        ],
    )
    def it_exits_with_tests_failed_and_writes_the_exit_message_but_not_the_gate_line_to_stderr(
        self, pytester_with_markers: pytest.Pytester, gate_args: tuple[str, ...], expected_exit_line_start: str
    ) -> None:
        result = _run(pytester_with_markers, _PARDONED_FILES, *gate_args)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        errors = result.stderr.str()
        assert expected_exit_line_start in errors
        assert 'Max pardons exceeded' not in errors
        assert 'Strict pardons failed' not in errors


_MAX_PARDONS_LINE = 'Max pardons exceeded: 7 pardoned gremlins — limit is 5'
_MAX_PARDONS_MESSAGE = (
    '--max-pardons=5 exceeded — 7 pardons active (limit: 5). Zap the 7 pardoned gremlins or raise --max-pardons.'
)
_SEVEN_PARDONED = MutationScore(total=10, zapped=3, survived=0, timeout=0, error=0, pardoned=7, results=())


def _decide(
    monkeypatch: pytest.MonkeyPatch,
    gremlin_session: GremlinSession | None,
    *,
    terminal_plugin: object | None = None,
    is_worker: bool = False,
    exitstatus: int = pytest.ExitCode.OK,
) -> MagicMock:
    """Decide the gates for ``gremlin_session`` over seven pardons of ten and return the stand-in pytest session."""
    monkeypatch.setattr(plugin, '_session_for', lambda _config: gremlin_session)
    monkeypatch.setattr(plugin, '_is_xdist_worker', lambda _config: is_worker)
    pytest_session = MagicMock(spec=pytest.Session)
    pytest_session.exitstatus = exitstatus
    pytest_session.config = MagicMock(spec=pytest.Config)
    pytest_session.config.pluginmanager = MagicMock(spec=pytest.PytestPluginManager)
    pytest_session.config.pluginmanager.get_plugin.return_value = terminal_plugin
    with patch('pytest_gremlins.plugin.MutationScore.from_results', return_value=_SEVEN_PARDONED):
        _decide_exit_gates(pytest_session)
    return pytest_session


@pytest.mark.small
class DescribeDecideExitGates:
    """``_decide_exit_gates`` turns any failing gate into exit status 1 and says why on stderr."""

    @pytest.mark.parametrize(
        'gremlin_session',
        [
            pytest.param(GremlinSession(enabled=True, strict_pardons=True), id='strict-pardons'),
            pytest.param(GremlinSession(enabled=True, max_pardons=5), id='max-pardons'),
            pytest.param(GremlinSession(enabled=True, max_pardons_pct=50.0), id='max-pardons-pct'),
        ],
    )
    def it_sets_tests_failed_when_a_pardon_gate_fails(
        self, monkeypatch: pytest.MonkeyPatch, gremlin_session: GremlinSession
    ) -> None:
        pytest_session = _decide(monkeypatch, gremlin_session)

        assert pytest_session.exitstatus == pytest.ExitCode.TESTS_FAILED

    def it_keeps_exit_status_ok_when_every_gate_passes(self, monkeypatch: pytest.MonkeyPatch) -> None:
        pytest_session = _decide(monkeypatch, GremlinSession(enabled=True, max_pardons=7))

        assert pytest_session.exitstatus == pytest.ExitCode.OK

    def it_keeps_an_existing_non_zero_exit_status_when_a_pardon_gate_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytest_session = _decide(
            monkeypatch, GremlinSession(enabled=True, max_pardons=5), exitstatus=pytest.ExitCode.INTERRUPTED
        )

        assert pytest_session.exitstatus == pytest.ExitCode.INTERRUPTED

    def it_writes_only_the_exit_message_when_the_terminal_reporter_is_loaded(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _decide(monkeypatch, GremlinSession(enabled=True, max_pardons=5), terminal_plugin=object())

        assert capsys.readouterr().err == f'Exit: {_MAX_PARDONS_MESSAGE}\n'

    def it_writes_the_gate_line_before_the_exit_message_without_the_terminal_reporter(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _decide(monkeypatch, GremlinSession(enabled=True, max_pardons=5), terminal_plugin=None)

        assert capsys.readouterr().err == f'{_MAX_PARDONS_LINE}\nExit: {_MAX_PARDONS_MESSAGE}\n'

    def it_records_the_outcomes_on_the_session_for_the_terminal_summary(self, monkeypatch: pytest.MonkeyPatch) -> None:
        gremlin_session = GremlinSession(enabled=True, max_pardons=5)

        _decide(monkeypatch, gremlin_session)

        assert gremlin_session.gate_outcomes == [
            GateOutcome(terminal_line=_MAX_PARDONS_LINE, failure_message=_MAX_PARDONS_MESSAGE, failed=True)
        ]


@pytest.mark.small
class DescribeDecideExitGatesSkips:
    """Only a controller session that ran mutation testing decides gates; any other leaves the run alone."""

    @pytest.mark.parametrize(
        ('gremlin_session', 'is_worker'),
        [
            pytest.param(None, False, id='no-gremlin-session'),
            pytest.param(GremlinSession(enabled=False, max_pardons=5), False, id='gremlins-disabled'),
            pytest.param(GremlinSession(enabled=True, max_pardons=5), True, id='xdist-worker'),
        ],
    )
    def it_leaves_the_exit_status_and_stderr_untouched(
        self,
        monkeypatch: pytest.MonkeyPatch,
        capsys: pytest.CaptureFixture[str],
        gremlin_session: GremlinSession | None,
        is_worker: bool,
    ) -> None:
        pytest_session = _decide(monkeypatch, gremlin_session, is_worker=is_worker)

        assert pytest_session.exitstatus == pytest.ExitCode.OK
        assert capsys.readouterr().err == ''


@pytest.mark.small
class DescribePrintGateFailure:
    """A failing gate's stderr text: its line only when nothing else prints it, and never the same text twice."""

    @pytest.mark.parametrize(
        ('outcome', 'include_terminal_line', 'expected_err'),
        [
            pytest.param(
                GateOutcome(terminal_line=None, failure_message='m', failed=True),
                True,
                'Exit: m\n',
                id='no-terminal-line',
            ),
            pytest.param(
                GateOutcome(terminal_line='line', failure_message='m', failed=True),
                True,
                'line\nExit: m\n',
                id='line-included',
            ),
            pytest.param(
                GateOutcome(terminal_line='line', failure_message='m', failed=True),
                False,
                'Exit: m\n',
                id='line-left-to-the-terminal-summary',
            ),
            pytest.param(
                GateOutcome(terminal_line='same', failure_message='same', failed=True),
                True,
                'Exit: same\n',
                id='line-equal-to-the-message-printed-once',
            ),
            pytest.param(
                GateOutcome(terminal_line='line', failure_message=None, failed=True),
                True,
                'line\n',
                id='no-failure-message-prints-no-exit-line',
            ),
        ],
    )
    def it_writes_the_expected_stderr_text(
        self,
        capsys: pytest.CaptureFixture[str],
        outcome: GateOutcome,
        include_terminal_line: bool,
        expected_err: str,
    ) -> None:
        _print_gate_failure(outcome, include_terminal_line=include_terminal_line)

        assert capsys.readouterr().err == expected_err


@pytest.mark.small
class DescribeWriteGateOutcomes:
    """The terminal summary prints each gate line once, in its markup, and skips a gate that has no line."""

    def it_writes_each_line_with_its_markup_and_skips_an_outcome_without_a_line(self) -> None:
        reporter = MagicMock(spec=pytest.TerminalReporter)
        gremlin_session = GremlinSession(
            enabled=True,
            gate_outcomes=[
                GateOutcome(terminal_line=None, failure_message='strict', failed=True),
                GateOutcome(terminal_line='plain', failure_message=None, failed=False),
                GateOutcome(terminal_line='loud', failure_message='loud', failed=True, emphasized=True),
            ],
        )

        _write_gate_outcomes(reporter, gremlin_session)

        assert [(call.args, call.kwargs) for call in reporter.write_line.call_args_list] == [
            (('plain',), {}),
            (('loud',), {'red': True, 'bold': True}),
        ]
