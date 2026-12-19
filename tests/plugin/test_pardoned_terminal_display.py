"""Tests that pardoned gremlins appear in terminal output and strict_pardons works."""

from __future__ import annotations

import ast
from unittest.mock import MagicMock

from _pytest.terminal import TerminalReporter
import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import (
    GateOutcome,
    GremlinSession,
    _evaluate_exit_gates,
    _set_session,
    pytest_terminal_summary,
)
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)
from pytest_gremlins.reporting.score import MutationScore

pytestmark = pytest.mark.usefixtures('hooks_read_global_session')


def _make_pardoned_gremlin() -> Gremlin:
    node = ast.parse('a // b', mode='eval').body
    return Gremlin(
        gremlin_id='g_term_001',
        file_path='src/example.py',
        line_number=5,
        original_node=node,
        mutated_node=node,
        operator_name='arithmetic',
        description='// to /',
        pardoned=True,
        pardon_reason='equivalent: floor division is integer arithmetic',
    )


def _make_survived_gremlin() -> Gremlin:
    node = ast.parse('a < b', mode='eval').body
    return Gremlin(
        gremlin_id='g_term_002',
        file_path='src/example.py',
        line_number=10,
        original_node=node,
        mutated_node=node,
        operator_name='comparison',
        description='< to <=',
    )


@pytest.mark.small
class DescribeTerminalSummaryPardoned:
    """Terminal summary must display pardoned count when pardons exist."""

    def it_displays_pardoned_count_line_when_pardons_exist(self) -> None:
        gremlin = _make_pardoned_gremlin()
        pardoned = GremlinResult(gremlin=gremlin, status=GremlinResultStatus.PARDONED)
        session = GremlinSession(enabled=True, gremlins=[gremlin], results=[pardoned])
        _set_session(session)

        written_lines: list[str] = []
        tr = MagicMock(spec=TerminalReporter)
        tr.config = MagicMock()  # TerminalReporter.config is set in __init__; bare-mock: ok
        tr.config.getoption.return_value = None
        tr.config.pluginmanager.get_plugin.return_value = None
        tr.write_line.side_effect = written_lines.append

        pytest_terminal_summary(tr, exitstatus=0, config=MagicMock())  # dynamic attrs; bare-mock: ok

        pardoned_lines = [line for line in written_lines if 'Pardoned' in line or 'pardoned' in line]
        assert pardoned_lines, f'No pardoned line found in terminal output: {written_lines}'
        assert any('1' in line for line in pardoned_lines), f'Pardoned count (1) not shown in output: {pardoned_lines}'

    def it_does_not_display_pardoned_line_when_no_pardons(self) -> None:
        gremlin = _make_survived_gremlin()
        survived = GremlinResult(gremlin=gremlin, status=GremlinResultStatus.SURVIVED)
        session = GremlinSession(enabled=True, gremlins=[gremlin], results=[survived])
        _set_session(session)

        written_lines: list[str] = []
        tr = MagicMock(spec=TerminalReporter)
        tr.config = MagicMock()  # TerminalReporter.config is set in __init__; bare-mock: ok
        tr.config.getoption.return_value = None
        tr.config.pluginmanager.get_plugin.return_value = None
        tr.write_line.side_effect = written_lines.append

        pytest_terminal_summary(tr, exitstatus=0, config=MagicMock())  # dynamic attrs; bare-mock: ok

        assert not any('Pardoned' in line or 'pardoned' in line for line in written_lines), (
            f'Unexpected pardoned line in terminal output: {written_lines}'
        )


