"""No cached verdict rests on a directory scan that missed something (#1329).

A key that covers every module an import could load is only as good as the scan that found them. Python can import a
file below a directory whose permissions hide its listing, and it can go through a link the scan leaves out. Each case
writes a cache with a cold run, edits the module only a mutated branch imports, and checks that both later runs report
what a run without the cache reports.
"""

from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

import pytest

from tests.cache.refused_listings import refuse_to_list
from tests.cache.source_reach_runs import (
    GREMLIN_ARGS,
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
    from pathlib import Path

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_SEARCHABLE_BUT_NOT_LISTABLE = 0o111
_LISTABLE_BUT_NOT_SEARCHABLE = 0o444
_TARGETS = '--gremlin-targets=app/calc.py'
_NOT_LISTED = 'pytest-gremlins: could not list every directory the cache keys depend on'
_NOT_COVERED = 'pytest-gremlins: a directory link leads to code the cache keys do not cover'
_TEST_ADULT = 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n'

needs_mode_bits = [
    pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no mode bits that deny listing'),
    pytest.mark.skipif(getattr(os, 'geteuid', lambda: 1)() == 0, reason='root lists a directory whatever its mode'),
]


def _computed(module: str) -> str:
    return f"""
from importlib import import_module


def allowed(age):
    if age >= 18:
        return True
    module = '{module}'
    return import_module(module).ALLOW
"""


def _plain(module: str) -> str:
    return f"""
def allowed(age):
    if age >= 18:
        return True
    from {module} import ALLOW

    return ALLOW
"""


def _test_inserting(directory: str) -> str:
    inserts = f'sys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "{directory}"))\n'
    return f'import pathlib\nimport sys\n\n{inserts}\n{_TEST_ADULT}'


def _project(calc: str, test: str = _TEST_ADULT) -> dict[str, str]:
    return {
        'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
        'app/__init__.py': '',
        'app/calc.py': calc,
        'tests/test_calc.py': test,
    }


def _package(directory: str, allow: str = 'False') -> dict[str, str]:
    return {f'{directory}/__init__.py': '', f'{directory}/limits.py': f'ALLOW = {allow}\n'}


def _runs_around_an_edit(project: pytest.Pytester, module: str) -> tuple[Run, Run, Run, Run]:
    """Return the cold run, two runs after ``module`` changes its answer, and one without the cache."""
    cold = run(project, _TARGETS)
    (project.path / module).write_text('ALLOW = True\n', encoding='utf-8')
    return cold, run(project, _TARGETS), run(project, _TARGETS), run(project, _TARGETS, cache=False)


def _output(project: pytest.Pytester) -> str:
    result = project.runpytest_subprocess(*GREMLIN_ARGS, '--gremlin-cache', _TARGETS)
    return f'{result.stdout.str()}{result.stderr.str()}'


@pytest.fixture
def project(pytester_with_markers: pytest.Pytester) -> Iterator[pytest.Pytester]:
    """A project whose directories a test may lock; they are opened again so pytest can remove them."""
    yield pytester_with_markers
    for directory in ('private', 'locked', 'app/private', 'app/locked', 'tests/private'):
        if (pytester_with_markers.path / directory).is_dir():
            (pytester_with_markers.path / directory).chmod(0o755)


_HIDDEN_BEHIND_A_DIRECTORY = [
    pytest.param(
        _project(_computed('limits'), _test_inserting('private/shared')), 'private', id='computed name, on sys.path'
    ),
    pytest.param(
        _project(_plain('limits'), _test_inserting('private/shared')), 'private', id='plain import, on sys.path'
    ),
    pytest.param(
        _project(_plain('limits'), _test_inserting('app/private/shared')),
        'app/private',
        id='plain import, below a top-level directory',
    ),
]


@pytest.mark.medium
class DescribeAModuleBelowADirectoryThatCannotBeListed:
    pytestmark = needs_mode_bits

    @pytest.mark.parametrize(('files', 'locked'), _HIDDEN_BEHIND_A_DIRECTORY)
    def it_never_gives_a_verdict_from_the_cache_to_a_gremlin_that_could_import_it(
        self, project: pytest.Pytester, files: dict[str, str], locked: str
    ) -> None:
        write(project, {**files, **_package(f'{locked}/shared')})
        (project.path / locked).chmod(_SEARCHABLE_BUT_NOT_LISTABLE)

        cold, warm, again, uncached = _runs_around_an_edit(project, f'{locked}/shared/limits.py')

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == again.verdicts == uncached.verdicts
        assert (cold.hits, warm.hits, again.hits) == (0, 0, 0)

    def it_reports_current_verdicts_when_a_link_leads_to_it(self, project: pytest.Pytester) -> None:
        write(project, {**_project(_computed('app.current.limits')), **_package('private/shared')})
        (project.path / 'app/current').symlink_to('../private/shared', target_is_directory=True)
        (project.path / 'private').chmod(_SEARCHABLE_BUT_NOT_LISTABLE)

        cold, warm, again, uncached = _runs_around_an_edit(project, 'private/shared/limits.py')

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == again.verdicts == uncached.verdicts

    def it_names_the_directory_that_keeps_the_results_out_of_the_cache(self, project: pytest.Pytester) -> None:
        write(project, {**_project(_plain('limits'), _test_inserting('private/shared')), **_package('private/shared')})
        (project.path / 'private').chmod(_SEARCHABLE_BUT_NOT_LISTABLE)

        output = _output(project)

        assert _NOT_LISTED in output
        assert '(private: Permission denied)' in output

    def it_caches_again_once_the_directory_can_be_listed(self, project: pytest.Pytester) -> None:
        write(project, {**_project(_plain('limits'), _test_inserting('private/shared')), **_package('private/shared')})
        (project.path / 'private').chmod(_SEARCHABLE_BUT_NOT_LISTABLE)
        run(project, _TARGETS)
        (project.path / 'private').chmod(0o755)
        write(project, {'private/shared/limits.py': 'ALLOW = True\n'})

        restored = run(project, _TARGETS)
        again = run(project, _TARGETS)

        assert restored.verdicts == run(project, _TARGETS, cache=False).verdicts
        assert (again.verdicts, again.hits, again.misses) == (restored.verdicts, restored.misses, 0)

    def it_replays_no_verdict_v1_19_0_stored_when_the_directory_is_gone_by_the_upgrade(
        self, project: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write(project, {**_project(_computed('app.current.limits')), **_package('private/shared', allow='True')})
        (project.path / 'app/current').symlink_to('../private/shared', target_is_directory=True)
        (project.path / 'private').chmod(_SEARCHABLE_BUT_NOT_LISTABLE)
        with monkeypatch.context() as patch:
            key_like_v1_19_0(patch)
            seeded = run(project, _TARGETS, in_process=True)
        (project.path / 'app/current').unlink()

        upgraded = run(project, _TARGETS, in_process=True)

        uncached = run(project, _TARGETS, cache=False)
        assert seeded.verdicts != uncached.verdicts
        assert upgraded.verdicts == uncached.verdicts

    def it_changes_the_key_of_a_package_a_plain_import_names(self, project: pytest.Pytester) -> None:
        write(project, {**_project(_plain('private')), 'private/__init__.py': 'ALLOW = False\n'})
        (project.path / 'private').chmod(_SEARCHABLE_BUT_NOT_LISTABLE)

        cold, warm, again, uncached = _runs_around_an_edit(project, 'private/__init__.py')

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts
        assert (again.verdicts, again.hits, again.misses) == (uncached.verdicts, warm.misses, 0)

    def it_keeps_every_verdict_of_a_project_whose_imports_are_all_named(self, project: pytest.Pytester) -> None:
        files = _project('def allowed(age):\n    return age >= 18\n')
        write(project, {**files, 'private/unused.py': ''})
        (project.path / 'private').chmod(_SEARCHABLE_BUT_NOT_LISTABLE)
        cold = run(project, _TARGETS)

        warm = run(project, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)
        assert _NOT_LISTED not in _output(project)


@pytest.mark.medium
class DescribeADirectoryNobodyImportsFromThatIsLocked:
    pytestmark = needs_mode_bits

    @pytest.mark.parametrize('locked', ['locked', 'app/locked'])
    @pytest.mark.parametrize('mode', [0, _LISTABLE_BUT_NOT_SEARCHABLE])
    def it_does_not_hide_an_edit_elsewhere_in_the_project(
        self, project: pytest.Pytester, locked: str, mode: int
    ) -> None:
        files = _project(_computed('app.limits'))
        write(project, {**files, 'app/limits.py': 'ALLOW = False\n', f'{locked}/unused.py': ''})
        (project.path / locked).chmod(mode)

        cold, warm, again, uncached = _runs_around_an_edit(project, 'app/limits.py')

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == again.verdicts == uncached.verdicts


@pytest.mark.medium
class DescribeAListingTheOperatingSystemRefuses:
    """The same without mode bits, so it also runs as root and on Windows."""

    def it_never_gives_a_verdict_from_the_cache_to_a_gremlin_that_could_import_from_there(
        self, project: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write(project, {**_project(_plain('limits'), _test_inserting('private/shared')), **_package('private/shared')})
        refuse_to_list(monkeypatch, project.path / 'private')
        cold = run(project, _TARGETS, in_process=True)
        write(project, {'private/shared/limits.py': 'ALLOW = True\n'})

        warm = run(project, _TARGETS, in_process=True)

        uncached = run(project, _TARGETS, cache=False)
        assert cold.verdicts != uncached.verdicts
        assert (warm.verdicts, warm.hits) == (uncached.verdicts, 0)


def _link_below_app(root: Path) -> None:
    (root / 'app/current').symlink_to(root.parent / f'{root.name}-outside', target_is_directory=True)


def _link_at_the_top(root: Path) -> None:
    (root / 'current').symlink_to(root.parent / f'{root.name}-outside', target_is_directory=True)


def _hidden_link_at_the_top(root: Path) -> None:
    (root / '.current').symlink_to(root.parent / f'{root.name}-outside', target_is_directory=True)


_LINKS_TO_AN_ENVIRONMENT = [
    pytest.param(
        _project(_computed('app.current.limits')), _link_below_app, 'app/current', id='computed name, below app'
    ),
    pytest.param(
        _project(_plain('current.limits'), _test_inserting('app')), _link_below_app, 'app/current', id='on sys.path'
    ),
    pytest.param(_project(_computed('current.limits')), _link_at_the_top, 'current', id='computed name, at the top'),
    pytest.param(
        _project(_plain('limits'), _test_inserting('current')),
        _link_at_the_top,
        'current',
        id='on sys.path, at the top',
    ),
]


@pytest.mark.medium
class DescribeALinkToADirectoryASweepSkips:
    @pytest.mark.parametrize(('files', 'link', 'named'), _LINKS_TO_AN_ENVIRONMENT)
    def it_keeps_the_gremlins_that_could_go_through_it_out_of_the_cache(
        self, project: pytest.Pytester, files: dict[str, str], link: Callable[[Path], None], named: str
    ) -> None:
        outside = f'../{project.path.name}-outside'
        write(project, {**files, **_package(outside), f'{outside}/pyvenv.cfg': ''})
        link(project.path)

        cold, warm, again, uncached = _runs_around_an_edit(project, f'{outside}/limits.py')

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == again.verdicts == uncached.verdicts
        assert (cold.hits, warm.hits, again.hits) == (0, 0, 0)
        output = _output(project)
        assert _NOT_COVERED in output
        assert f'({named})' in output

    def it_counts_a_hidden_link_to_ordinary_code(self, project: pytest.Pytester) -> None:
        outside = f'../{project.path.name}-outside'
        write(project, {**_project(_plain('limits'), _test_inserting('.current')), **_package(outside)})
        _hidden_link_at_the_top(project.path)

        cold, warm, again, uncached = _runs_around_an_edit(project, f'{outside}/limits.py')

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == again.verdicts == uncached.verdicts

    def it_leaves_the_cache_on_for_a_hidden_link_to_a_virtual_environment(self, project: pytest.Pytester) -> None:
        outside = f'../{project.path.name}-outside'
        files = {**_project(_computed('app.limits')), 'app/limits.py': 'ALLOW = False\n', f'{outside}/pyvenv.cfg': ''}
        write(project, files)
        _hidden_link_at_the_top(project.path)
        cold = run(project, _TARGETS)

        warm = run(project, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)


@pytest.mark.medium
class DescribeALinkWhoseTargetAnotherLinkBringsIntoASweep:
    def it_caches_the_verdicts_and_retires_them_when_the_target_changes(self, project: pytest.Pytester) -> None:
        outside = f'../{project.path.name}-outside'
        write(project, {**_project(_computed('app.current.limits')), **_package(outside)})
        _link_below_app(project.path)
        _link_at_the_top(project.path)

        cold, warm, again, uncached = _runs_around_an_edit(project, f'{outside}/limits.py')

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts
        assert (again.verdicts, again.hits, again.misses) == (uncached.verdicts, warm.misses, 0)
