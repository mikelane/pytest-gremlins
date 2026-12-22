"""``--gremlin-report`` accepts ``stryker`` and ``sonarqube`` and writes those files from a real run (issue #1245)."""

from __future__ import annotations

import json
from pathlib import Path

from _pytest.outcomes import Exit
import pytest

from pytest_gremlins.config import load_config
from pytest_gremlins.plugin import _parse_cli_report_formats

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_SAMPLE = """
def is_positive(x):
    return x > 0
"""

_TEST_SAMPLE = """
from sample import is_positive


def test_is_positive():
    assert is_positive(1) is True
"""

_COMMON_ARGS = (
    '--gremlins',
    '--gremlin-targets=sample.py',
    '--gremlin-operators=comparison',
    '-p',
    'no:cacheprovider',
)


def _run(pytester: pytest.Pytester, report: str) -> pytest.RunResult:
    pytester.makepyfile(sample=_SAMPLE, test_sample=_TEST_SAMPLE)
    return pytester.runpytest_subprocess(*_COMMON_ARGS, f'--gremlin-report={report}')


def _report_path(pytester: pytest.Pytester, name: str) -> Path:
    return pytester.path / 'coverage' / 'gremlins' / name


@pytest.mark.small
class DescribeReportFormatParsing:
    @pytest.mark.parametrize('name', ['stryker', 'sonarqube'])
    def it_accepts_the_export_formats_on_the_command_line(self, name: str) -> None:
        assert _parse_cli_report_formats(name) == [name]

    def it_combines_export_formats_with_the_existing_ones(self) -> None:
        assert _parse_cli_report_formats('json,stryker,sonarqube') == ['json', 'stryker', 'sonarqube']

    def it_still_rejects_an_unknown_format(self) -> None:
        with pytest.raises(Exit, match='stryker'):
            _parse_cli_report_formats('xml')


@pytest.mark.medium
class DescribeReportFormatsInPyproject:
    @pytest.mark.parametrize('name', ['stryker', 'sonarqube'])
    def it_accepts_the_export_formats_in_pyproject(self, tmp_path: Path, name: str) -> None:
        (tmp_path / 'pyproject.toml').write_text(f'[tool.pytest-gremlins]\nreport = ["json", "{name}"]\n')

        assert load_config(tmp_path).report == ['json', name]


@pytest.mark.medium
class DescribeStrykerReport:
    def it_writes_a_stryker_report_that_follows_the_schema_structure(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run(pytester_with_markers, 'stryker')

        report = json.loads(_report_path(pytester_with_markers, 'mutation-report.json').read_text())
        (file_result,) = report['files'].values()
        mutant = file_result['mutants'][0]
        assert report['schemaVersion'] == '1.0'
        assert {'start', 'end'} <= set(mutant['location'])
        result.stdout.fnmatch_lines(['Stryker report written to: *mutation-report.json'])

    def it_writes_stryker_and_json_reports_together(self, pytester_with_markers: pytest.Pytester) -> None:
        _run(pytester_with_markers, 'json,stryker')

        assert _report_path(pytester_with_markers, 'gremlins.json').exists()
        assert _report_path(pytester_with_markers, 'mutation-report.json').exists()


@pytest.mark.medium
class DescribeSonarQubeReport:
    def it_writes_a_sonarqube_report_in_the_generic_issue_format(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, 'sonarqube')

        report = json.loads(_report_path(pytester_with_markers, 'sonarqube-issues.json').read_text())
        assert [issue['primaryLocation']['filePath'] for issue in report['issues']] == ['sample.py'] * len(
            report['issues']
        )
        assert report['issues']
        result.stdout.fnmatch_lines(['SonarQube report written to: *sonarqube-issues.json'])
