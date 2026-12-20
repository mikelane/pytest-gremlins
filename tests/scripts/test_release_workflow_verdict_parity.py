"""Structural tests for the verdict-parity gate in .github/workflows/release.yml (#1213).

The gate must run on every release, however it starts, and every publish job must sit behind it. It has no input,
variable or condition that skips it.
"""

from __future__ import annotations

from pathlib import Path
from typing import (
    TYPE_CHECKING,
)

import pytest
import yaml

from tests.json_documents import (
    json_list,
    json_object,
    json_object_map,
    json_objects,
    json_text,
    yaml_mapping,
)

if TYPE_CHECKING:
    from tests.json_documents import JsonObject

RELEASE_WORKFLOW = Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'release.yml'
CI_WORKFLOW = RELEASE_WORKFLOW.with_name('ci.yml')
GATE_JOB = 'verdict-parity'
GATE_SCRIPT = 'check_verdict_parity.py'


def _jobs() -> dict[str, JsonObject]:
    return json_object_map(yaml_mapping(yaml.safe_load(RELEASE_WORKFLOW.read_text(encoding='utf-8')))['jobs'])


def _steps() -> list[JsonObject]:
    return json_objects(_jobs()[GATE_JOB]['steps'])


def _gate_step() -> JsonObject:
    return next(step for step in _steps() if GATE_SCRIPT in json_text(step.get('run', '')))


def _checkout_step() -> JsonObject:
    return next(step for step in _steps() if 'actions/checkout' in json_text(step.get('uses', '')))


def _step_commands() -> list[str]:
    return [json_text(step.get('run', '')) for step in _steps()]


def _commands_before_the_gate() -> list[str]:
    commands = _step_commands()
    gate_command = json_text(_gate_step()['run'])
    return commands[: commands.index(gate_command)]


def _workflow_env() -> JsonObject:
    workflow = yaml_mapping(yaml.safe_load(RELEASE_WORKFLOW.read_text(encoding='utf-8')))
    return json_object(workflow['env'])


@pytest.mark.medium
class DescribeVerdictParityReleaseJob:
    def it_runs_after_the_tag_is_verified(self) -> None:
        assert json_list(_jobs()[GATE_JOB]['needs']) == ['verify-tag']

    def it_blocks_the_build(self) -> None:
        assert GATE_JOB in json_list(_jobs()['build']['needs'])

    def it_runs_exactly_the_gate_on_the_release_tag_passed_through_the_environment(self) -> None:
        assert (
            json_text(_gate_step()['run']) == 'uv run --no-sync python scripts/check_verdict_parity.py "$RELEASE_TAG"'
        )

    def it_defines_the_release_tag_once_for_every_job(self) -> None:
        assert 'RELEASE_TAG' in _workflow_env()
        assert 'RELEASE_TAG' not in json_object(_jobs()[GATE_JOB]['env'])

    def it_asks_for_read_only_contents_permission_only(self) -> None:
        assert json_object(_jobs()[GATE_JOB]['permissions']) == {'contents': 'read'}

    def it_has_no_condition_that_skips_the_gate(self) -> None:
        job = _jobs()[GATE_JOB]

        assert 'if' not in job
        assert 'if' not in _gate_step()
        assert 'continue-on-error' not in job
        assert 'continue-on-error' not in _gate_step()

    def it_fetches_every_tag_so_the_previous_release_can_be_found(self) -> None:
        options = json_object(_checkout_step()['with'])

        assert options['fetch-depth'] == 0
        assert options['fetch-tags'] is True

    def it_pins_the_python_the_project_environment_uses(self) -> None:
        assert json_object(_jobs()[GATE_JOB]['env'])['UV_PYTHON'] == '3.12'

    def it_syncs_the_project_environment_before_the_gate(self) -> None:
        assert 'uv sync' in _commands_before_the_gate()


def _ci_gate_step() -> JsonObject:
    jobs = json_object_map(yaml_mapping(yaml.safe_load(CI_WORKFLOW.read_text(encoding='utf-8')))['jobs'])
    steps = json_objects(jobs['release-pr']['steps'])
    return next(step for step in steps if GATE_SCRIPT in json_text(step.get('run', '')))


@pytest.mark.medium
class DescribeVerdictParityCiStep:
    def it_is_limited_to_thirty_minutes(self) -> None:
        assert _ci_gate_step()['timeout-minutes'] == 30
