"""The weekly action-inputs workflow runs check_action_snapshot.py and opens an issue on a difference (#1255)."""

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

WORKFLOW_PATH = Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'action-inputs.yml'
SNAPSHOT_RUN = 'scripts/check_action_snapshot.py tests/docs/action_inputs_snapshot.json'


def _workflow() -> dict[object, object]:
    return yaml_mapping(yaml.safe_load(WORKFLOW_PATH.read_text(encoding='utf-8')))


def _triggers() -> JsonObject:
    workflow = _workflow()
    return json_object(workflow.get('on', workflow.get(True)))  # PyYAML reads a bare `on:` key as True


def _jobs() -> dict[str, JsonObject]:
    return json_object_map(_workflow()['jobs'])


def _job_steps(job: JsonObject) -> list[JsonObject]:
    return json_objects(job.get('steps', []))


def _steps() -> list[JsonObject]:
    return [step for job in _jobs().values() for step in _job_steps(job)]


def _step_named(name: str) -> JsonObject:
    return next(step for step in _steps() if step.get('name') == name)


def _job_running(text: str) -> JsonObject:
    return next(
        job for job in _jobs().values() if any(text in json_text(step.get('run', '')) for step in _job_steps(job))
    )


@pytest.mark.medium
class DescribeActionInputsWorkflow:
    def it_runs_weekly_and_on_demand(self) -> None:
        triggers = _triggers()

        assert set(triggers) == {'schedule', 'workflow_dispatch'}
        assert len(json_objects(triggers['schedule'])) == 1

    def it_grants_only_read_access_to_contents_by_default(self) -> None:
        assert _workflow()['permissions'] == {'contents': 'read'}

    def it_runs_the_pypi_resolved_comparison_in_a_job_that_cannot_write_issues(self) -> None:
        assert _job_running(SNAPSHOT_RUN)['permissions'] == {'contents': 'read'}

    def it_writes_issues_from_a_job_that_runs_no_checked_out_or_pypi_code(self) -> None:
        reporter = _job_running('gh issue create')
        runs = ' '.join(json_text(step.get('run', '')) for step in _job_steps(reporter))

        assert reporter['permissions'] == {'issues': 'write'}
        assert [step for step in _job_steps(reporter) if 'uses' in step] == []
        assert ('uv ' in runs, 'scripts/' in runs) == (False, False)

    def it_passes_the_differences_to_the_issue_job_through_the_environment(self) -> None:
        report_step = _step_named('Open or update the action inputs issue')

        assert '${{' not in json_text(report_step['run'])
        assert 'needs.compare.outputs.differences' in json_text(json_object(report_step['env'])['DIFFERENCES'])

    def it_checks_out_without_keeping_credentials(self) -> None:
        checkout = next(step for step in _steps() if json_text(step.get('uses', '')).startswith('actions/checkout@'))

        assert json_object(checkout['with'])['persist-credentials'] is False

    def it_compares_the_committed_snapshot_with_the_latest_release(self) -> None:
        assert SNAPSHOT_RUN in json_text(_step_named('Compare the snapshot with the latest action release')['run'])

    def it_opens_an_issue_only_for_a_difference_the_script_reported(self) -> None:
        reporter = _job_running('gh issue create')

        assert json_text(reporter['if']) == "needs.compare.outputs.differs == 'true'"

    def it_hands_the_reported_differences_from_the_compare_step_to_the_issue_job(self) -> None:
        comparer = _job_running(SNAPSHOT_RUN)
        compare_run = json_text(_step_named('Compare the snapshot with the latest action release')['run'])

        assert json_object(comparer['outputs']) == {
            'differs': '${{ steps.compare.outputs.differs }}',
            'differences': '${{ steps.compare.outputs.differences }}',
        }
        assert 'echo "differences<<${delimiter}"' in compare_run

    def it_ends_the_compare_job_green_only_after_recording_a_difference(self) -> None:
        compare_run = json_text(_step_named('Compare the snapshot with the latest action release')['run'])

        assert 'echo "differs=true" >> "$GITHUB_OUTPUT"' in compare_run
        assert compare_run.rstrip().endswith('exit "$status"')
        assert 'status=0' in compare_run

    def it_fails_the_run_after_filing_the_issue(self) -> None:
        report_run = json_text(_step_named('Open or update the action inputs issue')['run'])

        assert report_run.rstrip().endswith('exit 1')

    def it_labels_the_issue_area_docs(self) -> None:
        run = json_text(_step_named('Open or update the action inputs issue')['run'])

        assert run.count("--label 'area: docs'") == 2
