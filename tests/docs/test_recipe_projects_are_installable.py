"""A recipe ``pyproject.toml`` with a ``[project]`` table must name and version it so ``pip install -e .`` builds it.

The fixture conftest ``sys.path`` shim stands in for that install, so it would hide a page whose project cannot be
installed (docs/contributing.md: a shim must not hide a gap in the page's own configuration).
"""

from __future__ import annotations

import tomllib
from typing import Any

import pytest

from .recipes import (
    WriteFile,
    cookbook_recipes,
)


def _recipe_projects() -> dict[str, dict[str, Any]]:
    projects: dict[str, dict[str, Any]] = {}
    for name, recipe in cookbook_recipes().items():
        for step in recipe.steps:
            if isinstance(step, WriteFile) and step.path == 'pyproject.toml':
                project = tomllib.loads(step.text).get('project')
                if project is not None:
                    projects[name] = project
    return projects


RECIPE_PROJECTS = _recipe_projects()


@pytest.mark.medium
class DescribeRecipeProjectsAreInstallable:
    @pytest.mark.parametrize('recipe_name', sorted(RECIPE_PROJECTS))
    def it_names_the_project_so_pip_install_e_can_build_it(self, recipe_name: str) -> None:
        assert 'name' in RECIPE_PROJECTS[recipe_name], f'{recipe_name} page: [project] has no name'

    @pytest.mark.parametrize('recipe_name', sorted(RECIPE_PROJECTS))
    def it_gives_the_project_a_version_so_pip_install_e_can_build_it(self, recipe_name: str) -> None:
        assert 'version' in RECIPE_PROJECTS[recipe_name], f'{recipe_name} page: [project] has no version'
