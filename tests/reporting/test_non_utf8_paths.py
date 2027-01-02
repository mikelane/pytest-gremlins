"""Reports retain paths that cannot be encoded as UTF-8."""

import json
from pathlib import Path

import pytest

from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.json_reporter import JsonReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore
from tests.reporting.fixture_types import MakeResult


@pytest.mark.medium
class DescribeNonUtf8ReportPaths:
    def it_writes_html_and_json_for_undecodable_paths(self, tmp_path: Path, make_result: MakeResult) -> None:
        path = 'src/bad\udcff.py'
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED, file_path=path)])
        skipped = {path: 'unable to read'}
        html_path, json_path = tmp_path / 'report.html', tmp_path / 'report.json'

        HtmlReporter().write_report(score, html_path, skipped_files=skipped)
        JsonReporter().write_report(score, json_path, skipped_files=skipped)

        assert r'src/bad\udcff.py' in html_path.read_text(encoding='utf-8')
        report = json.loads(json_path.read_text(encoding='utf-8'))
        assert report['skipped_files'] == skipped
        assert path in report['files']
