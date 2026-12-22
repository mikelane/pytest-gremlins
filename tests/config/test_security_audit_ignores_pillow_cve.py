"""The Security Audit job skips one pillow CVE until a fixed release exists (#1291).

The ignore must stay narrow (exactly one advisory) and tied to its tracking issue, so it is removed on time.
"""

from __future__ import annotations

from pathlib import Path
import shlex

import pytest
import yaml

from tests.json_documents import (
    json_object_map,
    json_objects,
    json_text,
)

CI_WORKFLOW = Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'ci.yml'
PIP_AUDIT_STEP_NAME = 'Run pip-audit'
IGNORED_ADVISORY = 'CVE-2026-137940'
TRACKING_ISSUE = '#1291'


def _pip_audit_command() -> list[str]:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding='utf-8'))
    steps = json_objects(json_object_map(workflow['jobs'])['security']['steps'])
    commands = [json_text(step['run']) for step in steps if step.get('name') == PIP_AUDIT_STEP_NAME]
    return shlex.split(commands[0])


def _comment_above_pip_audit_step() -> str:
    lines = CI_WORKFLOW.read_text(encoding='utf-8').splitlines()
    step_index = next(i for i, line in enumerate(lines) if f'name: {PIP_AUDIT_STEP_NAME}' in line)
    comment_lines: list[str] = []
    for line in reversed(lines[:step_index]):
        if not line.strip().startswith('#'):
            break
        comment_lines.append(line)
    return '\n'.join(comment_lines)


@pytest.mark.medium
class DescribeSecurityAuditPillowIgnore:
    def it_ignores_exactly_one_advisory(self) -> None:
        command = _pip_audit_command()

        ignored = [command[i + 1] for i, word in enumerate(command) if word == '--ignore-vuln']

        assert ignored == [IGNORED_ADVISORY]

    def it_passes_no_other_flags_to_pip_audit(self) -> None:
        command = _pip_audit_command()

        assert command == ['uv', 'run', 'pip-audit', '--ignore-vuln', IGNORED_ADVISORY]

    def it_ties_the_ignore_to_the_tracking_issue_in_a_comment(self) -> None:
        assert TRACKING_ISSUE in _comment_above_pip_audit_step()
