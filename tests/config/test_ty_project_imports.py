"""The committed ``[tool.ty]`` config resolves every import of the project's own modules (#1146).

An unresolved import turns everything taken from that module into ``Unknown``, which hides the diagnostics the
report exists to show. pytest puts ``tests`` on ``sys.path`` (``pythonpath``), and the scripts import their siblings
because ``python scripts/<name>.py`` puts ``scripts`` on it, so ty needs the same roots.
"""

from __future__ import annotations

import configparser
import os
from pathlib import Path
import re
import shutil
import subprocess

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
TY_CHECKED_DIRECTORIES = ('src', 'tests', 'scripts', 'benchmarks', 'examples')
# The group holds the whole module as ty prints it; a relative import (``.sibling``) starts with a dot.
UNRESOLVED_IMPORT_PATTERN = re.compile(r'error\[import-not-found\] Cannot resolve imported module `([^`]+)`')
PROJECT_MODULE_NAMES = {'pytest_gremlins', 'tests', 'scripts', 'benchmarks'} | {
    path.stem for directory in TY_CHECKED_DIRECTORIES for path in (REPO_ROOT / directory).rglob('*.py')
}
TY_SUMMARY_PATTERN = re.compile(r'^(Found \d+ diagnostics?|All checks passed!)$', re.MULTILINE)


def _environment_without_colour() -> dict[str, str]:
    # ci.yml sets FORCE_COLOR workflow-wide; colour codes would hide every diagnostic from the patterns above.
    return {name: value for name, value in os.environ.items() if name not in {'FORCE_COLOR', 'NO_COLOR'}}


def _unresolved_project_imports(directory: str) -> list[str]:
    ty_executable = shutil.which('ty')
    assert ty_executable is not None, 'ty is not installed (uv sync installs it with the dev group)'
    ty_run = subprocess.run(
        [ty_executable, 'check', directory, '--output-format', 'concise', '--color', 'never'],
        cwd=REPO_ROOT,
        env=_environment_without_colour(),
        capture_output=True,
        text=True,
        check=False,
    )
    output = ty_run.stdout + ty_run.stderr
    assert ty_run.returncode in {0, 1}, f'ty check {directory} exited {ty_run.returncode} (0 or 1 expected):\n{output}'
    assert TY_SUMMARY_PATTERN.search(output), (
        f'ty check {directory} printed no summary line, so its output is not trusted:\n{output}'
    )
    return sorted(
        line
        for line in ty_run.stdout.splitlines()
        if (match := UNRESOLVED_IMPORT_PATTERN.search(line)) and _is_project_module(match.group(1))
    )


def _is_project_module(module: str) -> bool:
    return module.startswith('.') or module.split('.', maxsplit=1)[0] in PROJECT_MODULE_NAMES


@pytest.mark.medium
class DescribeTyProjectImports:
    @pytest.mark.parametrize('directory', TY_CHECKED_DIRECTORIES)
    def it_resolves_every_import_of_a_project_module(self, directory: str) -> None:
        unresolved = _unresolved_project_imports(directory)

        assert unresolved == [], (
            f'[tool.ty] leaves project imports unresolved in {directory}: add the root to the config'
        )

    def it_reports_unresolved_project_imports_and_ignores_third_party_ones(self, tmp_path: Path) -> None:
        # A canary for the parsing: if ty changed its message format, the check above would pass on any tree.
        probe = tmp_path / 'probe.py'
        probe.write_text(
            'import pytest_gremlins.no_such_module\nimport no_such_third_party\nfrom .no_such_sibling import x\n',
            encoding='utf-8',
        )

        unresolved = _unresolved_project_imports(str(probe))

        # The path prefix differs per OS (drive letters, backslashes), so compare from the line number on.
        assert [re.sub(r'^.*?:(\d+:\d+: error)', r'\1', line) for line in unresolved] == [
            '1:8: error[import-not-found] Cannot resolve imported module `pytest_gremlins.no_such_module`',
            '3:7: error[import-not-found] Cannot resolve imported module `.no_such_sibling`',
        ]

    def it_finds_an_unresolved_project_import_when_the_caller_forces_colour(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # ci.yml sets FORCE_COLOR: "1" for every job, so the Test legs inherit it.
        monkeypatch.setenv('FORCE_COLOR', '1')
        probe = tmp_path / 'probe.py'
        probe.write_text('import pytest_gremlins.no_such_module\n', encoding='utf-8')

        assert len(_unresolved_project_imports(str(probe))) == 1


@pytest.mark.medium
class DescribeTyInTheToxTestEnvironment:
    def it_installs_ty_where_tox_runs_the_ty_import_tests(self) -> None:
        # tox runs `pytest -m "small or medium"` with only the [testenv] deps installed, and the tests above call ty.
        parser = configparser.ConfigParser()
        parser.read(REPO_ROOT / 'tox.ini', encoding='utf-8')
        deps = [line.strip() for line in parser['testenv']['deps'].splitlines() if line.strip()]

        assert any(re.match(r'ty([<>=!~ ]|$)', dep) for dep in deps), f'tox [testenv] deps lack ty: {deps}'
