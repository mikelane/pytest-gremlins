"""The paths ty gates, shared by the tests that pin each place that runs it (CI, pre-commit, the suppression scan)."""

from __future__ import annotations

TY_CHECKED_DIRECTORIES = ('src', 'tests', 'scripts', 'benchmarks', 'examples', 'demo')
TY_CHECKED_ROOT_FILES = ('hermeticity_gate.py', 'conftest.py', 'sitecustomize.py')
TY_GATED_PATHS = (*TY_CHECKED_DIRECTORIES, *TY_CHECKED_ROOT_FILES)
TY_PYTHON_VERSIONS = ('3.11', '3.14')


def ty_check_command(python_version: str) -> str:
    """Return the ty invocation every gate runs for one end of the supported Python range."""
    return f'uv run ty check --color never {" ".join(TY_GATED_PATHS)} --python-version {python_version}'


def locked_ty_check_command(python_version: str) -> str:
    """Return the ty invocation the local gates (pre-commit, tox) run from uv.lock with ``--frozen``."""
    return ty_check_command(python_version).replace('uv run', 'uv run --frozen', 1)
