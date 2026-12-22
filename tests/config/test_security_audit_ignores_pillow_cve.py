"""The Security Audit job skips one pillow CVE until a fixed release exists (#1291).

The ignore must stay narrow (exactly one advisory), be announced in the CI output, and be tied to its tracking issue.
It also expires: once uv.lock moves past the vulnerable pillow, the lock test fails and says to remove the ignore.
This file is deleted together with the ignore.
"""

from __future__ import annotations

from pathlib import Path
import shlex
import tomllib

import pytest
import yaml

from tests.json_documents import (
    json_object,
    json_object_map,
    json_objects,
    json_text,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / '.github' / 'workflows' / 'ci.yml'
UV_LOCK = REPO_ROOT / 'uv.lock'
PIP_AUDIT_STEP_NAME = 'Run pip-audit'
IGNORED_ADVISORY = 'CVE-2026-137940'
VULNERABLE_PILLOW_VERSION = '13.0.0'
TRACKING_ISSUE = '#1291'
IGNORE_ANNOUNCEMENT = (
    f'::warning title=pip-audit ignore::{IGNORED_ADVISORY} (pillow) is ignored until a fixed release lands '
    f'({TRACKING_ISSUE})'
)


def _pip_audit_run_lines() -> list[str]:
    workflow = yaml.safe_load(CI_WORKFLOW.read_text(encoding='utf-8'))
    steps = json_objects(json_object_map(workflow['jobs'])['security']['steps'])
    matching_steps = [step for step in steps if step.get('name') == PIP_AUDIT_STEP_NAME]
    assert len(matching_steps) == 1, (
        f'expected exactly one {PIP_AUDIT_STEP_NAME!r} step in jobs.security of {CI_WORKFLOW}, '
        f'found {len(matching_steps)}'
    )
    return json_text(matching_steps[0]['run']).splitlines()


def _pip_audit_arguments() -> list[str]:
    pip_audit_line = next((line for line in _pip_audit_run_lines() if line.startswith('uv run pip-audit')), None)
    assert pip_audit_line is not None, (
        f'no "uv run pip-audit" line in the {PIP_AUDIT_STEP_NAME!r} step of {CI_WORKFLOW}'
    )
    return shlex.split(pip_audit_line)


def _comment_above_pip_audit_step() -> str:
    lines = CI_WORKFLOW.read_text(encoding='utf-8').splitlines()
    step_line = next((i for i, line in enumerate(lines) if f'name: {PIP_AUDIT_STEP_NAME}' in line), None)
    assert step_line is not None, f'no {PIP_AUDIT_STEP_NAME!r} step in {CI_WORKFLOW}'
    comment_lines: list[str] = []
    for line in reversed(lines[:step_line]):
        if not line.strip().startswith('#'):
            break
        comment_lines.append(line)
    return '\n'.join(comment_lines)


def _locked_pillow_version() -> str:
    lock = tomllib.loads(UV_LOCK.read_text(encoding='utf-8'))
    packages = [json_object(package) for package in json_objects(lock['package'])]
    pillow_packages = [package for package in packages if package['name'] == 'pillow']
    assert len(pillow_packages) == 1, f'expected exactly one pillow in {UV_LOCK}, found {len(pillow_packages)}'
    return json_text(pillow_packages[0]['version'])


@pytest.mark.medium
class DescribeSecurityAuditPillowIgnore:
    def it_runs_pip_audit_with_only_the_pillow_ignore(self) -> None:
        pip_audit_arguments = _pip_audit_arguments()

        assert pip_audit_arguments == ['uv', 'run', 'pip-audit', '--ignore-vuln', IGNORED_ADVISORY]

    def it_announces_the_ignore_in_the_ci_output(self) -> None:
        assert f'echo "{IGNORE_ANNOUNCEMENT}"' in _pip_audit_run_lines()

    def it_ties_the_ignore_to_the_tracking_issue_in_a_comment(self) -> None:
        assert TRACKING_ISSUE in _comment_above_pip_audit_step()

    def it_expires_when_the_locked_pillow_moves_past_the_vulnerable_version(self) -> None:
        assert _locked_pillow_version() == VULNERABLE_PILLOW_VERSION, (
            f'pillow moved past {VULNERABLE_PILLOW_VERSION}; if the fixed release is in, '
            f'remove --ignore-vuln {IGNORED_ADVISORY} from ci.yml and delete this test file ({TRACKING_ISSUE})'
        )
