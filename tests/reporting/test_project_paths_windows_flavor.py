"""Report paths use forward slashes on every platform, so Stryker and SonarQube keys match across operating systems.

Windows path semantics are simulated on any host by swapping the module's ``normpath`` for ``ntpath.normpath``
and its ``Path`` for ``PureWindowsPath``, so these tests run on the POSIX CI legs too.
"""

from __future__ import annotations

import ntpath
from pathlib import PureWindowsPath

import pytest

from pytest_gremlins.reporting import project_paths
from pytest_gremlins.reporting.project_paths import relative_to_project_root


class ResolvelessWindowsPath(PureWindowsPath):
    """A Windows path that resolves to itself, since a pure path cannot touch the file system."""

    def resolve(self) -> ResolvelessWindowsPath:
        return self


@pytest.fixture(autouse=True)
def windows_path_flavor(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(project_paths, 'normpath', ntpath.normpath)
    monkeypatch.setattr(project_paths, 'Path', ResolvelessWindowsPath)


@pytest.mark.small
class DescribeRelativeToProjectRootWithWindowsPaths:
    def it_strips_the_root_and_returns_forward_slashes(self) -> None:
        assert relative_to_project_root('C:\\proj\\pkg\\mod.py', 'C:\\proj') == 'pkg/mod.py'

    def it_returns_a_path_outside_the_root_with_forward_slashes(self) -> None:
        assert relative_to_project_root('C:\\elsewhere\\mod.py', 'C:\\proj') == 'C:/elsewhere/mod.py'

    def it_does_not_treat_a_sibling_directory_sharing_the_prefix_as_inside_the_root(self) -> None:
        assert relative_to_project_root('C:\\a\\proj2\\x.py', 'C:\\a\\proj') == 'C:/a/proj2/x.py'

    def it_returns_a_relative_path_outside_a_relative_root_with_forward_slashes(self) -> None:
        assert relative_to_project_root('lib\\auth.py', 'src') == 'lib/auth.py'

    def it_returns_a_relative_path_against_an_absolute_root_with_forward_slashes(self) -> None:
        assert relative_to_project_root('src\\auth.py', 'C:\\proj') == 'src/auth.py'

    @pytest.mark.parametrize('root', [None, ''])
    def it_returns_forward_slashes_without_a_root(self, root: str | None) -> None:
        assert relative_to_project_root('C:\\x\\y.py', root) == 'C:/x/y.py'

    def it_returns_forward_slashes_when_resolving_raises(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def raise_symlink_loop(_self: object) -> None:
            raise RuntimeError('Symlink loop')

        monkeypatch.setattr(ResolvelessWindowsPath, 'resolve', raise_symlink_loop)

        assert relative_to_project_root('C:\\elsewhere\\mod.py', 'C:\\proj') == 'C:/elsewhere/mod.py'
