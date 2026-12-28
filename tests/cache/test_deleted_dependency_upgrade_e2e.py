"""Rows v1.19.0 wrote are not replayed once a dependency its keys left out is gone (#1329).

v1.19.0 left two kinds of statically imported file out of a key without saying so: a package in a directory that cannot
be listed, and a file behind a link to a virtual environment. When such a dependency is deleted before the upgrade,
nothing in the project shows that a row was unsafe, so only the runner fidelity marker can retire it. The medium tests
seed rows with v1.19.0's rules in this process; the large ones run v1.19.0 itself, from its tag.
"""

from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
from typing import TYPE_CHECKING

import pytest

from tests.cache.source_reach_runs import (
    Run,
    run,
    write,
)
from tests.cache.v1_19_0_key_policy import key_like_v1_19_0

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterator,
    )

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_PREVIOUS_RELEASE = 'v1.19.0'
_REPOSITORY = Path(__file__).resolve().parents[2]
_GIT = shutil.which('git') or 'git'
_TARGETS = '--gremlin-targets=app/calc.py'
_SEARCHABLE_BUT_NOT_LISTABLE = 0o111

needs_mode_bits = [
    pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no mode bits that deny listing'),
    pytest.mark.skipif(getattr(os, 'geteuid', lambda: 1)() == 0, reason='root lists a directory whatever its mode'),
]


def _project(module: str, when_missing: str) -> dict[str, str]:
    calc = f"""
def allowed(age):
    if age >= 18:
        return True
    try:
        from {module} import ALLOW
    except ImportError:
        return {when_missing}
    return ALLOW
"""
    return {
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
        'app/__init__.py': '',
        'app/calc.py': calc,
        'tests/test_calc.py': 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n',
    }


def _lock_the_package(root: Path) -> None:
    (root / 'private').chmod(_SEARCHABLE_BUT_NOT_LISTABLE)


def _delete_the_package(root: Path) -> None:
    (root / 'private').chmod(0o755)
    shutil.rmtree(root / 'private')


def _link_to_an_environment(root: Path) -> None:
    outside = root.parent / f'{root.name}-outside'
    outside.mkdir()
    (outside / 'pyvenv.cfg').write_text('', encoding='utf-8')
    (outside / '__init__.py').write_text('', encoding='utf-8')
    (outside / 'limits.py').write_text('ALLOW = False\n', encoding='utf-8')
    (root / 'app/current').symlink_to(outside, target_is_directory=True)


def _delete_the_link(root: Path) -> None:
    (root / 'app/current').unlink()


def _change_nothing(_root: Path) -> None:
    pass


_UNSEEN_DEPENDENCIES = [
    pytest.param(
        {**_project('private', 'True'), 'private/__init__.py': 'ALLOW = False\n'},
        _lock_the_package,
        _delete_the_package,
        id='package that cannot be listed, zapped before, survives after',
        marks=needs_mode_bits,
    ),
    pytest.param(
        {**_project('private', 'False'), 'private/__init__.py': 'ALLOW = True\n'},
        _lock_the_package,
        _delete_the_package,
        id='package that cannot be listed, survived before, zapped after',
        marks=needs_mode_bits,
    ),
    pytest.param(
        _project('app.current.limits', 'True'),
        _link_to_an_environment,
        _delete_the_link,
        id='link to a virtual environment',
    ),
]
_SEEN_DEPENDENCY = pytest.param(
    {**_project('private', 'True'), 'private/__init__.py': 'ALLOW = False\n'},
    _change_nothing,
    _delete_the_package,
    id='package that can be listed',
)


@pytest.fixture
def project(pytester_with_markers: pytest.Pytester) -> Iterator[pytest.Pytester]:
    """A project whose ``private`` package a test may lock; it is opened again so pytest can remove it."""
    yield pytester_with_markers
    if (pytester_with_markers.path / 'private').is_dir():
        (pytester_with_markers.path / 'private').chmod(0o755)


def _runs_after_the_upgrade(project: pytest.Pytester, seeded: Run, *, in_process: bool) -> None:
    upgraded = run(project, _TARGETS, in_process=in_process)
    again = run(project, _TARGETS, in_process=in_process)

    uncached = run(project, _TARGETS, cache=False)
    assert seeded.verdicts != uncached.verdicts
    assert (upgraded.verdicts, upgraded.hits) == (uncached.verdicts, 0)
    assert (again.verdicts, again.hits, again.misses) == (uncached.verdicts, upgraded.misses, 0)


@pytest.mark.medium
class DescribeRowsKeyedByTheRulesOfV1190:
    @pytest.mark.parametrize(('files', 'prepare', 'delete'), _UNSEEN_DEPENDENCIES)
    def it_replays_none_once_a_dependency_the_key_left_out_is_gone(
        self,
        project: pytest.Pytester,
        monkeypatch: pytest.MonkeyPatch,
        files: dict[str, str],
        prepare: Callable[[Path], None],
        delete: Callable[[Path], None],
    ) -> None:
        write(project, files)
        prepare(project.path)
        with monkeypatch.context() as patch:
            key_like_v1_19_0(patch)
            seeded = run(project, _TARGETS, in_process=True)
        delete(project.path)

        _runs_after_the_upgrade(project, seeded, in_process=True)


@pytest.fixture(scope='session')
def previous_release_source(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The ``src`` directory of v1.19.0, from its tag."""
    archive = subprocess.run(
        [_GIT, 'archive', _PREVIOUS_RELEASE, 'src/pytest_gremlins'], cwd=_REPOSITORY, capture_output=True, check=False
    )
    if archive.returncode != 0:
        pytest.skip(f'this checkout has no {_PREVIOUS_RELEASE} tag')
    directory = tmp_path_factory.mktemp('previous-release')
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as source:
        source.extractall(directory, filter='data')
    return directory / 'src'


@pytest.mark.large
class DescribeACacheV1190Wrote:
    @pytest.mark.parametrize(('files', 'prepare', 'delete'), [*_UNSEEN_DEPENDENCIES, _SEEN_DEPENDENCY])
    def it_is_rebuilt_once_and_then_reused(
        self,
        project: pytest.Pytester,
        previous_release_source: Path,
        files: dict[str, str],
        prepare: Callable[[Path], None],
        delete: Callable[[Path], None],
    ) -> None:
        write(project, files)
        prepare(project.path)
        with pytest.MonkeyPatch.context() as patch:
            patch.setenv('PYTHONPATH', str(previous_release_source))
            imported = project.runpython_c('import pytest_gremlins; print(pytest_gremlins.__file__)')
            assert imported.stdout.str().startswith(str(previous_release_source))
            seeded = run(project, _TARGETS)
        delete(project.path)

        _runs_after_the_upgrade(project, seeded, in_process=False)
