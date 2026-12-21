"""Framework recipe tests run nightly, not in the release gate (#1261).

An upstream framework release or a PyPI outage must not block a pytest-gremlins release, so ``release.yml`` deselects
the recipes that install packages this repository does not use, and ``large-tier.yml`` keeps running them.
"""

from __future__ import annotations

from pathlib import Path
import shlex
import tomllib

import pytest
import yaml

from tests.docs.test_cookbook_recipes import DescribeCookbookRecipesWithExtraPackages
from tests.json_documents import (
    json_object_map,
    json_objects,
    json_text,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS_DIR = REPO_ROOT / '.github' / 'workflows'
RECIPE_MARKER = 'framework_recipe'
LARGE_TIER_COMMAND = 'tests'


def _marker_expressions(workflow_name: str, job_name: str) -> list[str]:
    workflow = yaml.safe_load((WORKFLOWS_DIR / workflow_name).read_text(encoding='utf-8'))
    steps = json_objects(json_object_map(workflow['jobs'])[job_name]['steps'])
    commands = [shlex.split(json_text(step.get('run', ''))) for step in steps]
    return [words[words.index('-m') + 1] for words in commands if LARGE_TIER_COMMAND in words and '-m' in words]


@pytest.mark.medium
class DescribeFrameworkRecipesOutsideTheReleaseGate:
    def it_deselects_the_framework_recipes_in_the_release_large_tier(self) -> None:
        assert _marker_expressions('release.yml', 'large-tests') == [f'large and not {RECIPE_MARKER}']

    def it_keeps_running_the_framework_recipes_in_the_nightly_large_tier(self) -> None:
        assert _marker_expressions('large-tier.yml', 'large') == ['large']

    def it_registers_the_framework_recipe_marker(self) -> None:
        pyproject = tomllib.loads((REPO_ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        registered = pyproject['tool']['pytest']['ini_options']['markers']

        assert any(marker.startswith(f'{RECIPE_MARKER}:') for marker in registered)

    def it_marks_the_recipes_that_install_extra_packages(self) -> None:
        marks = {mark.name for mark in vars(DescribeCookbookRecipesWithExtraPackages)['pytestmark']}

        assert {'large', RECIPE_MARKER} <= marks
