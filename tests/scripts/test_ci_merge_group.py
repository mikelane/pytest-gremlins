"""Structural tests for .github/workflows/ci.yml so GitHub's merge queue can run the required checks.

The merge queue tests each PR on a temporary branch and fires the ``merge_group`` event. A required check that
does not run on that event never reports, and the queued PR times out.
"""

from __future__ import annotations

from pathlib import Path
from typing import (
    Any,
    cast,
)

import pytest
import yaml

CI_WORKFLOW = Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'ci.yml'
AGGREGATE_JOB = 'all-checks'
RELEASE_PR_JOB = 'release-pr'
TYPE_REPORT_JOB = 'type-report'
NON_BLOCKING_REPORT_JOBS = frozenset({TYPE_REPORT_JOB})
TYPED_FILTER = 'typed'
TY_CHECKED_DIRECTORIES = ('src', 'tests', 'scripts', 'benchmarks', 'examples')
NOT_CANCELLED = '${{ !cancelled() }}'
AGGREGATE_JOB_NAME = 'All Checks Passed'
PR_ONLY_CONTEXTS = ('github.event.pull_request', 'github.head_ref', 'github.base_ref')


def _workflow() -> dict[Any, Any]:
    return cast('dict[Any, Any]', yaml.safe_load(CI_WORKFLOW.read_text(encoding='utf-8')))


def _ty_steps() -> list[dict[str, Any]]:
    steps = _workflow()['jobs'][TYPE_REPORT_JOB]['steps']
    return [step for step in steps if step.get('name', '').startswith('Run ty')]


def _paths_filter(name: str) -> list[str]:
    changes_steps = _workflow()['jobs']['changes']['steps']
    filters = next(step['with']['filters'] for step in changes_steps if step.get('id') == 'filter')
    return cast('list[str]', yaml.safe_load(filters)[name])


def _triggers() -> dict[str, Any]:
    # PyYAML parses the bare key ``on`` as boolean True.
    workflow = _workflow()
    return cast('dict[str, Any]', workflow.get('on', workflow.get(True)))


@pytest.mark.medium
class DescribeCiMergeGroupTrigger:
    def it_triggers_on_merge_group(self) -> None:
        assert 'merge_group' in _triggers()

    def it_keeps_the_push_and_pull_request_triggers_on_main(self) -> None:
        triggers = _triggers()

        assert triggers['push'] == {'branches': ['main']}
        assert triggers['pull_request'] == {'branches': ['main']}

    def it_makes_the_aggregate_job_need_every_other_job_except_the_non_blocking_reports(self) -> None:
        jobs = _workflow()['jobs']
        gating_jobs = set(jobs) - {AGGREGATE_JOB} - NON_BLOCKING_REPORT_JOBS

        assert set(jobs[AGGREGATE_JOB]['needs']) == gating_jobs

    @pytest.mark.parametrize('job', sorted(NON_BLOCKING_REPORT_JOBS))
    def it_keeps_a_non_blocking_report_job_out_of_the_aggregate_needs(self, job: str) -> None:
        assert job not in _workflow()['jobs'][AGGREGATE_JOB]['needs']

    @pytest.mark.parametrize('job', sorted(NON_BLOCKING_REPORT_JOBS))
    def it_lets_a_non_blocking_report_job_conclude_success_when_it_fails(self, job: str) -> None:
        assert _workflow()['jobs'][job]['continue-on-error'] is True

    def it_runs_both_ty_versions(self) -> None:
        assert [step['name'] for step in _ty_steps()] == ['Run ty (Python 3.11)', 'Run ty (Python 3.14)']

    def it_runs_each_ty_step_even_when_the_one_before_reported_diagnostics(self) -> None:
        assert [step['if'] for step in _ty_steps()] == [NOT_CANCELLED, NOT_CANCELLED]

    def it_lets_each_ty_step_report_diagnostics_without_failing_the_job(self) -> None:
        assert [step['continue-on-error'] for step in _ty_steps()] == [True, True]

    def it_writes_each_ty_count_to_the_run_summary(self) -> None:
        # The job concludes success either way, so the summary is where a reader sees how many diagnostics ty found.
        assert ['$GITHUB_STEP_SUMMARY' in step['run'] for step in _ty_steps()] == [True, True]

    @pytest.mark.parametrize(('index', 'version'), [(0, '3.11'), (1, '3.14')])
    def it_checks_every_ty_directory_against_the_python_version_its_step_names(self, index: int, version: str) -> None:
        # The step names alone would pass with both steps checking one version or a directory dropped.
        command = f'uv run ty check {" ".join(TY_CHECKED_DIRECTORIES)} --python-version {version}'

        assert command in _ty_steps()[index]['run']

    def it_runs_the_type_report_job_when_a_typed_directory_changes(self) -> None:
        assert _workflow()['jobs'][TYPE_REPORT_JOB]['if'] == f"needs.changes.outputs.{TYPED_FILTER} == 'true'"

    def it_exposes_the_typed_filter_as_a_changes_output(self) -> None:
        assert (
            _workflow()['jobs']['changes']['outputs'][TYPED_FILTER] == f'${{{{ steps.filter.outputs.{TYPED_FILTER} }}}}'
        )

    @pytest.mark.parametrize('directory', TY_CHECKED_DIRECTORIES)
    def it_triggers_the_typed_filter_for_every_directory_ty_checks(self, directory: str) -> None:
        assert f'{directory}/**' in _paths_filter(TYPED_FILTER)

    def it_runs_the_aggregate_job_even_when_a_needed_job_fails(self) -> None:
        assert _workflow()['jobs'][AGGREGATE_JOB]['if'] == 'always()'

    def it_reports_the_aggregate_job_under_its_required_check_name(self) -> None:
        assert _workflow()['jobs'][AGGREGATE_JOB]['name'] == AGGREGATE_JOB_NAME

    @pytest.mark.parametrize('context', PR_ONLY_CONTEXTS)
    def it_does_not_read_pull_request_only_contexts(self, context: str) -> None:
        # The release-pr job reads them, and runs only on pull_request (pinned in test_ci_all_checks_fail_closed.py).
        workflow = _workflow()
        del workflow['jobs'][RELEASE_PR_JOB]

        assert context not in yaml.dump(workflow)

    def it_keys_pushes_to_main_on_the_commit_so_back_to_back_merges_each_finish(self) -> None:
        # The queue merges PRs back to back. A group shared by every push to main would cancel the earlier run.
        group = _workflow()['concurrency']['group']

        assert "github.event_name == 'push' && github.sha" in group

    def it_keys_every_other_event_on_the_ref(self) -> None:
        # Each merge group runs on its own gh-readonly-queue ref, and a PR on its own merge ref.
        group = _workflow()['concurrency']['group']

        assert group.endswith('|| github.ref }}')

    def it_cancels_in_progress_runs_only_for_pull_requests(self) -> None:
        # A newer push to a PR supersedes its older run. Pushes to main and merge groups must run to completion.
        cancel = _workflow()['concurrency']['cancel-in-progress']

        assert cancel == "${{ github.event_name == 'pull_request' }}"
