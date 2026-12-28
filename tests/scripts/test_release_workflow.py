"""Structural tests for .github/workflows/release.yml.

GitHub Actions gives a job whose ``if:`` has no status-check function an implicit ``success()``. That is false
when ANY job earlier in its ``needs`` chain was skipped, not only a direct need. These tests pin the workflow
shape that keeps a skipped job from silently skipping the whole release, plus the guards around tag handling,
checkout, permissions and the Test PyPI install.
"""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
from typing import TYPE_CHECKING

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
    from collections.abc import Callable

    from tests.json_documents import (
        JsonObject,
    )

RELEASE_WORKFLOW = Path(__file__).resolve().parents[2] / '.github' / 'workflows' / 'release.yml'
POSIX_ONLY = pytest.mark.skipif(
    sys.platform == 'win32', reason='runs the step script in bash with a POSIX .venv layout'
)

SKIP_OVERRIDING_STATUS_FUNCTIONS = ('always()', '!cancelled()')
SKIPPABLE_JOB_IDS = {'publish-test-pypi', 'verify-test-pypi'}
RELEASE_REF = '${{ env.RELEASE_REF }}'


def _workflow() -> dict[object, object]:
    return yaml_mapping(yaml.safe_load(RELEASE_WORKFLOW.read_text()))


def _jobs() -> dict[str, JsonObject]:
    return json_object_map(_workflow()['jobs'])


def _steps(job_id: str) -> list[JsonObject]:
    return json_objects(_jobs()[job_id]['steps'])


def _step_named(job_id: str, name: str) -> JsonObject:
    return next(step for step in _steps(job_id) if step.get('name') == name)


def _step_index(job_id: str, predicate: Callable[[JsonObject], bool]) -> int:
    return next(index for index, step in enumerate(_steps(job_id)) if predicate(step))


def _needs(job: JsonObject) -> list[str]:
    needs = job.get('needs', [])
    return [needs] if isinstance(needs, str) else [json_text(need) for need in json_list(needs)]


def _condition(job: JsonObject) -> str:
    return str(job.get('if', ''))


def _overrides_implicit_success(job: JsonObject) -> bool:
    return any(function in _condition(job) for function in SKIP_OVERRIDING_STATUS_FUNCTIONS)


def _is_skippable(job: JsonObject) -> bool:
    """A job-level ``if`` with no status function skips the job (and its dependents) when false."""
    return 'if' in job and not _overrides_implicit_success(job)


def _ancestors(jobs: dict[str, JsonObject], job_id: str) -> set[str]:
    seen: set[str] = set()
    stack = _needs(jobs[job_id])
    while stack:
        parent = stack.pop()
        if parent not in seen:
            seen.add(parent)
            stack.extend(_needs(jobs[parent]))
    return seen


def _skippable_ancestors(jobs: dict[str, JsonObject], job_id: str) -> set[str]:
    return {parent for parent in _ancestors(jobs, job_id) if _is_skippable(jobs[parent])}


def _job_ids_below_skippable_jobs() -> list[str]:
    jobs = _jobs()
    return [job_id for job_id, job in jobs.items() if _skippable_ancestors(jobs, job_id) and not _is_skippable(job)]


def _checkout_steps(job: JsonObject) -> list[JsonObject]:
    return [
        step for step in json_objects(job['steps']) if json_text(step.get('uses', '')).startswith('actions/checkout')
    ]


def _run_step(step: JsonObject, cwd: Path, **env: str) -> subprocess.CompletedProcess[str]:
    """Execute a step's real ``run`` script the way a ``shell: bash`` step runs it (errexit and pipefail)."""
    return subprocess.run(
        ['bash', '-eo', 'pipefail', '-c', json_text(step['run'])],  # noqa: S607
        cwd=cwd,
        env={'PATH': '/usr/bin:/bin', **env},
        capture_output=True,
        text=True,
        check=False,
    )


