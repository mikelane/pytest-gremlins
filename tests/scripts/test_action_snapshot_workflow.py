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

WORKFLOW = Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'action-inputs.yml'
SNAPSHOT_RUN = 'scripts/check_action_snapshot.py tests/docs/action_inputs_snapshot.json'


def _workflow() -> dict[object, object]:
    return yaml_mapping(yaml.safe_load(WORKFLOW.read_text(encoding='utf-8')))


def _triggers() -> JsonObject:
    workflow = _workflow()
    return json_object(workflow.get('on', workflow.get(True)))  # PyYAML reads a bare `on:` key as True


def _steps() -> list[JsonObject]:
    jobs = json_object_map(_workflow()['jobs'])
    return [step for job in jobs.values() for step in json_objects(job.get('steps', []))]


def _step_named(name: str) -> JsonObject:
    return next(step for step in _steps() if step.get('name') == name)


@pytest.mark.medium
class DescribeActionInputsWorkflow:
    def it_runs_weekly_and_on_demand(self) -> None:
        triggers = _triggers()

        assert set(triggers) == {'schedule', 'workflow_dispatch'}
        assert len(json_objects(triggers['schedule'])) == 1

    def it_asks_only_to_read_contents_and_write_issues(self) -> None:
        assert _workflow()['permissions'] == {'contents': 'read', 'issues': 'write'}

    def it_checks_out_without_keeping_credentials(self) -> None:
        checkout = next(step for step in _steps() if json_text(step.get('uses', '')).startswith('actions/checkout@'))

        assert json_object(checkout['with'])['persist-credentials'] is False

    def it_compares_the_committed_snapshot_with_the_latest_release(self) -> None:
        assert SNAPSHOT_RUN in json_text(_step_named('Compare the snapshot with the latest action release')['run'])

    def it_opens_an_issue_only_for_a_difference_the_script_reported(self) -> None:
        issue_step = _step_named('Open or update the action inputs issue')

        assert "steps.compare.outputs.differs == 'true'" in json_text(issue_step['if'])

    def it_labels_the_issue_area_docs(self) -> None:
        run = json_text(_step_named('Open or update the action inputs issue')['run'])

        assert run.count("--label 'area: docs'") == 2
