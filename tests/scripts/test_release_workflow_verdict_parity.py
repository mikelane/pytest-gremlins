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


@pytest.mark.medium
class DescribeVerdictParityReleaseJob:
    def it_runs_after_the_tag_is_verified(self) -> None:
        assert json_list(_jobs()[GATE_JOB]['needs']) == ['verify-tag']

    def it_blocks_the_build(self) -> None:
        assert GATE_JOB in json_list(_jobs()['build']['needs'])

    def it_checks_the_release_tag_passed_through_the_environment(self) -> None:
        assert json_text(_gate_step()['run']).endswith('"$RELEASE_TAG"')

    def it_has_no_condition_that_skips_the_gate(self) -> None:
        job = _jobs()[GATE_JOB]

        assert 'if' not in job
        assert 'if' not in _gate_step()
        assert 'continue-on-error' not in job
        assert 'continue-on-error' not in _gate_step()

    def it_fetches_every_tag_so_the_previous_release_can_be_found(self) -> None:
        checkout = next(step for step in _steps() if 'actions/checkout' in json_text(step.get('uses', '')))
        options = json_object(checkout['with'])

        assert options['fetch-depth'] == 0
        assert options['fetch-tags'] is True

    def it_pins_the_python_the_project_environment_uses(self) -> None:
        assert json_object(_jobs()[GATE_JOB]['env'])['UV_PYTHON'] == '3.12'

    def it_syncs_the_project_environment_before_the_gate(self) -> None:
        commands = [json_text(step.get('run', '')) for step in _steps()]
        gate_index = next(index for index, command in enumerate(commands) if GATE_SCRIPT in command)

        assert any(command == 'uv sync' for command in commands[:gate_index])


def _ci_gate_step() -> JsonObject:
    jobs = json_object_map(yaml_mapping(yaml.safe_load(CI_WORKFLOW.read_text(encoding='utf-8')))['jobs'])
    steps = json_objects(jobs['release-pr']['steps'])
    return next(step for step in steps if GATE_SCRIPT in json_text(step.get('run', '')))


@pytest.mark.medium
class DescribeVerdictParityCiStep:
    def it_is_limited_to_thirty_minutes(self) -> None:
        assert _ci_gate_step()['timeout-minutes'] == 30