def _write_fake_venv_python(root: Path, *, installed_version: str) -> None:
    interpreter = root / '.venv' / 'bin' / 'python'
    interpreter.parent.mkdir(parents=True)
    interpreter.write_text(f'#!/bin/sh\necho {installed_version}\n')
    interpreter.chmod(0o755)


def _job_ids_with_checkout(*, excluding: str | None = None) -> list[str]:
    return [job_id for job_id, job in _jobs().items() if job_id != excluding and _checkout_steps(job)]


@pytest.mark.medium
class DescribeReleaseWorkflowSkipPropagation:
    def it_has_only_the_test_pypi_jobs_as_skippable_jobs(self) -> None:
        jobs = _jobs()

        skippable = {job_id for job_id, job in jobs.items() if _is_skippable(job)}

        assert skippable == SKIPPABLE_JOB_IDS

    def it_finds_the_jobs_below_the_skippable_jobs(self) -> None:
        assert set(_job_ids_below_skippable_jobs()) == {'publish-pypi', 'github-release'}

    @pytest.mark.parametrize('job_id', _job_ids_below_skippable_jobs())
    def it_checks_results_explicitly_for_every_job_below_a_skippable_job(self, job_id: str) -> None:
        jobs = _jobs()
        job = jobs[job_id]

        condition = _condition(job)

        assert _overrides_implicit_success(job), (
            f'{job_id} has an implicit success() but sits below skippable job(s) '
            f'{sorted(_skippable_ancestors(jobs, job_id))}; GitHub skips it whenever they are skipped'
        )
        assert re.search(r'needs\.[\w-]+\.result', condition), f'{job_id} must check needs.<job>.result explicitly'

    def it_runs_verify_tag_on_every_event(self) -> None:
        assert 'if' not in _jobs()['verify-tag']

    def it_does_not_gate_the_ci_gate_job_on_a_condition(self) -> None:
        assert 'if' not in _jobs()['ci-gate']

    def it_does_not_let_a_failed_ci_gate_job_count_as_passed(self) -> None:
        assert 'continue-on-error' not in _jobs()['ci-gate']

    def it_creates_the_github_release_only_after_a_successful_pypi_publish(self) -> None:
        condition = _condition(_jobs()['github-release'])

        assert '!cancelled()' in condition
        assert "needs.publish-pypi.result == 'success'" in condition


@pytest.mark.medium
class DescribeReleaseWorkflowPublishGate:
    def it_needs_exactly_the_build_and_verification_jobs(self) -> None:
        assert set(_needs(_jobs()['publish-pypi'])) == {'build', 'verify-wheel', 'verify-test-pypi'}

    @pytest.mark.parametrize(
        'clause',
        [
            '!cancelled()',
            "needs.build.result == 'success'",
            "needs.verify-wheel.result == 'success'",
            "needs.verify-test-pypi.result == 'success'",
            "needs.verify-test-pypi.result == 'skipped' && inputs.skip_test_pypi == true",
        ],
    )
    def it_gates_the_pypi_publish_on_every_required_result(self, clause: str) -> None:
        condition = ' '.join(_condition(_jobs()['publish-pypi']).split())

        assert clause in condition

    def it_skips_existing_files_when_publishing_to_production_pypi(self) -> None:
        publish_step = next(
            step for step in _steps('publish-pypi') if 'pypi-publish' in json_text(step.get('uses', ''))
        )

        assert json_object(publish_step['with'])['skip-existing'] is True


@pytest.mark.medium
class DescribeReleaseWorkflowCheckout:
    def it_finds_the_jobs_that_check_out_the_release(self) -> None:
        assert set(_job_ids_with_checkout(excluding='verify-tag')) == {
            'ci-gate',
            'benchmark',
            'attrs-compat',
            'large-tests',
            'verdict-parity',
            'build',
            'github-release',
        }

    @pytest.mark.parametrize('job_id', _job_ids_with_checkout(excluding='verify-tag'))
    def it_checks_out_the_release_ref(self, job_id: str) -> None:
        for checkout in _checkout_steps(_jobs()[job_id]):
            assert json_text(json_object(checkout['with'])['ref']) == RELEASE_REF

    @pytest.mark.parametrize('job_id', _job_ids_with_checkout())
    def it_does_not_persist_credentials_in_the_checkout(self, job_id: str) -> None:
        for checkout in _checkout_steps(_jobs()[job_id]):
            assert json_object(checkout['with'])['persist-credentials'] is False


