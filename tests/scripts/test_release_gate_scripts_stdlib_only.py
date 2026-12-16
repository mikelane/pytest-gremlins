"""The release gates run from the default branch with a bare interpreter, so each must import with the stdlib alone."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

SCRIPTS_DIRECTORY = Path(__file__).resolve().parents[2] / 'scripts'
RELEASE_GATE_SCRIPTS = (
    'tag_release',
    'check_version_change',
    'check_release_docs',
    'check_no_release_blockers',
    'check_ci_passed',
)
IMPORT_FROM_SCRIPTS_DIRECTORY = (
    'import importlib, sys; sys.path.insert(0, sys.argv[1]); importlib.import_module(sys.argv[2])'
)


def _release_interpreter() -> str:
    """The Python 3.11 the release workflows target when one is installed, else the running interpreter."""
    return shutil.which('python3.11') or sys.executable


@pytest.mark.medium
class DescribeReleaseGateScriptImports:
    @pytest.mark.parametrize('module_name', RELEASE_GATE_SCRIPTS)
    def it_imports_with_only_the_standard_library(self, module_name: str) -> None:
        import_process = subprocess.run(
            [
                _release_interpreter(),
                '-I',
                '-S',
                '-B',
                '-c',
                IMPORT_FROM_SCRIPTS_DIRECTORY,
                str(SCRIPTS_DIRECTORY),
                module_name,
            ],
            capture_output=True,
            text=True,
            check=False,
        )

        assert import_process.returncode == 0, import_process.stderr
