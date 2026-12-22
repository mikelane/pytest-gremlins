"""A failing Stryker or SonarQube writer is reported and does not stop the other report (issue #1245)."""

from __future__ import annotations

import logging
from unittest.mock import patch

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.plugin import GremlinSession
from pytest_gremlins.reporting.score import MutationScore

_ALL_ERRORED = MutationScore(total=4, zapped=0, survived=0, timeout=0, error=4, pardoned=0, results=())

_WRITER_BY_FORMAT = {
    'stryker': ('Stryker', 'pytest_gremlins.plugin._write_stryker_report'),
    'sonarqube': ('SonarQube', 'pytest_gremlins.plugin._write_sonarqube_report'),
}


@pytest.mark.medium
class DescribeAFailingStrykerOrSonarQubeWriter:
    @pytest.mark.parametrize('report_format', ['stryker', 'sonarqube'])
    @pytest.mark.parametrize('failure', [OSError('disk full'), ValueError('bad path')], ids=['os-error', 'value-error'])
    def it_records_the_failure_and_warns(
        self,
        pytester: pytest.Pytester,
        caplog: pytest.LogCaptureFixture,
        report_format: str,
        failure: Exception,
    ) -> None:
        display_name, writer_target = _WRITER_BY_FORMAT[report_format]
        config = pytester.parseconfig()
        gremlin_session = GremlinSession(enabled=True, report_formats=[report_format])
        plugin._install_session(config, gremlin_session)

        with patch(writer_target, side_effect=failure), caplog.at_level(logging.WARNING, logger=plugin.logger.name):
            plugin._write_file_reports(gremlin_session, config, _ALL_ERRORED)

        assert gremlin_session.report_lines == [f'{display_name} report write failed: {failure}']
        assert f'Failed to write {display_name} report: {failure}' in caplog.messages

    def it_still_writes_the_sonarqube_report_when_the_stryker_writer_fails(self, pytester: pytest.Pytester) -> None:
        config = pytester.parseconfig()
        gremlin_session = GremlinSession(enabled=True, report_formats=['stryker', 'sonarqube'])
        plugin._install_session(config, gremlin_session)

        with (
            patch('pytest_gremlins.plugin._write_stryker_report', side_effect=OSError('disk full')),
            patch('pytest_gremlins.plugin._write_sonarqube_report', return_value='sonarqube-issues.json'),
        ):
            plugin._write_file_reports(gremlin_session, config, _ALL_ERRORED)

        assert gremlin_session.report_lines == [
            'Stryker report write failed: disk full',
            'SonarQube report written to: sonarqube-issues.json',
        ]
