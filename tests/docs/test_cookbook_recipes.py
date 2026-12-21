"""The recipes marked on the cookbook pages run against their fixture projects and print what the pages show.

A recipe whose fixture project has no ``recipe-requires.txt`` runs with this repository's interpreter, in the medium
tier. A fixture project with that file needs packages this repository does not install (Django, FastAPI, ...), so its
recipe runs in the large tier, in a fresh virtual environment with those packages and this checkout of
pytest-gremlins.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from .recipes import (
    COOKBOOK_RECIPE_PAGES,
    RECIPE_FIXTURES,
    REQUIREMENTS_FILE,
    cookbook_recipes,
    run_recipe,
)

if TYPE_CHECKING:
    from pathlib import Path

RECIPES = cookbook_recipes()


def _recipe_names(*, needs_packages: bool) -> list[str]:
    return sorted(name for name in RECIPES if (RECIPE_FIXTURES / name / REQUIREMENTS_FILE).is_file() is needs_packages)


@pytest.mark.medium
class DescribeCookbookRecipeMarkers:
    """Every page in scope marks its runnable recipes, and every recipe has its fixture project."""

    @pytest.mark.parametrize('page', COOKBOOK_RECIPE_PAGES, ids=lambda page: page.stem)
    def it_marks_at_least_one_recipe_on_each_page(self, page: Path) -> None:
        assert cookbook_recipes([page]), f'{page.name} marks no recipe'

    def it_has_a_fixture_project_for_every_recipe(self) -> None:
        missing = sorted(name for name in RECIPES if not (RECIPE_FIXTURES / name).is_dir())

        assert not missing, f'recipes without a fixture project under {RECIPE_FIXTURES}: {missing}'

    def it_has_a_recipe_for_every_fixture_project(self) -> None:
        fixture_names = {path.name for path in RECIPE_FIXTURES.iterdir() if path.is_dir()}

        orphans = sorted(fixture_names - RECIPES.keys())

        assert not orphans, f'fixture projects that no cookbook page marks a recipe for: {orphans}'


@pytest.mark.medium
class DescribeCookbookRecipesWithoutExtraPackages:
    """Recipes that need only pytest-gremlins and the plugins this repository installs."""

    @pytest.mark.parametrize('name', _recipe_names(needs_packages=False))
    def it_runs_the_recipe_as_its_page_shows(self, name: str, tmp_path: Path) -> None:
        run_recipe(RECIPES[name], RECIPE_FIXTURES / name, tmp_path / 'project', sys.executable)