@pytest.mark.medium
class DescribeReleaseWorkflowPermissions:
    def it_grants_read_only_contents_by_default(self) -> None:
        assert json_object(_workflow()['permissions']) == {'contents': 'read'}

    @pytest.mark.parametrize('job_id', ['publish-test-pypi', 'publish-pypi'])
    def it_grants_id_token_write_to_the_publishing_jobs(self, job_id: str) -> None:
        assert json_object(_jobs()[job_id]['permissions']) == {'id-token': 'write'}

    def it_grants_contents_write_to_the_github_release_job(self) -> None:
        assert json_object(_jobs()['github-release']['permissions']) == {'contents': 'write'}


@pytest.mark.medium
class DescribeReleaseWorkflowTagVerification:
    def it_passes_the_release_tag_to_every_guard_invocation_through_the_environment(self) -> None:
        guard_steps = [
            step for step in _steps('verify-tag') if 'verify_release_tag.py' in json_text(step.get('run', ''))
        ]

        assert len(guard_steps) == 2
        for step in guard_steps:
            assert '${{' not in json_text(step['run'])
            assert '"$RELEASE_TAG"' in json_text(step['run'])

    def it_fetches_the_release_tag_through_the_environment_inside_quotes(self) -> None:
        fetch_step = _step_named('verify-tag', 'Fetch release tag')

        assert '${{' not in json_text(fetch_step['run'])
        assert re.search(r'"[^"]*\$RELEASE_TAG[^"]*"', json_text(fetch_step['run']))

    def it_names_the_missing_tag_when_the_fetch_fails(self) -> None:
        fetch_step = _step_named('verify-tag', 'Fetch release tag')

        assert '::error::Release tag $RELEASE_TAG not found on origin. Push the tag before dispatching.' in (
            json_text(fetch_step['run'])
        )

    def it_checks_the_tag_name_before_fetching_and_the_full_guard_after(self) -> None:
        name_check = _step_index('verify-tag', lambda step: '--name-only' in json_text(step.get('run', '')))
        fetch = _step_index('verify-tag', lambda step: step.get('name') == 'Fetch release tag')
        full_guard = _step_index(
            'verify-tag',
            lambda step: (
                'verify_release_tag.py' in json_text(step.get('run', ''))
                and '--name-only' not in json_text(step['run'])
            ),
        )

        assert name_check < fetch < full_guard

    def it_names_the_guard_step_verify_release_tag(self) -> None:
        assert json_text(_step_named('verify-tag', 'Verify release tag')['run']).count('verify_release_tag.py') == 1

    def it_runs_the_dispatch_from_main_check_before_anything_else(self) -> None:
        first_step = _steps('verify-tag')[0]

        assert json_object(first_step['env']) == {'EVENT_NAME': '${{ github.event_name }}', 'REF': '${{ github.ref }}'}
        assert '${{' not in json_text(first_step['run'])

    @POSIX_ONLY
    def it_exits_non_zero_for_a_dispatch_that_is_not_from_main(self, tmp_path: Path) -> None:
        result = _run_step(_steps('verify-tag')[0], tmp_path, EVENT_NAME='workflow_dispatch', REF='refs/heads/feature')

        assert result.returncode != 0
        assert '::error::Refusing to release from refs/heads/feature; dispatch release.yml from main.' in result.stdout

    @pytest.mark.parametrize(
        ('event_name', 'ref'),
        [('workflow_dispatch', 'refs/heads/main'), ('push', 'refs/tags/v1.2.3')],
    )
    @POSIX_ONLY
    def it_allows_a_dispatch_from_main_and_a_tag_push(self, tmp_path: Path, event_name: str, ref: str) -> None:
        result = _run_step(_steps('verify-tag')[0], tmp_path, EVENT_NAME=event_name, REF=ref)

        assert result.returncode == 0, result.stdout


