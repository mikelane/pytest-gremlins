"""Structural tests for .github/workflows/ci.yml.

``DescribeCiMergeGroupTrigger`` pins what GitHub's merge queue needs to run the required checks. The queue tests each
PR on a temporary branch and fires the ``merge_group`` event. A required check that does not run on that event never
reports, and the queued PR times out.

``DescribeTypeReportJob`` pins the non-blocking ty report job (#1146): which versions and directories it checks, when
it runs, and that it can never fail the workflow.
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
    from tests.json_documents import (
        JsonObject,
    )

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / '.github' / 'workflows' / 'ci.yml'
AGGREGATE_JOB = 'all-checks'
RELEASE_PR_JOB = 'release-pr'
TYPE_REPORT_JOB = 'type-report'
NON_BLOCKING_REPORT_JOBS = frozenset({TYPE_REPORT_JOB})
TYPED_FILTER = 'typed'
TY_CHECKED_DIRECTORIES = ('src', 'tests', 'scripts', 'benchmarks', 'examples')
TY_CHECKED_ROOT_FILES = ('hermeticity_gate.py', 'conftest.py', 'sitecustomize.py')
TY_GATED_PATHS = (*TY_CHECKED_DIRECTORIES, *TY_CHECKED_ROOT_FILES)
NOT_CANCELLED = '${{ !cancelled() }}'
AGGREGATE_JOB_NAME = 'All Checks Passed'
PR_ONLY_CONTEXTS = ('github.event.pull_request', 'github.head_ref', 'github.base_ref')


def _workflow() -> dict[object, object]:
    return yaml_mapping(yaml.safe_load(CI_WORKFLOW.read_text(encoding='utf-8')))


def _jobs() -> dict[str, JsonObject]:
    return json_object_map(_workflow()['jobs'])


def _concurrency() -> JsonObject:
    return json_object(_workflow()['concurrency'])


def _ty_steps() -> list[JsonObject]:
    steps = json_objects(_jobs()[TYPE_REPORT_JOB]['steps'])
    return [step for step in steps if json_text(step.get('name', '')).startswith('Run ty')]


def _typecheck_ty_steps() -> list[JsonObject]:
    steps = json_objects(_jobs()['typecheck']['steps'])
    return [step for step in steps if json_text(step.get('name', '')).startswith('Run ty on the typed paths')]


def _paths_filter_patterns(filter_name: str) -> list[str]:
    changes_steps = json_objects(_jobs()['changes']['steps'])
    filters_yaml = next(json_object(step['with'])['filters'] for step in changes_steps if step.get('id') == 'filter')
    return [json_text(path) for path in json_list(json_object(yaml.safe_load(json_text(filters_yaml)))[filter_name])]


def _triggers() -> JsonObject:
    # PyYAML parses the bare key ``on`` as boolean True.
    workflow = _workflow()
    return json_object(workflow.get('on', workflow.get(True)))


@pytest.mark.medium
class DescribeCiMergeGroupTrigger:
    def it_triggers_on_merge_group(self) -> None:
        assert 'merge_group' in _triggers()

    def it_keeps_the_push_and_pull_request_triggers_on_main(self) -> None:
        triggers = _triggers()

        assert triggers['push'] == {'branches': ['main']}
        assert triggers['pull_request'] == {'branches': ['main']}

    def it_makes_the_aggregate_job_need_every_other_job_except_the_non_blocking_reports(self) -> None:
        jobs = _jobs()
        gating_jobs = set(jobs) - {AGGREGATE_JOB} - NON_BLOCKING_REPORT_JOBS

        assert set(json_list(jobs[AGGREGATE_JOB]['needs'])) == gating_jobs

    def it_runs_the_aggregate_job_even_when_a_needed_job_fails(self) -> None:
        assert _jobs()[AGGREGATE_JOB]['if'] == 'always()'

    def it_reports_the_aggregate_job_under_its_required_check_name(self) -> None:
        assert _jobs()[AGGREGATE_JOB]['name'] == AGGREGATE_JOB_NAME

    @pytest.mark.parametrize('context', PR_ONLY_CONTEXTS)
    def it_does_not_read_pull_request_only_contexts(self, context: str) -> None:
        # The release-pr job reads them, and runs only on pull_request (pinned in test_ci_all_checks_fail_closed.py).
        workflow = _workflow()
        jobs = _jobs()
        del jobs[RELEASE_PR_JOB]
        workflow['jobs'] = jobs

        assert context not in yaml.dump(workflow)

    def it_keys_pushes_to_main_on_the_commit_so_back_to_back_merges_each_finish(self) -> None:
        # The queue merges PRs back to back. A group shared by every push to main would cancel the earlier run.
        group = json_text(_concurrency()['group'])

        assert "github.event_name == 'push' && github.sha" in group

    def it_keys_every_other_event_on_the_ref(self) -> None:
        # Each merge group runs on its own gh-readonly-queue ref, and a PR on its own merge ref.
        group = json_text(_concurrency()['group'])

        assert group.endswith('|| github.ref }}')

    def it_cancels_in_progress_runs_only_for_pull_requests(self) -> None:
        # A newer push to a PR supersedes its older run. Pushes to main and merge groups must run to completion.
        cancel = _concurrency()['cancel-in-progress']

        assert cancel == "${{ github.event_name == 'pull_request' }}"


@pytest.mark.medium
class DescribeTypeReportJob:
    @pytest.mark.parametrize('job', sorted(NON_BLOCKING_REPORT_JOBS))
    def it_keeps_a_non_blocking_report_job_out_of_the_aggregate_needs(self, job: str) -> None:
        assert job not in json_list(_jobs()[AGGREGATE_JOB]['needs'])

    @pytest.mark.parametrize('job', sorted(NON_BLOCKING_REPORT_JOBS))
    def it_keeps_the_workflow_green_when_a_non_blocking_report_job_fails(self, job: str) -> None:
        assert _jobs()[job]['continue-on-error'] is True

    def it_names_a_ty_step_for_each_python_version(self) -> None:
        assert [json_text(step['name']) for step in _ty_steps()] == ['Run ty (Python 3.11)', 'Run ty (Python 3.14)']

    def it_runs_each_ty_step_even_when_the_one_before_reported_diagnostics(self) -> None:
        assert [json_text(step['if']) for step in _ty_steps()] == [NOT_CANCELLED, NOT_CANCELLED]

    def it_lets_each_ty_step_report_diagnostics_without_failing_the_job(self) -> None:
        assert [step['continue-on-error'] for step in _ty_steps()] == [True, True]

    def it_writes_each_ty_count_to_the_run_summary(self) -> None:
        # The job concludes success either way, so the summary is where a reader sees how many diagnostics ty found.
        assert ['$GITHUB_STEP_SUMMARY' in json_text(step['run']) for step in _ty_steps()] == [True, True]

    @pytest.mark.parametrize(('index', 'version'), [(0, '3.11'), (1, '3.14')])
    def it_checks_every_ty_directory_against_the_python_version_its_step_names(self, index: int, version: str) -> None:
        # The step names alone would pass with both steps checking one version or a directory dropped.
        command = f'uv run ty check {" ".join(TY_CHECKED_DIRECTORIES)} --python-version {version}'

        assert command in json_text(_ty_steps()[index]['run'])

    def it_runs_each_ty_step_without_colour_so_the_summary_grep_matches_under_force_color(self) -> None:
        # ci.yml sets FORCE_COLOR workflow-wide; coloured output would hide the summary line from the anchored grep.
        assert ['--color never' in json_text(step['run']) for step in _ty_steps()] == [True, True]

    def it_runs_the_type_report_job_only_when_the_typed_filter_matches(self) -> None:
        assert _jobs()[TYPE_REPORT_JOB]['if'] == f"needs.changes.outputs.{TYPED_FILTER} == 'true'"

    def it_exposes_the_typed_filter_as_a_changes_output(self) -> None:
        assert (
            json_object(_jobs()['changes']['outputs'])[TYPED_FILTER]
            == f'${{{{ steps.filter.outputs.{TYPED_FILTER} }}}}'
        )

    @pytest.mark.parametrize('directory', TY_CHECKED_DIRECTORIES)
    def it_lists_every_directory_ty_checks_in_the_typed_filter(self, directory: str) -> None:
        assert f'{directory}/**' in _paths_filter_patterns(TYPED_FILTER)

    @pytest.mark.parametrize('root_file', TY_CHECKED_ROOT_FILES)
    def it_lists_every_root_file_ty_checks_in_the_typed_filter(self, root_file: str) -> None:
        assert root_file in _paths_filter_patterns(TYPED_FILTER)


@pytest.mark.medium
class DescribeTypecheckJobTyGate:
    """The typed paths are clean under every ty rule, so the required ``typecheck`` job gates on all of them.

    ``demo/`` holds recording scripts outside the typed scope of #1149 and is not checked.
    """

    def it_runs_the_typecheck_job_when_a_typed_path_changes(self) -> None:
        # An alternative of the ``||`` chain, so a change to ``&&`` or an appended ``&& false`` fails here.
        alternatives = json_text(_jobs()['typecheck']['if']).split(' || ')

        assert f"needs.changes.outputs.{TYPED_FILTER} == 'true'" in alternatives

    def it_checks_every_python_file_at_the_repository_root(self) -> None:
        # The suppression scan globs ``./*.py``; a new root file must join the ty command and the typed filter too.
        assert sorted(path.name for path in REPO_ROOT.glob('*.py')) == sorted(TY_CHECKED_ROOT_FILES)

    @pytest.mark.parametrize('python_version', ['3.11', '3.14'])
    def it_runs_ty_on_every_gated_path_at_each_python_version(self, python_version: str) -> None:
        commands = [json_text(step['run']).strip() for step in _typecheck_ty_steps()]

        assert f'uv run ty check {" ".join(TY_GATED_PATHS)} --python-version {python_version} --color never' in commands

    def it_does_not_let_a_ty_step_fail_quietly(self) -> None:
        steps = _typecheck_ty_steps()

        assert [(step.get('continue-on-error', False), step.get('if')) for step in steps] == [(False, None)] * 2

    def it_keeps_the_typecheck_job_required_by_the_aggregate(self) -> None:
        assert 'typecheck' in json_list(_jobs()[AGGREGATE_JOB]['needs'])