@pytest.mark.small
class DescribeAuditPardonsTerminalListing:
    """--gremlin-audit-pardons must print each pardoned gremlin's details."""

    def it_shows_file_line_and_reason_for_each_pardoned_gremlin(self) -> None:
        gremlin = _make_pardoned_gremlin()
        pardoned = GremlinResult(gremlin=gremlin, status=GremlinResultStatus.PARDONED)
        session = GremlinSession(enabled=True, audit_pardons=True, gremlins=[gremlin], results=[pardoned])
        _set_session(session)

        written_lines: list[str] = []
        tr = MagicMock(spec=TerminalReporter)
        tr.config = MagicMock()  # TerminalReporter.config is set in __init__; bare-mock: ok
        tr.config.getoption.return_value = None
        tr.config.pluginmanager.get_plugin.return_value = None
        tr.write_line.side_effect = written_lines.append

        pytest_terminal_summary(tr, exitstatus=0, config=MagicMock())  # dynamic attrs; bare-mock: ok

        output = '\n'.join(written_lines)
        assert 'src/example.py' in output, f'File path missing from audit output: {written_lines}'
        assert '5' in output, f'Line number missing from audit output: {written_lines}'
        assert 'equivalent: floor division is integer arithmetic' in output, (
            f'Pardon reason missing from audit output: {written_lines}'
        )

    def it_does_not_show_audit_listing_when_flag_is_false(self) -> None:
        gremlin = _make_pardoned_gremlin()
        pardoned = GremlinResult(gremlin=gremlin, status=GremlinResultStatus.PARDONED)
        session = GremlinSession(enabled=True, audit_pardons=False, gremlins=[gremlin], results=[pardoned])
        _set_session(session)

        written_lines: list[str] = []
        tr = MagicMock(spec=TerminalReporter)
        tr.config = MagicMock()  # TerminalReporter.config is set in __init__; bare-mock: ok
        tr.config.getoption.return_value = None
        tr.config.pluginmanager.get_plugin.return_value = None
        tr.write_line.side_effect = written_lines.append

        pytest_terminal_summary(tr, exitstatus=0, config=MagicMock())  # dynamic attrs; bare-mock: ok

        assert not any('equivalent: floor division' in line for line in written_lines), (
            f'Audit output appeared when audit_pardons=False: {written_lines}'
        )


def _strict_pardons_outcomes(*, strict_pardons: bool) -> list[GateOutcome]:
    gremlin = _make_pardoned_gremlin()
    pardoned = GremlinResult(gremlin=gremlin, status=GremlinResultStatus.PARDONED)
    session = GremlinSession(enabled=True, strict_pardons=strict_pardons, gremlins=[gremlin], results=[pardoned])
    return _evaluate_exit_gates(session, MutationScore.from_results(session.results))


@pytest.mark.small
class DescribeStrictPardonsCIFailure:
    """--strict-pardons must fail the gate when any pardons exist."""

    def it_fails_the_gate_when_strict_pardons_is_true_and_pardons_exist(self) -> None:
        outcomes = _strict_pardons_outcomes(strict_pardons=True)

        assert outcomes == [
            GateOutcome(
                terminal_line='Strict pardons failed: 1 pardoned gremlins exist',
                failure_message=(
                    '--strict-pardons: 1 pardoned gremlins exist. Zap the 1 pardoned gremlins or drop --strict-pardons.'
                ),
                failed=True,
            )
        ]

    def it_names_the_pardoned_count_in_the_failure_message(self) -> None:
        outcomes = _strict_pardons_outcomes(strict_pardons=True)

        assert [outcome.failure_message for outcome in outcomes] == [
            '--strict-pardons: 1 pardoned gremlins exist. Zap the 1 pardoned gremlins or drop --strict-pardons.'
        ]

    def it_passes_the_gate_when_strict_pardons_is_false_and_pardons_exist(self) -> None:
        outcomes = _strict_pardons_outcomes(strict_pardons=False)

        assert outcomes == []

    def it_logs_a_warning_when_the_gate_fails(self, caplog: pytest.LogCaptureFixture) -> None:
        with caplog.at_level('WARNING', logger='pytest_gremlins.plugin'):
            _strict_pardons_outcomes(strict_pardons=True)

        assert [record.getMessage() for record in caplog.records] == [
            'strict-pardons failed: 1 pardoned gremlins exist'
        ]

    def it_passes_the_gate_when_strict_pardons_is_true_and_no_pardons_exist(self) -> None:
        session = GremlinSession(enabled=True, strict_pardons=True)
        score = MutationScore(total=4, zapped=4, survived=0, timeout=0, error=0, pardoned=0, results=())

        outcomes = _evaluate_exit_gates(session, score)

        assert outcomes == []


@pytest.mark.small
class DescribeGateOrder:
    """Every failing pardon gate is reported, strict first, then the percentage ceiling, then the count ceiling."""

    def it_returns_each_failing_pardon_gate_in_order(self) -> None:
        session = GremlinSession(enabled=True, strict_pardons=True, max_pardons_pct=10.0, max_pardons=1)
        score = MutationScore(total=10, zapped=8, survived=0, timeout=0, error=0, pardoned=2, results=())

        outcomes = _evaluate_exit_gates(session, score)

        assert [outcome.failure_message for outcome in outcomes] == [
            '--strict-pardons: 2 pardoned gremlins exist. Zap the 2 pardoned gremlins or drop --strict-pardons.',
            'Pardoned gremlins (20.0%) exceed the 10.0% limit.'
            ' Zap the 2 pardoned gremlins or raise --gremlin-max-pardons-pct.',
            '--max-pardons=1 exceeded — 2 pardons active (limit: 1).'
            ' Zap the 2 pardoned gremlins or raise --max-pardons.',
        ]
