"""Adversarial QA finding for issue #1245: the CI example reads report files the plugin never writes."""

from __future__ import annotations

from pathlib import Path

import pytest

EXAMPLE = Path(__file__).parents[2] / 'examples' / 'ci' / 'github_actions_mutation_testing.yml'


@pytest.mark.medium
class DescribeGithubActionsMutationTestingExample:
    @pytest.mark.parametrize('unwritten_file', ['gremlin-report.json', 'gremlin-report.html'])
    def it_names_only_report_files_the_plugin_writes(self, unwritten_file: str) -> None:
        assert unwritten_file not in EXAMPLE.read_text()


REPORTS_GUIDE = Path(__file__).parents[2] / 'docs' / 'guide' / 'reports.md'


@pytest.mark.medium
class DescribeStrykerDashboardWorkflowInTheReportsGuide:
    def it_uploads_the_file_that_its_gremlin_report_stryker_step_writes(self) -> None:
        guide = REPORTS_GUIDE.read_text()
        section = guide.split('#### GitHub Actions for Stryker Dashboard', 1)[1].split('####', 1)[0]

        assert '--gremlin-report=stryker' in section
        assert '@coverage/gremlins/stryker-mutation-report.json' in section
