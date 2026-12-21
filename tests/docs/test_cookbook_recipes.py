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
import yaml

from .docs_facts import fenced_blocks
from .recipe_markers import (
    COOKBOOK_RECIPE_PAGES,
    COOKBOOK_ROOT,
    cookbook_recipes,
    unlisted_recipe_pages,
)
from .recipe_runner import (
    RECIPE_FIXTURES,
    REQUIREMENTS_FILE_NAME,
    create_recipe_venv,
    fixture_project_names,
    run_recipe,
)

if TYPE_CHECKING:
    from pathlib import Path

RECIPES = cookbook_recipes()


def _recipe_names(*, needs_packages: bool) -> list[str]:
    return sorted(
        name for name in RECIPES if (RECIPE_FIXTURES / name / REQUIREMENTS_FILE_NAME).is_file() is needs_packages
    )


def _yaml_blocks() -> list[object]:
    return [
        pytest.param('\n'.join(text for _, text in lines), id=f'{page.name}:{lines[0][0]}')
        for page in COOKBOOK_RECIPE_PAGES
        for language, lines in fenced_blocks(page)
        if language in {'yaml', 'yml'}
    ]


@pytest.mark.medium
class DescribeCookbookRecipeMarkers:
    """Every page in scope marks its runnable recipes, and every recipe has its fixture project."""

    @pytest.mark.parametrize('page', COOKBOOK_RECIPE_PAGES, ids=lambda page: page.stem)
    def it_marks_at_least_one_recipe_on_each_page(self, page: Path) -> None:
        assert cookbook_recipes([page]), f'{page.name} marks no recipe'

    def it_lists_every_cookbook_page_that_has_a_recipe_marker(self) -> None:
        unlisted = unlisted_recipe_pages(COOKBOOK_ROOT, COOKBOOK_RECIPE_PAGES)

        assert not unlisted, f'cookbook pages with a recipe marker that no test runs; list them: {unlisted}'

    def it_has_a_fixture_project_for_every_recipe(self) -> None:
        missing = sorted(name for name in RECIPES if not (RECIPE_FIXTURES / name).is_dir())

        assert not missing, f'recipes without a fixture project under {RECIPE_FIXTURES}: {missing}'

    def it_has_a_recipe_for_every_fixture_project(self) -> None:
        orphans = sorted(fixture_project_names() - RECIPES.keys())

        assert not orphans, f'fixture projects that no cookbook page marks a recipe for: {orphans}'


@pytest.mark.medium
class DescribeCookbookRecipesWithoutExtraPackages:
    """Recipes that need only pytest-gremlins and the plugins this repository installs."""

    @pytest.mark.parametrize('name', _recipe_names(needs_packages=False))
    def it_runs_the_recipe_as_its_page_shows(self, name: str, tmp_path: Path) -> None:
        run_recipe(RECIPES[name], RECIPE_FIXTURES / name, tmp_path / 'project', sys.executable)


@pytest.mark.large
@pytest.mark.framework_recipe
class DescribeCookbookRecipesWithExtraPackages:
    """Recipes for frameworks and plugins this repository does not install. They run nightly in the large tier.

    The class carries the ``framework_recipe`` marker, which keeps these recipes out of the release gate.
    """

    @pytest.mark.parametrize('name', _recipe_names(needs_packages=True))
    def it_runs_the_recipe_as_its_page_shows(self, name: str, tmp_path: Path) -> None:
        fixture = RECIPE_FIXTURES / name
        python = create_recipe_venv(fixture / REQUIREMENTS_FILE_NAME, tmp_path / 'venv')

        run_recipe(RECIPES[name], fixture, tmp_path / 'project', python)


@pytest.mark.small
class DescribeCookbookYamlBlocks:
    """CI workflows on the recipe pages are not run, but each must parse. Action inputs are checked by #1255."""

    @pytest.mark.parametrize('block', _yaml_blocks())
    def it_parses_as_a_yaml_mapping(self, block: str) -> None:
        assert isinstance(yaml.safe_load(block), dict)
