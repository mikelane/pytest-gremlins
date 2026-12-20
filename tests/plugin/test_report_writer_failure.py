"""A report writer that fails must neither skip the exit-status gates nor stop the other report (issue #1208)."""

from __future__ import annotations

import contextlib
from unittest.mock import patch

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.plugin import GremlinSession
from pytest_gremlins.reporting.score import MutationScore

_ALL_ERRORED = MutationScore(total=4, zapped=0, survived=0, timeout=0, error=4, pardoned=0, results=())
_SURROGATE_CRASH = UnicodeEncodeError('utf-8', 'x', 0, 1, 'surrogates not allowed')


@pytest.mark.medium
class DescribeGatesSurviveAReportWriterCrash:
    def it_still_decides_the_completeness_gate_when_the_html_writer_raises_a_unicode_error(
        self, pytester: pytest.Pytester
    ) -> None:
        config = pytester.parseconfig()
        gremlin_session = GremlinSession(enabled=True, report_formats=['html'], min_completeness_pct=50.0)
        plugin._install_session(config, gremlin_session)
        session = pytest.Session.from_config(config)
        session.exitstatus = pytest.ExitCode.OK

        with (
            patch('pytest_gremlins.plugin._run_gremlins_after_baseline'),
            patch('pytest_gremlins.plugin.MutationScore.from_results', return_value=_ALL_ERRORED),
            patch('pytest_gremlins.plugin._write_html_report', side_effect=RuntimeError('writer crashed')),
            contextlib.suppress(RuntimeError),
        ):
            plugin.pytest_sessionfinish(session, 0)

        assert session.exitstatus == pytest.ExitCode.TESTS_FAILED


@pytest.mark.medium
class DescribeAFailingReportWriter:
    def it_still_writes_the_json_report_when_the_html_writer_raises_a_value_error(
        self, pytester: pytest.Pytester
    ) -> None:
        config = pytester.parseconfig()
        gremlin_session = GremlinSession(enabled=True, report_formats=['html', 'json'])
        plugin._install_session(config, gremlin_session)

        with (
            patch('pytest_gremlins.plugin._write_html_report', side_effect=_SURROGATE_CRASH),
            patch('pytest_gremlins.plugin._write_json_report', return_value='gremlins.json'),
        ):
            plugin._write_file_reports(gremlin_session, config, _ALL_ERRORED)

        assert gremlin_session.report_lines == [
            f'HTML report write failed: {_SURROGATE_CRASH}',
            'JSON report written to: gremlins.json',
        ]
        assert gremlin_session.json_report_written is True

    def it_records_a_json_value_error_as_a_failed_write(self, pytester: pytest.Pytester) -> None:
        config = pytester.parseconfig()
        gremlin_session = GremlinSession(enabled=True, report_formats=['json'])
        plugin._install_session(config, gremlin_session)

        with patch('pytest_gremlins.plugin._write_json_report', side_effect=ValueError('bad path')):
            plugin._write_file_reports(gremlin_session, config, _ALL_ERRORED)

        assert gremlin_session.report_lines == ['JSON report write failed: bad path']
        assert gremlin_session.json_report_written is False
