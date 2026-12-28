"""A run whose API callback raised withholds its reports: the summary and the report writer both stand down."""

from __future__ import annotations

from unittest.mock import (
    MagicMock,
    call,
    patch,
)

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import (
    GremlinSession,
    _write_session_reports,
    pytest_terminal_summary,
)


def _withheld_session() -> GremlinSession:
    session = GremlinSession(enabled=True, gremlins=[MagicMock(spec=Gremlin)], report_formats=['json'])
    session.reports_withheld = True
    session.terminal_notices.extend(['the plan callback raised', 'no reports were written'])
    return session


def _pytest_session(
    monkeypatch: pytest.MonkeyPatch, gremlin_session: GremlinSession, terminal_plugin: object | None
) -> MagicMock:
    monkeypatch.setattr(plugin, '_session_for', lambda _config: gremlin_session)
    monkeypatch.setattr(plugin, '_is_xdist_worker', lambda _config: False)
    pytest_session = MagicMock(spec=pytest.Session)
    pytest_session.config = MagicMock(spec=pytest.Config)
    pytest_session.config.pluginmanager = MagicMock(spec=pytest.PytestPluginManager)
    pytest_session.config.pluginmanager.get_plugin.return_value = terminal_plugin
    return pytest_session


@pytest.mark.small
class DescribeTerminalSummaryOfAWithheldRun:
    """The summary prints the notices and nothing after them."""

    def it_writes_only_the_notices(self, monkeypatch: pytest.MonkeyPatch) -> None:
        gremlin_session = _withheld_session()
        monkeypatch.setattr(plugin, '_session_for', lambda _config: gremlin_session)
        reporter = MagicMock(spec=pytest.TerminalReporter)

        with patch('pytest_gremlins.plugin.MutationScore.from_results') as build_score:
            pytest_terminal_summary(reporter, 0, MagicMock(spec=pytest.Config))

        assert reporter.mock_calls == [
            call.write_line('the plan callback raised'),
            call.write_line('no reports were written'),
        ]
        assert build_score.call_count == 0


@pytest.mark.small
class DescribeWriteSessionReportsOfAWithheldRun:
    """The report writer writes no files, keeps no score and prints to stderr only when no terminal will."""

    def it_writes_no_reports_and_keeps_no_score(self, monkeypatch: pytest.MonkeyPatch) -> None:
        gremlin_session = _withheld_session()
        pytest_session = _pytest_session(
            monkeypatch, gremlin_session, terminal_plugin=MagicMock(spec=pytest.TerminalReporter)
        )

        with patch('pytest_gremlins.plugin._write_file_reports') as write_reports:
            _write_session_reports(pytest_session)

        assert write_reports.call_count == 0
        assert gremlin_session.gate_score is None

    def it_leaves_stderr_empty_when_a_terminal_reporter_will_print_the_notices(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        pytest_session = _pytest_session(
            monkeypatch, _withheld_session(), terminal_plugin=MagicMock(spec=pytest.TerminalReporter)
        )

        _write_session_reports(pytest_session)

        assert capsys.readouterr().err == ''

    def it_prints_the_notices_to_stderr_without_a_terminal_reporter(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        pytest_session = _pytest_session(monkeypatch, _withheld_session(), terminal_plugin=None)

        with patch('pytest_gremlins.plugin._write_file_reports') as write_reports:
            _write_session_reports(pytest_session)

        assert capsys.readouterr().err.splitlines() == ['the plan callback raised', 'no reports were written']
        assert write_reports.call_count == 0
