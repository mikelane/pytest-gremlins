"""Adversarial QA findings for issue #1245: unnormalized ``..`` components in report file paths.

Gremlin file paths are built as ``rootdir / target`` without normalization, so a configured target such as
``../shared`` or ``pkg/../sample.py`` reaches the exporters with ``..`` still in it.
"""

from __future__ import annotations

import json
from pathlib import (
    Path,
    PurePosixPath,
)

import pytest

from pytest_gremlins.reporting.project_paths import relative_to_project_root


@pytest.mark.small
class DescribeRelativeToProjectRootWithParentComponents:
    def it_does_not_turn_a_file_outside_the_root_into_a_relative_path_that_escapes_it(self) -> None:
        result = relative_to_project_root('/home/user/project/../shared/mod.py', '/home/user/project')

        assert PurePosixPath(result).parts[0] != '..'

    def it_returns_the_normalized_relative_path_of_a_file_below_the_root(self) -> None:
        assert relative_to_project_root('/home/user/project/pkg/../mod.py', '/home/user/project') == 'mod.py'

    def it_returns_a_file_outside_the_root_normalized_and_absolute(self) -> None:
        assert relative_to_project_root('/home/user/project/../shared/mod.py', '/home/user/project') == (
            '/home/user/shared/mod.py'
        )

    def it_normalizes_parent_components_in_the_root_too(self) -> None:
        assert relative_to_project_root('/home/user/project/mod.py', '/home/user/other/../project') == 'mod.py'


@pytest.mark.small
class DescribeRelativeToProjectRootWithARelativeRoot:
    def it_strips_a_relative_root_from_a_relative_file_path(self) -> None:
        assert relative_to_project_root('src/pkg/auth.py', 'src') == 'pkg/auth.py'

    def it_leaves_a_relative_path_outside_a_relative_root_as_given(self) -> None:
        assert relative_to_project_root('lib/auth.py', 'src') == 'lib/auth.py'


@pytest.mark.small
class DescribeRelativeToProjectRootWithASymlinkLoop:
    def it_returns_the_path_unchanged_when_resolving_raises_a_runtime_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def raise_symlink_loop(*_args: object, **_kwargs: object) -> Path:
            raise RuntimeError('Symlink loop')

        monkeypatch.setattr(Path, 'resolve', raise_symlink_loop)

        assert relative_to_project_root('/elsewhere/mod.py', '/home/user/project') == '/elsewhere/mod.py'


_SRC = """
def is_positive(x):
    return x > 0
"""
_TEST = """
from sample import is_positive


def test_is_positive():
    assert is_positive(1) is True
"""


@pytest.mark.medium
@pytest.mark.usefixtures('utf8_child_output')
class DescribeStrykerKeyForATargetWithParentComponents:
    def it_keys_the_file_by_its_normalized_project_relative_path(self, pytester_with_markers: pytest.Pytester) -> None:
        pytester_with_markers.makepyfile(sample=_SRC, test_sample=_TEST)
        (pytester_with_markers.path / 'pkg').mkdir()

        pytester_with_markers.runpytest_subprocess(
            '--gremlins',
            '--gremlin-targets=pkg/../sample.py',
            '--gremlin-report=stryker',
            '-p',
            'no:cacheprovider',
        )

        report_path = Path(pytester_with_markers.path, 'coverage', 'gremlins', 'stryker-mutation-report.json')
        assert list(json.loads(report_path.read_text())['files']) == ['sample.py']
