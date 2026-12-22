"""On POSIX a backslash is an ordinary filename character, so the report path must keep it."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from pytest_gremlins.reporting.project_paths import relative_to_project_root

posix_only = pytest.mark.skipif(os.sep != '/', reason='POSIX path semantics')


@pytest.mark.small
@posix_only
class DescribeRelativeToProjectRootWithBackslashesOnPosix:
    @pytest.mark.parametrize(
        ('file_path', 'root', 'expected'),
        [
            ('/p/a\\b.py', '/p', 'a\\b.py'),
            ('a\\b.py', None, 'a\\b.py'),
            ('a\\b.py', '/p', 'a\\b.py'),
            ('/q/a\\b.py', '/p', '/q/a\\b.py'),
        ],
    )
    def it_keeps_a_literal_backslash_in_a_filename(self, file_path: str, root: str | None, expected: str) -> None:
        assert relative_to_project_root(file_path, root) == expected


@pytest.mark.small
class DescribeRelativeToProjectRootWithAnEmptyPath:
    @pytest.mark.parametrize('root', [None, ''])
    def it_returns_an_empty_path_unchanged_without_a_root(self, root: str | None) -> None:
        assert relative_to_project_root('', root) == ''

    def it_returns_an_empty_path_unchanged_against_an_absolute_root(self, tmp_path: Path) -> None:
        assert relative_to_project_root('', str(tmp_path)) == ''
