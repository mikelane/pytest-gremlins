"""``--gremlin-report`` accepts ``stryker`` and ``sonarqube`` and writes those files from a real run (issue #1245)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from pytest_gremlins.config import load_config
from pytest_gremlins.plugin import _parse_cli_report_formats

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_SAMPLE_SOURCE_MODULE = """
def is_positive(x):
    return x > 0
"""

_SAMPLE_TEST_MODULE = """
from sample import is_positive


def test_is_positive():
    assert is_positive(1) is True
"""

_BASE_GREMLIN_ARGS = (
    '--gremlins',
    '--gremlin-targets=sample.py',
    '--gremlin-operators=comparison',
    '-p',
    'no:cacheprovider',
)

_STRYKER_FILENAME = 'stryker-mutation-report.json'
_SONARQUBE_FILENAME = 'sonarqube-issues.json'
_JSON_FILENAME = 'gremlins.json'


def _run_gremlins_with_report_format(
    pytester: pytest.Pytester, report_format: str | None, *extra_args: str
) -> pytest.RunResult:
    pytester.makepyfile(sample=_SAMPLE_SOURCE_MODULE, test_sample=_SAMPLE_TEST_MODULE)
    report_args = () if report_format is None else (f'--gremlin-report={report_format}',)
    return pytester.runpytest_subprocess(*_BASE_GREMLIN_ARGS, *report_args, *extra_args)


def _report_path(pytester: pytest.Pytester, report_filename: str) -> Path:
    return pytester.path / 'coverage' / 'gremlins' / report_filename


def _read_report(pytester: pytest.Pytester, report_filename: str) -> dict[str, Any]:
    return json.loads(_report_path(pytester, report_filename).read_text())


@pytest.mark.small
class DescribeReportFormatParsing:
    @pytest.mark.parametrize('report_format', ['stryker', 'sonarqube'])
    def it_accepts_the_export_formats_on_the_command_line(self, report_format: str) -> None:
        assert _parse_cli_report_formats(report_format) == [report_format]

    @pytest.mark.parametrize(
        ('raw', 'expected'),
        [
            ('json,stryker,sonarqube', ['json', 'stryker', 'sonarqube']),
            (['stryker', 'sonarqube'], ['stryker', 'sonarqube']),
            (['json,stryker', 'sonarqube'], ['json', 'stryker', 'sonarqube']),
            (['stryker', 'sonarqube', 'stryker'], ['stryker', 'sonarqube']),
            ('stryker,stryker', ['stryker']),
            (' stryker , sonarqube ', ['stryker', 'sonarqube']),
            ('stryker,,sonarqube,', ['stryker', 'sonarqube']),
        ],
        ids=[
            'comma-separated',
            'repeated-flag',
            'mixed',
            'duplicate-across-flags',
            'duplicate',
            'whitespace',
            'empties',
        ],
    )
    def it_parses_the_export_formats_in_every_accepted_spelling(
        self, raw: str | list[str], expected: list[str]
    ) -> None:
        assert _parse_cli_report_formats(raw) == expected

    def it_rejects_an_unknown_format_naming_it(self) -> None:
        with pytest.raises(pytest.exit.Exception, match=r"Unknown --gremlin-report format\(s\): \['xml'\]"):
            _parse_cli_report_formats('xml')


@pytest.mark.medium
class DescribeUnknownReportFormatOnTheCommandLine:
    def it_exits_with_code_four_and_names_the_unknown_format(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run_gremlins_with_report_format(pytester_with_markers, 'xml')

        assert result.ret == 4
        assert "Unknown --gremlin-report format(s): ['xml']. Valid: " in result.stderr.str()


@pytest.mark.medium
class DescribeReportFormatsInPyproject:
    @pytest.mark.parametrize('report_format', ['stryker', 'sonarqube'])
    def it_accepts_the_export_formats_in_pyproject(self, tmp_path: Path, report_format: str) -> None:
        (tmp_path / 'pyproject.toml').write_text(f'[tool.pytest-gremlins]\nreport = ["json", "{report_format}"]\n')

        assert load_config(tmp_path).report == ['json', report_format]

    def it_writes_both_files_from_pyproject_without_a_command_line_flag(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyprojecttoml('[tool.pytest-gremlins]\nreport = ["stryker", "sonarqube"]\n')

        result = _run_gremlins_with_report_format(pytester_with_markers, None)

        result.stdout.fnmatch_lines([f'Stryker report written to: *{_STRYKER_FILENAME}'])
        result.stdout.fnmatch_lines([f'SonarQube report written to: *{_SONARQUBE_FILENAME}'])
        assert 'files' in _read_report(pytester_with_markers, _STRYKER_FILENAME)
        assert 'issues' in _read_report(pytester_with_markers, _SONARQUBE_FILENAME)

    def it_lets_the_command_line_override_pyproject(self, pytester_with_markers: pytest.Pytester) -> None:
        pytester_with_markers.makepyprojecttoml('[tool.pytest-gremlins]\nreport = ["stryker"]\n')

        _run_gremlins_with_report_format(pytester_with_markers, 'sonarqube')

        assert _report_path(pytester_with_markers, _SONARQUBE_FILENAME).is_file()
        assert not _report_path(pytester_with_markers, _STRYKER_FILENAME).exists()


@pytest.mark.medium
class DescribeStrykerReport:
    def it_writes_a_killed_and_a_surviving_mutant_keyed_by_its_project_relative_file(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run_gremlins_with_report_format(pytester_with_markers, 'stryker')

        report = _read_report(pytester_with_markers, _STRYKER_FILENAME)
        assert list(report['files']) == ['sample.py']
        mutants = report['files']['sample.py']['mutants']
        assert len(mutants) == 2
        (survivor,) = [mutant for mutant in mutants if mutant['status'] == 'Survived']
        assert survivor['location']['start']['line'] == 2
        assert survivor['mutatorName'] == 'comparison'
        assert survivor['description'] == '> to >='
        assert sorted(mutant['status'] for mutant in mutants) == ['Killed', 'Survived']
        result.stdout.fnmatch_lines([f'Stryker report written to: *{_STRYKER_FILENAME}'])


@pytest.mark.medium
class DescribeSonarQubeReport:
    def it_reports_each_surviving_mutant_as_an_issue_on_the_project_relative_file(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run_gremlins_with_report_format(pytester_with_markers, 'sonarqube')

        issues = _read_report(pytester_with_markers, _SONARQUBE_FILENAME)['issues']
        assert issues
        assert {issue['primaryLocation']['filePath'] for issue in issues} == {'sample.py'}
        assert len(issues) == 1
        assert issues[0]['primaryLocation']['textRange']['startLine'] == 2
        assert issues[0]['ruleId'] == 'mutant-survived-comparison'
        assert issues[0]['severity'] == 'MAJOR'
        result.stdout.fnmatch_lines([f'SonarQube report written to: *{_SONARQUBE_FILENAME}'])


@pytest.mark.medium
class DescribeCombinedReports:
    def it_writes_all_three_files_and_announces_them_in_order(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run_gremlins_with_report_format(pytester_with_markers, 'json,stryker,sonarqube')

        assert 'results' in _read_report(pytester_with_markers, _JSON_FILENAME)
        assert 'files' in _read_report(pytester_with_markers, _STRYKER_FILENAME)
        assert 'issues' in _read_report(pytester_with_markers, _SONARQUBE_FILENAME)
        result.stdout.fnmatch_lines(
            [
                f'JSON report written to: *{_JSON_FILENAME}',
                f'Stryker report written to: *{_STRYKER_FILENAME}',
                f'SonarQube report written to: *{_SONARQUBE_FILENAME}',
            ]
        )
