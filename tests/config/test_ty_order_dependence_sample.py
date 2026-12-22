"""ty type-checks ``tests/fixtures/order_dependence_sample`` as its own project (#1288).

The fixture is excluded from the repository's ty run because its ``sample`` module is importable only with the
fixture directory as import root, and putting it on the repository's roots would let any ``import sample`` in src or
tests resolve. ``ty.toml`` inside the fixture makes it a project of its own, so ``ty check`` run from there reads
``sample.py`` and ``check_sample.py`` with that import root and every rule at error.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURE_DIRECTORY = REPO_ROOT / 'tests' / 'fixtures' / 'order_dependence_sample'
TY_ERROR_EXIT_CODE = 1


def _ty_check_in(directory: Path) -> subprocess.CompletedProcess[str]:
    # Look beside the running interpreter first, so the suite passes when the venv is not on PATH.
    ty_executable = shutil.which('ty', path=str(Path(sys.executable).parent)) or shutil.which('ty')
    assert ty_executable is not None, 'ty is not installed (uv sync installs it with the dev group)'
    # ci.yml sets FORCE_COLOR workflow-wide; colour codes would hide the file names from the assertions.
    environment = {name: value for name, value in os.environ.items() if name not in {'FORCE_COLOR', 'NO_COLOR'}}
    # --python names the interpreter that has pytest, which check_sample.py imports; a copy in tmp_path has no .venv.
    return subprocess.run(
        [ty_executable, 'check', '--color', 'never', '--python', sys.prefix],
        cwd=directory,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.medium
class DescribeTyOrderDependenceSample:
    def it_passes_on_the_committed_fixture(self) -> None:
        ty_run = _ty_check_in(FIXTURE_DIRECTORY)

        assert ty_run.returncode == 0, ty_run.stdout + ty_run.stderr

    @pytest.mark.parametrize(
        ('file_name', 'planted_code'),
        [
            pytest.param('sample.py', "\nPLANTED: int = 'text'\n", id='sample-type-error'),
            pytest.param('check_sample.py', "\nPLANTED: int = 'text'\n", id='check-type-error'),
        ],
    )
    def it_fails_and_names_the_file_when_a_type_error_is_planted(
        self, tmp_path: Path, file_name: str, planted_code: str
    ) -> None:
        # The repository's pyproject.toml sits above the copy, as in the real layout: its [tool.ty.src] exclude hides
        # the fixture unless the fixture's own ty.toml makes it a project. Without that root config this test would
        # pass even with ty.toml deleted.
        copied_root = tmp_path / 'repo'
        # ty fails with exit 2, not 1, when an [tool.ty.environment] extra-paths directory is missing, so create them.
        (copied_root / 'src').mkdir(parents=True)
        (copied_root / 'scripts').mkdir()
        shutil.copy(REPO_ROOT / 'pyproject.toml', copied_root / 'pyproject.toml')
        copied_fixture = copied_root / 'tests' / 'fixtures' / 'order_dependence_sample'
        shutil.copytree(FIXTURE_DIRECTORY, copied_fixture)
        planted_file = copied_fixture / file_name
        planted_file.write_text(planted_file.read_text(encoding='utf-8') + planted_code, encoding='utf-8')

        ty_run = _ty_check_in(copied_fixture)

        assert ty_run.returncode == TY_ERROR_EXIT_CODE, ty_run.stdout + ty_run.stderr
        assert file_name in ty_run.stdout
