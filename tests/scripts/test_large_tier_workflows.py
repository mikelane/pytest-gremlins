"""Structural tests for the large-tier jobs in large-tier.yml and release.yml (issue #799)."""

from __future__ import annotations

from pathlib import Path
from typing import (
    TYPE_CHECKING,
)

import pytest
import yaml

from tests.json_documents import (
    json_object_map,
    json_objects,
    yaml_mapping,
)

if TYPE_CHECKING:
    from tests.json_documents import JsonObject

WORKFLOWS_DIR = Path(__file__).resolve().parents[2] / '.github' / 'workflows'


def _jobs(workflow_name: str) -> dict[str, JsonObject]:
    return json_object_map(
        yaml_mapping(yaml.safe_load((WORKFLOWS_DIR / workflow_name).read_text(encoding='utf-8')))['jobs']
    )


def _steps(workflow_name: str, job: str) -> list[JsonObject]:
    return json_objects(_jobs(workflow_name)[job]['steps'])


@pytest.mark.medium
class DescribeLargeTierJobTimeouts:
    def it_gives_the_release_large_job_the_same_timeout_as_the_nightly_job(self) -> None:
        nightly_timeout = _jobs('large-tier.yml')['large']['timeout-minutes']

        assert _jobs('release.yml')['large-tests']['timeout-minutes'] == nightly_timeout


@pytest.mark.medium
class DescribeLargeTierWorkflowComments:
    def it_does_not_claim_failures_notify_the_repository_watchers(self) -> None:
        text = (WORKFLOWS_DIR / 'large-tier.yml').read_text(encoding='utf-8')

        assert "repository's watchers" not in text

    @pytest.mark.parametrize('workflow_name', ['large-tier.yml', 'ci.yml', 'release.yml'])
    def it_records_that_the_large_tier_runs_on_ubuntu_only(self, workflow_name: str) -> None:
        text = (WORKFLOWS_DIR / workflow_name).read_text(encoding='utf-8')

        assert 'large tier runs on ubuntu only' in text.lower()

    @pytest.mark.parametrize('workflow_name', ['large-tier.yml', 'release.yml'])
    def it_documents_that_the_attrs_full_test_skips_in_the_large_tier_jobs(self, workflow_name: str) -> None:
        text = (WORKFLOWS_DIR / workflow_name).read_text(encoding='utf-8')

        assert 'test_attrs_full skips' in text


@pytest.mark.medium
class DescribeThePreviousReleaseInTheLargeTierJobs:
    """The upgrade tests run v1.19.0 from its tag, and a shallow checkout has no tags (#1329)."""

    @pytest.mark.parametrize(('workflow_name', 'job'), [('release.yml', 'large-tests'), ('large-tier.yml', 'large')])
    def it_is_fetched_with_the_whole_history_and_no_stored_credentials(self, workflow_name: str, job: str) -> None:
        checkout = _steps(workflow_name, job)[0]['with']

        assert isinstance(checkout, dict)
        assert (checkout['fetch-depth'], checkout['persist-credentials']) == (0, False)

    def it_leaves_the_release_job_on_the_released_commit(self) -> None:
        checkout = _steps('release.yml', 'large-tests')[0]['with']

        assert isinstance(checkout, dict)
        assert checkout['ref'] == '${{ env.RELEASE_REF }}'

    @pytest.mark.parametrize(('workflow_name', 'job'), [('release.yml', 'large-tests'), ('large-tier.yml', 'large')])
    def it_is_resolved_before_the_tests_run_and_may_not_be_missing(self, workflow_name: str, job: str) -> None:
        commands = [str(step.get('run', '')) for step in _steps(workflow_name, job)]
        resolves = [n for n, command in enumerate(commands) if "'refs/tags/v1.19.0^{commit}'" in command]
        tests = [n for n, command in enumerate(commands) if 'pytest tests' in command]

        assert resolves
        assert tests
        assert resolves[0] < tests[0]
        assert _steps(workflow_name, job)[tests[0]].get('env') == {'GREMLINS_REQUIRE_PREVIOUS_RELEASE': '1'}
