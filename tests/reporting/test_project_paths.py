"""Report paths are made relative to the project root the same way for every exporter."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.project_paths import relative_to_project_root

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.small
class DescribeRelativeToProjectRoot:
    def it_returns_a_path_below_the_root_relative_to_it(self) -> None:
        assert relative_to_project_root('/home/user/project/sample.py', '/home/user/project') == 'sample.py'

    def it_keeps_the_subdirectories_of_a_nested_path_with_forward_slashes(self) -> None:
        assert relative_to_project_root('/home/user/project/pkg/mod.py', '/home/user/project') == 'pkg/mod.py'

    def it_ignores_a_trailing_slash_on_the_root(self) -> None:
        assert relative_to_project_root('/home/user/project/pkg/mod.py', '/home/user/project/') == 'pkg/mod.py'

    def it_leaves_a_path_outside_the_root_as_given(self) -> None:
        assert relative_to_project_root('/elsewhere/mod.py', '/home/user/project') == '/elsewhere/mod.py'

    def it_does_not_treat_a_sibling_directory_sharing_the_prefix_as_inside_the_root(self) -> None:
        assert relative_to_project_root('/a/proj2/x.py', '/a/proj') == '/a/proj2/x.py'

    def it_leaves_a_relative_path_as_given(self) -> None:
        assert relative_to_project_root('src/auth.py', '/home/user/project') == 'src/auth.py'

    @pytest.mark.parametrize('root', [None, ''])
    def it_leaves_the_path_as_given_without_a_root(self, root: str | None) -> None:
        assert relative_to_project_root('/home/user/project/sample.py', root) == '/home/user/project/sample.py'


@pytest.mark.medium
class DescribeRelativeToProjectRootThroughSymlinks:
    @pytest.fixture
    def linked_root(self, tmp_path: Path) -> tuple[Path, Path]:
        real = tmp_path / 'real'
        (real / 'pkg').mkdir(parents=True)
        link = tmp_path / 'link'
        link.symlink_to(real)
        return real, link

    def it_strips_a_resolved_path_from_a_root_given_through_a_symlink(self, linked_root: tuple[Path, Path]) -> None:
        real, link = linked_root

        assert relative_to_project_root(str(real / 'pkg' / 'mod.py'), str(link)) == 'pkg/mod.py'

    def it_strips_a_path_given_through_a_symlink_from_a_resolved_root(self, linked_root: tuple[Path, Path]) -> None:
        real, link = linked_root

        assert relative_to_project_root(str(link / 'pkg' / 'mod.py'), str(real)) == 'pkg/mod.py'
