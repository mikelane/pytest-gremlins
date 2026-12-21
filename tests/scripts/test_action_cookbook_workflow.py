"""The action cookbook drift check keeps its issue token away from PyPI-resolved code (#1257)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from tests.json_documents import (
    JsonObject,
    json_object,
    json_object_map,
    json_objects,
    json_text,
    yaml_mapping,
)

WORKFLOW_PATH = Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'docs.yml'
COOKBOOK_RUN = 'scripts/check_action_cookbook.py'
COMPARE_STEP = 'Compare the cookbook with action.yml'
REPORT_STEP = 'Open or update the drift issue'


def _jobs() -> dict[str, JsonObject]:
    workflow = yaml_mapping(yaml.safe_load(WORKFLOW_PATH.read_text(encoding='utf-8')))
    return json_object_map(workflow['jobs'])


def _job_steps(job: JsonObject) -> list[JsonObject]:
    return json_objects(job.get('steps', []))


def _job_running(text: str) -> JsonObject:
    return next(
        job for job in _jobs().values() if any(text in json_text(step.get('run', '')) for step in _job_steps(job))
    )


def _step_named(job: JsonObject, name: str) -> JsonObject:
    return next(step for step in _job_steps(job) if step.get('name') == name)


@pytest.mark.medium
class DescribeActionCookbookWorkflow:
    def it_runs_the_pypi_resolved_comparison_in_a_job_that_cannot_write_issues(self) -> None:
        assert _job_running(COOKBOOK_RUN)['permissions'] == {'contents': 'read'}

    def it_writes_issues_from_a_job_that_runs_no_checked_out_or_pypi_code(self) -> None:
        reporter = _job_running('gh issue create')
        runs = ' '.join(json_text(step.get('run', '')) for step in _job_steps(reporter))

        assert reporter['permissions'] == {'issues': 'write'}
        assert [step for step in _job_steps(reporter) if 'uses' in step] == []
        assert ('uv ' in runs, 'scripts/' in runs) == (False, False)

    def it_uses_two_separate_jobs_for_comparing_and_reporting(self) -> None:
        assert _job_running(COOKBOOK_RUN) is not _job_running('gh issue create')

    def it_checks_out_without_keeping_credentials(self) -> None:
        comparer = _job_running(COOKBOOK_RUN)
        checkout = next(
            step for step in _job_steps(comparer) if json_text(step.get('uses', '')).startswith('actions/checkout@')
        )

        assert json_object(checkout['with'])['persist-credentials'] is False

    def it_passes_the_drift_to_the_issue_job_through_the_environment(self) -> None:
        report_step = _step_named(_job_running('gh issue create'), REPORT_STEP)

        assert '${{' not in json_text(report_step['run'])
        assert 'needs.check-action-cookbook.outputs.drift_report' in json_text(
            json_object(report_step['env'])['DRIFT_REPORT']
        )

    def it_opens_an_issue_only_for_drift_the_script_reported(self) -> None:
        reporter = _job_running('gh issue create')

        assert json_text(reporter['if']) == "needs.check-action-cookbook.outputs.drift == 'true'"

    def it_hands_the_reported_drift_from_the_compare_step_to_the_issue_job(self) -> None:
        comparer = _job_running(COOKBOOK_RUN)
        compare_run = json_text(_step_named(comparer, COMPARE_STEP)['run'])

        assert json_object(comparer['outputs']) == {
            'drift': '${{ steps.compare.outputs.drift }}',
            'drift_report': '${{ steps.compare.outputs.drift_report }}',
        }
        assert 'echo "drift_report<<${delimiter}"' in compare_run

    def it_fails_the_run_after_filing_the_issue(self) -> None:
        report_run = json_text(_step_named(_job_running('gh issue create'), REPORT_STEP)['run'])

        assert report_run.rstrip().endswith('exit 1')

    def it_labels_the_issue_documentation(self) -> None:
        run = json_text(_step_named(_job_running('gh issue create'), REPORT_STEP)['run'])

        assert run.count('--label documentation') == 2

    def it_runs_the_comparison_only_on_the_schedule_and_on_demand(self) -> None:
        comparer = _job_running(COOKBOOK_RUN)

        assert (
            json_text(comparer['if']) == "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'"
        )
