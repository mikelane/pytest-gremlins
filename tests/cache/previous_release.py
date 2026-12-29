"""The source of an earlier release, taken from its tag, for tests that upgrade a cache it wrote (#1329)."""

from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

import pytest

REQUIRE_VARIABLE = 'GREMLINS_REQUIRE_PREVIOUS_RELEASE'
"""Set in CI jobs that fetch every tag, where a missing one must fail the tests that need it, not skip them."""

_GIT = shutil.which('git') or 'git'


def extract_release(repository: Path, tag: str, directory: Path) -> Path:
    """Return the ``src`` directory of ``tag``, extracted below ``directory``.

    A checkout without the tag skips the test, unless ``GREMLINS_REQUIRE_PREVIOUS_RELEASE`` is set. Any other failure
    fails it.
    """
    found = subprocess.run([_GIT, 'tag', '--list', tag], cwd=repository, capture_output=True, text=True, check=False)
    if found.returncode == 0 and not found.stdout.strip():
        missing = f'this checkout has no {tag} tag'
        if REQUIRE_VARIABLE in os.environ:
            pytest.fail(missing)
        pytest.skip(missing)
    archive = subprocess.run(
        [_GIT, 'archive', tag, 'src/pytest_gremlins'], cwd=repository, capture_output=True, check=False
    )
    if archive.returncode != 0:
        pytest.fail(f'could not read {tag} from {repository}: {archive.stderr.decode(errors="replace")}')
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as source:
        source.extractall(directory, filter='data')
    return directory / 'src'