@pytest.mark.medium
class DescribeReleaseWorkflowPublishing:
    def it_serializes_runs_for_the_same_release_tag(self) -> None:
        concurrency = json_object(_workflow()['concurrency'])

        assert 'inputs.tag' in json_text(concurrency['group'])
        assert 'github.ref_name' in json_text(concurrency['group'])
        assert concurrency['cancel-in-progress'] is False

    def it_fails_the_regression_check_step_when_the_report_pipeline_fails(self) -> None:
        regression_step = _step_named('benchmark', 'Check for regression')

        assert json_text(regression_step['shell']) == 'bash'

    def it_fails_the_release_when_the_gate_wrote_no_release_notes(self) -> None:
        changelog_step = _step_named('github-release', 'Extract changelog for this version')

        assert '::error::The release docs gate wrote no release notes for $RELEASE_TAG.' in json_text(
            changelog_step['run']
        )

    def it_publishes_the_gated_release_notes_as_the_release_body(self) -> None:
        release_inputs = json_object(_step_named('github-release', 'Create GitHub Release')['with'])

        assert release_inputs['body_path'] == 'release_notes.md'

    def it_does_not_append_generated_notes_to_the_release_body(self) -> None:
        release_inputs = json_object(_step_named('github-release', 'Create GitHub Release')['with'])

        assert not release_inputs.get('generate_release_notes', False)


@pytest.mark.medium
class DescribeReleaseWorkflowInstallChecks:
    def it_pins_the_test_pypi_install_to_the_release_version(self) -> None:
        install_step = _step_named('verify-test-pypi', 'Install from Test PyPI')

        assert '"pytest-gremlins==${RELEASE_TAG#v}"' in json_text(install_step['run'])

    @POSIX_ONLY
    def it_exits_non_zero_when_the_test_pypi_version_differs_from_the_release_tag(self, tmp_path: Path) -> None:
        _write_fake_venv_python(tmp_path, installed_version='1.11.3')
        verify_step = _step_named('verify-test-pypi', 'Verify import and version')

        result = _run_step(verify_step, tmp_path, RELEASE_TAG='v1.12.0')

        assert result.returncode != 0
        assert '::error::Test PyPI version v1.11.3 does not match release tag v1.12.0' in result.stdout

    @POSIX_ONLY
    def it_succeeds_when_the_test_pypi_version_matches_the_release_tag(self, tmp_path: Path) -> None:
        _write_fake_venv_python(tmp_path, installed_version='1.12.0')
        verify_step = _step_named('verify-test-pypi', 'Verify import and version')

        result = _run_step(verify_step, tmp_path, RELEASE_TAG='v1.12.0')

        assert result.returncode == 0, result.stdout

    def it_names_the_wheel_version_variable_distinctly(self) -> None:
        verify_step = _step_named('verify-wheel', 'Verify import and version')

        assert 'WHEEL_VERSION=' in json_text(verify_step['run'])
        assert 'VERSION=' not in json_text(verify_step['run']).replace('WHEEL_VERSION=', '')


@pytest.mark.medium
class DescribeReleaseWorkflowLargeTierGate:
    """The large test tier is skipped on pull requests, so a release must run it and wait for it (issue #576)."""

    def it_makes_the_build_job_wait_for_the_large_tests_job(self) -> None:
        assert 'large-tests' in _needs(_jobs()['build'])

    def it_runs_the_large_tier_except_framework_recipes_in_the_large_tests_job(self) -> None:
        commands = [step.get('run', '') for step in _steps('large-tests')]

        assert 'uv run pytest tests -m "large and not framework_recipe" -v' in commands


