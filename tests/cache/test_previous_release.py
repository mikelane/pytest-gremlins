"""When the tests that need an earlier release's source skip, and when they fail (#1329)."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

from tests.cache.previous_release import (
    REQUIRE_VARIABLE,
    extract_release,
)

# Both are caught everywhere: an unexpected skip would otherwise skip the test instead of failing it.
_OUTCOMES = (pytest.skip.Exception, pytest.fail.Exception)
_GIT = shutil.which('git') or 'git'
_TAG = 'v1.19.0'
_IDENTITY = {
    f'GIT_{role}_{field}': value
    for role in ('AUTHOR', 'COMMITTER')
    for field, value in (('NAME', 'Test'), ('EMAIL', 'test@example.invalid'))
}


def _git(repository: Path, *args: str) -> str:
    done = subprocess.run(
        [_GIT, *args], cwd=repository, env={**os.environ, **_IDENTITY}, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


@pytest.fixture
def repository(tmp_path: Path) -> Path:
    """A repository of its own with one commit that holds no file, and no tag."""
    path = tmp_path / 'repository'
    path.mkdir()
    _git(path, 'init', '--quiet')
    commit = _git(path, 'commit-tree', _git(path, 'write-tree'), '-m', 'empty')
    _git(path, 'update-ref', 'HEAD', commit)
    return path


@pytest.mark.medium
class DescribeExtractRelease:
    def it_skips_when_the_checkout_has_no_such_tag(
        self, repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(REQUIRE_VARIABLE, raising=False)

        with pytest.raises(_OUTCOMES, match=re.escape('no v1.19.0 tag')) as outcome:
            extract_release(repository, _TAG, tmp_path)

        assert outcome.type is pytest.skip.Exception

    def it_fails_without_the_tag_when_the_job_requires_it(
        self, repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(REQUIRE_VARIABLE, '1')

        with pytest.raises(_OUTCOMES, match=re.escape('no v1.19.0 tag')) as outcome:
            extract_release(repository, _TAG, tmp_path)

        assert outcome.type is pytest.fail.Exception

    def it_fails_when_the_tag_is_there_but_its_source_cannot_be_read(
        self, repository: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(REQUIRE_VARIABLE, raising=False)
        _git(repository, 'update-ref', f'refs/tags/{_TAG}', 'HEAD')

        with pytest.raises(_OUTCOMES, match=re.escape('src/pytest_gremlins')) as outcome:
            extract_release(repository, _TAG, tmp_path)

        assert outcome.type is pytest.fail.Exception

    def it_fails_when_git_cannot_read_the_repository(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(REQUIRE_VARIABLE, raising=False)
        monkeypatch.setenv('GIT_CEILING_DIRECTORIES', str(tmp_path.parent))

        with pytest.raises(_OUTCOMES, match=re.escape('not a git repository')) as outcome:
            extract_release(tmp_path, _TAG, tmp_path)

        assert outcome.type is pytest.fail.Exception
