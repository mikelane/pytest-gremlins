"""Drift check: every file, job and symbol the compatibility page names exists; every gate script is named."""

from __future__ import annotations

from pathlib import Path
import re

import pytest
import yaml

from .docs_facts import (
    DOCS_ROOT,
    REPO_ROOT,
)

PAGE = DOCS_ROOT / 'guide' / 'compatibility.md'
CI_WORKFLOW = REPO_ROOT / '.github' / 'workflows' / 'ci.yml'
RELEASE_WORKFLOW = REPO_ROOT / '.github' / 'workflows' / 'release.yml'

BACKTICKED_REPO_PATH = re.compile(r'`((?:scripts|tests)/[^`\s]+)`')
CHECK_SCRIPT_INVOCATION = re.compile(r'scripts/(check_[a-z_]+\.py)')

# Scripts the workflows run that are not compatibility gates, so the page does not have to name them.
UNCOVERED_CHECK_SCRIPTS = frozenset(
    {
        'check_ci_passed.py',  # release plumbing: waits for main CI, promises nothing to users
        'check_no_wip_tests.py',  # blocks a release on unfinished work, not on a compatibility rule
        'check_no_release_blockers.py',  # blocks a release on a labeled issue, not on a compatibility rule
        'check_version_change.py',  # guards who may change the version, not what a release may change
    }
)


def _job_names(workflow_path: Path) -> set[str]:
    workflow = yaml.safe_load(workflow_path.read_text(encoding='utf-8'))
    return set(workflow['jobs'])


def _check_scripts_invoked_by(*workflow_paths: Path) -> set[str]:
    return {
        script
        for path in workflow_paths
        for script in CHECK_SCRIPT_INVOCATION.findall(path.read_text(encoding='utf-8'))
    }


@pytest.mark.medium
class DescribeCompatibilityPage:
    def it_names_only_repo_paths_that_exist(self) -> None:
        named_paths = set(BACKTICKED_REPO_PATH.findall(PAGE.read_text(encoding='utf-8')))

        missing = {path for path in named_paths if not (REPO_ROOT / path).exists()}

        assert 'scripts/check_verdict_parity.py' in named_paths
        assert missing == set()

    @pytest.mark.parametrize(
        ('workflow_path', 'job'),
        [
            (CI_WORKFLOW, 'docs'),
            (CI_WORKFLOW, 'release-pr'),
            (CI_WORKFLOW, 'verdict-change'),
            (RELEASE_WORKFLOW, 'verify-tag'),
            (RELEASE_WORKFLOW, 'verdict-parity'),
        ],
    )
    def it_names_only_workflow_jobs_that_exist(self, workflow_path: Path, job: str) -> None:
        assert job in _job_names(workflow_path)
        assert f'`{job}`' in PAGE.read_text(encoding='utf-8')

    def it_names_a_schema_digest_symbol_that_exists(self) -> None:
        contract_test = REPO_ROOT / 'tests' / 'reporting' / 'test_report_schema_contract.py'

        assert 'PINNED_SCHEMA_DIGESTS' in contract_test.read_text(encoding='utf-8')
        assert 'PINNED_SCHEMA_DIGESTS' in PAGE.read_text(encoding='utf-8')

    def it_is_linked_from_claude_md_and_contributing(self) -> None:
        claude_md = (REPO_ROOT / 'CLAUDE.md').read_text(encoding='utf-8')
        contributing = (DOCS_ROOT / 'contributing.md').read_text(encoding='utf-8')

        assert 'docs/guide/compatibility.md' in claude_md
        assert '(guide/compatibility.md)' in contributing

    def it_names_every_check_script_the_workflows_run(self) -> None:
        page_text = PAGE.read_text(encoding='utf-8')

        invoked = _check_scripts_invoked_by(CI_WORKFLOW, RELEASE_WORKFLOW) - UNCOVERED_CHECK_SCRIPTS
        unnamed = {script for script in invoked if f'scripts/{script}' not in page_text}

        assert 'check_verdict_parity.py' in invoked
        assert unnamed == set()

    def it_does_not_say_the_programmatic_api_has_nothing_public(self) -> None:
        assert 'Nothing is public yet' not in PAGE.read_text(encoding='utf-8')