@pytest.mark.medium
class DescribeReleaseWorkflowWipGate:
    """A release fails when the tagged commit contains a ``wip`` test, before any other release job starts."""

    WIP_STEP = 'Refuse a release that contains wip tests'

    def it_runs_the_wip_check_on_the_tagged_commit_before_the_docs_build(self) -> None:
        checkout = _step_index('verify-tag', lambda step: step.get('name') == 'Check out the tagged commit')
        wip = _step_index('verify-tag', lambda step: step.get('name') == self.WIP_STEP)
        docs_build = _step_index('verify-tag', lambda step: step.get('name') == 'Build the docs site')

        assert checkout < wip < docs_build

    def it_runs_the_wip_script_in_the_project_environment(self) -> None:
        assert (
            json_text(_step_named('verify-tag', self.WIP_STEP)['run']) == 'uv run python scripts/check_no_wip_tests.py'
        )

    def it_has_no_condition_or_failure_override_on_the_wip_step(self) -> None:
        step = _step_named('verify-tag', self.WIP_STEP)

        assert 'if' not in step
        assert 'continue-on-error' not in step


RELEASE_BLOCKER_SCRIPT = 'scripts/check_no_release_blockers.py'


def _verify_tag_blocker_steps() -> list[JsonObject]:
    return [step for step in _steps('verify-tag') if RELEASE_BLOCKER_SCRIPT in json_text(step.get('run', ''))]


@pytest.mark.medium
class DescribeReleaseBlockerGate:
    """A release fails while a release-blocker issue is open; verify-tag checks it on the tag (#1039)."""

    def it_checks_for_blockers_once_in_verify_tag(self) -> None:
        assert len(_verify_tag_blocker_steps()) == 1

    def it_checks_in_verify_tag_on_the_tagged_commit_before_the_docs_build(self) -> None:
        checkout = _step_index('verify-tag', lambda step: step.get('name') == 'Check out the tagged commit')
        blockers = _step_index('verify-tag', lambda step: RELEASE_BLOCKER_SCRIPT in json_text(step.get('run', '')))
        docs_build = _step_index('verify-tag', lambda step: step.get('name') == 'Build the docs site')

        assert checkout < blockers < docs_build

    def it_passes_the_workflow_token_through_the_environment(self) -> None:
        step = _verify_tag_blocker_steps()[0]

        assert json_object(step['env'])['GITHUB_TOKEN'] == '${{ github.token }}'  # noqa: S105 - a workflow expression, not a secret
        assert '${{' not in json_text(step['run'])

    def it_has_no_condition_or_failure_override_on_the_blocker_step(self) -> None:
        step = _verify_tag_blocker_steps()[0]

        assert 'if' not in step
        assert 'continue-on-error' not in step

    def it_grants_verify_tag_issues_read_beside_contents_read(self) -> None:
        assert json_object(_jobs()['verify-tag']['permissions']) == {'contents': 'read', 'issues': 'read'}


PUBLISH_PATH_JOB_IDS = [
    'build',
    'verify-wheel',
    'publish-test-pypi',
    'verify-test-pypi',
    'publish-pypi',
    'github-release',
]


@pytest.mark.medium
class DescribeReleaseWorkflowCiGate:
    """A release requires main CI's test matrix to have passed for the tagged commit instead of rerunning it (#1014)."""

    def it_no_longer_reruns_the_test_matrix(self) -> None:
        assert 'test' not in _jobs()

    def it_waits_for_the_tag_to_verify_before_checking_ci(self) -> None:
        assert _needs(_jobs()['ci-gate']) == ['verify-tag']

    def it_runs_the_gate_script_for_the_tagged_commit(self) -> None:
        run = json_text(_step_named('ci-gate', 'Require a passing main CI run for the tagged commit')['run'])

        assert run == 'python3 scripts/check_ci_passed.py "$RELEASE_SHA"'

    def it_resolves_the_release_sha_from_the_checked_out_tag(self) -> None:
        run = json_text(_step_named('ci-gate', 'Resolve the tagged commit')['run'])

        assert run == 'echo "RELEASE_SHA=$(git rev-parse HEAD)" >> "$GITHUB_ENV"'

    def it_passes_the_token_through_the_environment(self) -> None:
        step = _step_named('ci-gate', 'Require a passing main CI run for the tagged commit')

        assert json_object(step['env'])['GITHUB_TOKEN'] == '${{ github.token }}'  # noqa: S105 - a workflow expression, not a secret
        assert '${{' not in json_text(step['run'])

    def it_has_no_condition_or_failure_override_on_the_gate_steps(self) -> None:
        overridden = [step.get('name') for step in _steps('ci-gate') if {'if', 'continue-on-error'} & step.keys()]

        assert overridden == []

    def it_grants_the_gate_job_only_the_read_permissions_it_needs(self) -> None:
        assert json_object(_jobs()['ci-gate']['permissions']) == {'actions': 'read', 'contents': 'read'}

    def it_gives_the_gate_job_a_timeout_longer_than_the_script_wait(self) -> None:
        timeout = _jobs()['ci-gate']['timeout-minutes']
        assert isinstance(timeout, int)
        assert timeout > 240

    @pytest.mark.parametrize('job_id', PUBLISH_PATH_JOB_IDS)
    def it_makes_every_publish_path_job_depend_on_the_gate_and_the_tag_check(self, job_id: str) -> None:
        ancestors = _ancestors(_jobs(), job_id)

        assert {'ci-gate', 'verify-tag'} <= ancestors

    def it_makes_the_build_job_wait_for_the_gate_directly(self) -> None:
        assert 'ci-gate' in _needs(_jobs()['build'])

    def it_does_not_make_the_gate_wait_for_any_job_but_the_tag_check(self) -> None:
        assert _ancestors(_jobs(), 'ci-gate') == {'verify-tag'}

    @pytest.mark.parametrize('job_id', ['benchmark', 'attrs-compat', 'large-tests'])
    def it_runs_the_release_only_jobs_alongside_the_gate_after_the_tag_check(self, job_id: str) -> None:
        assert _needs(_jobs()[job_id]) == ['verify-tag']

    def it_keeps_every_release_only_job_in_front_of_the_build(self) -> None:
        assert {'benchmark', 'attrs-compat', 'large-tests'} <= set(_needs(_jobs()['build']))


CLAUDE_MD = Path(__file__).resolve().parents[2] / 'CLAUDE.md'


@pytest.mark.medium
class DescribeReleaseTriggersInClaudeMd:
    """CLAUDE.md describes the triggers release.yml has: a tag push still starts a release (#1047)."""

    def it_starts_a_release_on_a_tag_push(self) -> None:
        assert json_object(_workflow()[True])['push'] == {'tags': ['v*']}

    def it_does_not_claim_every_release_run_is_a_dispatch(self) -> None:
        assert 'every run is a dispatch' not in CLAUDE_MD.read_text(encoding='utf-8')

    def it_says_verify_tag_runs_on_a_tag_push_and_a_dispatch(self) -> None:
        assert 'The `verify-tag` job runs on every release (tag push and dispatch).' in CLAUDE_MD.read_text(
            encoding='utf-8'
        )

    @pytest.mark.parametrize('job', ['verify-tag', 'ci-gate', 'benchmark', 'attrs-compat', 'large-tests'])
    def it_names_every_job_that_gates_a_hand_pushed_tag_release(self, job: str) -> None:
        text = ' '.join(CLAUDE_MD.read_text(encoding='utf-8').split())
        clause = text[text.index('A hand-pushed `v*` tag') :].split('. ', 1)[0]

        assert f'`{job}`' in clause

    def it_names_verify_wheel_which_publish_pypi_needs(self) -> None:
        text = ' '.join(CLAUDE_MD.read_text(encoding='utf-8').split())
        clause = text[text.index('A hand-pushed `v*` tag') :].split('. ', 1)[0]

        assert '`verify-wheel`' in clause

    def it_names_the_tag_release_py_checks_a_hand_pushed_tag_skips(self) -> None:
        text = ' '.join(CLAUDE_MD.read_text(encoding='utf-8').split())
        clause = '. '.join(text[text.index('A hand-pushed `v*` tag') :].split('. ', 2)[:2])

        assert 'tag_release.py' in clause
