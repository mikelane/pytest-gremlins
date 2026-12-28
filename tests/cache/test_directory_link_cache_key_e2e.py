"""A cached verdict retires when a directory link leads an import to other code (#1329).

``app/current`` is a link to ``app/blue`` or ``app/green``, which hold opposite answers. Only a mutated branch imports
through it, so neither the pre-scan nor the static walk says which one it loads, and pointing the link elsewhere
changes no Python file. Each case writes a cache with a cold run, changes the project so that a verdict changes, and
checks that the warm run reports what a run without the cache reports.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from tests.cache.source_reach_runs import (
    GREMLIN_ARGS,
    Run,
    run,
    write,
)
from tests.cache.v1_19_0_key_policy import key_like_v1_19_0

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_ALLOWED_THROUGH_A_COMPUTED_NAME = """
from importlib import import_module


def allowed(age):
    if age >= 18:
        return True
    module = 'app.current.limits'
    return import_module(module).ALLOW
"""
_ALLOWED_THROUGH_AN_INSERTED_PATH = """
def allowed(age):
    if age >= 18:
        return True
    from current.limits import ALLOW

    return ALLOW
"""
_INSERTS_THE_LIB_DIRECTORY = (
    'import pathlib\nimport sys\n\nsys.path.insert(0, str(pathlib.Path(__file__).parents[1] / "lib"))\n'
)
_TEST_ADULT = 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n'
_PROJECT = {
    # pytest itself never finishes collecting a rootdir whose links form a loop, so only tests/ is collected.
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
    'app/__init__.py': '',
    'app/calc.py': _ALLOWED_THROUGH_A_COMPUTED_NAME,
    'tests/test_calc.py': _TEST_ADULT,
}
_VARIANTS = {
    'blue/__init__.py': '',
    'blue/limits.py': 'ALLOW = False\n',
    'green/__init__.py': '',
    'green/limits.py': 'ALLOW = True\n',
}
_TARGETS = '--gremlin-targets=app/calc.py'
_NOT_CACHED = 'pytest-gremlins: a directory link leads to code the cache keys do not cover'


def _variants_in(directory: str) -> dict[str, str]:
    return {f'{directory}/{name}': text for name, text in _VARIANTS.items()}


_LINKED_PROJECT = {**_PROJECT, **_variants_in('app')}
_INSERTED_PATH_PROJECT = {
    **_PROJECT,
    'app/calc.py': _ALLOWED_THROUGH_AN_INSERTED_PATH,
    # The test module inserts the directory: a conftest loads early enough for the plugin to see it on the path.
    'tests/test_calc.py': _INSERTS_THE_LIB_DIRECTORY + '\n' + _TEST_ADULT,
    **_variants_in('lib'),
}


def _link(link: Path, target: str | Path) -> None:
    link.unlink(missing_ok=True)
    link.symlink_to(target, target_is_directory=True)


def _link_to_blue(root: Path) -> None:
    _link(root / 'app/current', 'blue')


def _link_to_green(root: Path) -> None:
    _link(root / 'app/current', 'green')


def _no_link(root: Path) -> None:
    (root / 'app/current').unlink(missing_ok=True)


def _link_through_another_link_to_blue(root: Path) -> None:
    _link(root / 'app/current', 'chosen')
    _link(root / 'app/chosen', 'blue')


def _point_the_other_link_at_green(root: Path) -> None:
    _link(root / 'app/chosen', 'green')


def _write_variants(directory: Path) -> None:
    for name, text in _VARIANTS.items():
        (directory / name).parent.mkdir(parents=True, exist_ok=True)
        (directory / name).write_text(text, encoding='utf-8')


def _link_to_blue_outside_the_rootdir(root: Path) -> None:
    outside = root.parent / f'{root.name}-outside'
    _write_variants(outside)
    _link(root / 'app/current', outside / 'blue')


def _link_to_blue_in_a_hidden_directory(root: Path) -> None:
    _write_variants(root / '.variants')
    _link(root / 'app/current', '../.variants/blue')


def _link_to_blue_in_a_linked_directory_outside_the_rootdir(root: Path) -> None:
    outside = root.parent / f'{root.name}-outside'
    _write_variants(outside)
    _link(root / 'app/current', 'missing')
    _link(outside / 'current', 'blue')
    _link(root / 'ext', outside)
    _call_the_module_in_ext(root)


def _call_the_module_in_ext(root: Path) -> None:
    calc = (root / 'app/calc.py').read_text(encoding='utf-8')
    (root / 'app/calc.py').write_text(calc.replace('app.current', 'ext.current'), encoding='utf-8')


def _point_the_link_in_ext_at_green(root: Path) -> None:
    _link(root / 'ext/current', 'green')


def _allow_in_app(root: Path) -> None:
    (root / 'app/blue/limits.py').write_text('ALLOW = True\n', encoding='utf-8')


def _allow_in_the_hidden_directory(root: Path) -> None:
    (root / '.variants/blue/limits.py').write_text('ALLOW = True\n', encoding='utf-8')


def _allow_outside_the_rootdir(root: Path) -> None:
    (root.parent / f'{root.name}-outside/blue/limits.py').write_text('ALLOW = True\n', encoding='utf-8')


_LINK_CHANGES = [
    pytest.param(_link_to_blue, _link_to_green, id='pointed elsewhere, False to True'),
    pytest.param(_link_to_green, _link_to_blue, id='pointed elsewhere, True to False'),
    pytest.param(_no_link, _link_to_green, id='added'),
    pytest.param(_link_to_green, _no_link, id='removed'),
    pytest.param(
        _link_through_another_link_to_blue,
        _point_the_other_link_at_green,
        id='another link on the way pointed elsewhere',
    ),
    pytest.param(
        _link_to_blue_in_a_linked_directory_outside_the_rootdir,
        _point_the_link_in_ext_at_green,
        id='inside a linked top-level directory, pointed elsewhere',
    ),
    pytest.param(_link_to_blue, _allow_in_app, id='kept, the module behind it edited'),
    pytest.param(
        _link_to_blue_outside_the_rootdir,
        _allow_outside_the_rootdir,
        id='kept, the module behind it outside the rootdir edited',
    ),
    pytest.param(
        _link_to_blue_in_a_hidden_directory,
        _allow_in_the_hidden_directory,
        id='kept, the module behind it in a hidden directory edited',
    ),
]


def _link_lib_to_blue(root: Path) -> None:
    _link(root / 'lib/current', 'blue')


def _link_lib_to_green(root: Path) -> None:
    _link(root / 'lib/current', 'green')


def _no_lib_link(root: Path) -> None:
    (root / 'lib/current').unlink(missing_ok=True)


def _allow_in_lib(root: Path) -> None:
    (root / 'lib/blue/limits.py').write_text('ALLOW = True\n', encoding='utf-8')


_LIB_LINK_CHANGES = [
    pytest.param(_link_lib_to_blue, _link_lib_to_green, id='pointed elsewhere'),
    pytest.param(_no_lib_link, _link_lib_to_green, id='added'),
    pytest.param(_link_lib_to_green, _no_lib_link, id='removed'),
    pytest.param(_link_lib_to_blue, _allow_in_lib, id='kept, the module behind it edited'),
]


def _runs_around_a_change(
    project: pytest.Pytester, files: dict[str, str], before: Callable[[Path], None], change: Callable[[Path], None]
) -> tuple[Run, Run, Run]:
    """Return the cold run, the warm run after the change, and a run of the changed project without the cache."""
    write(project, files)
    before(project.path)
    cold = run(project, _TARGETS)
    change(project.path)
    return cold, run(project, _TARGETS), run(project, _TARGETS, cache=False)


@pytest.mark.medium
class DescribeALinkAComputedImportGoesThrough:
    @pytest.mark.parametrize(('before', 'change'), _LINK_CHANGES)
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_it_leads_to_other_code(
        self,
        pytester_with_markers: pytest.Pytester,
        before: Callable[[Path], None],
        change: Callable[[Path], None],
    ) -> None:
        cold, warm, uncached = _runs_around_a_change(pytester_with_markers, _LINKED_PROJECT, before, change)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts

    def it_serves_the_new_verdicts_from_the_cache_on_a_second_run_after_the_change(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        _, warm, uncached = _runs_around_a_change(pytester_with_markers, _LINKED_PROJECT, _link_to_blue, _link_to_green)

        second = run(pytester_with_markers, _TARGETS)

        assert (second.verdicts, second.hits, second.misses) == (uncached.verdicts, warm.misses, 0)

    def it_serves_every_verdict_from_the_cache_when_links_form_loops(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, _LINKED_PROJECT)
        _link_to_blue(pytester_with_markers.path)
        _link(pytester_with_markers.path / 'app/blue/parent', '..')
        _link(pytester_with_markers.path / 'app/itself', 'itself')
        cold = run(pytester_with_markers, _TARGETS)

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)

    def it_says_which_link_keeps_the_results_out_of_the_cache(self, pytester_with_markers: pytest.Pytester) -> None:
        write(pytester_with_markers, _LINKED_PROJECT)
        _link_to_blue_outside_the_rootdir(pytester_with_markers.path)

        result = pytester_with_markers.runpytest_subprocess(*GREMLIN_ARGS, '--gremlin-cache', _TARGETS)

        output = result.stdout.str() + result.stderr.str()
        assert _NOT_CACHED in output
        assert '(app/current)' in output


@pytest.mark.medium
class DescribeALinkAnInsertedImportPathGoesThrough:
    @pytest.mark.parametrize(('before', 'change'), _LIB_LINK_CHANGES)
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_it_leads_to_other_code(
        self,
        pytester_with_markers: pytest.Pytester,
        before: Callable[[Path], None],
        change: Callable[[Path], None],
    ) -> None:
        cold, warm, uncached = _runs_around_a_change(pytester_with_markers, _INSERTED_PATH_PROJECT, before, change)

        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts

    def it_serves_every_verdict_from_the_cache_when_nothing_changed(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, _INSERTED_PATH_PROJECT)
        _link_lib_to_blue(pytester_with_markers.path)
        cold = run(pytester_with_markers, _TARGETS)

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)

    def it_serves_every_verdict_when_a_file_nothing_reaches_changes_in_a_project_without_links(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        write(pytester_with_markers, {**_INSERTED_PATH_PROJECT, 'app/unused.py': 'X = 1\n'})
        cold = run(pytester_with_markers, _TARGETS)
        write(pytester_with_markers, {'app/unused.py': 'X = 2\n'})

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.hits, warm.misses) == (cold.misses, 0)


@pytest.mark.medium
class DescribeAProjectWithLinksAndNoComputedImport:
    def it_serves_every_verdict_from_the_cache_when_a_link_is_pointed_elsewhere(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        calc = 'def allowed(age):\n    return age >= 18\n'
        write(pytester_with_markers, {**_LINKED_PROJECT, 'app/calc.py': calc})
        _link_to_blue(pytester_with_markers.path)
        cold = run(pytester_with_markers, _TARGETS)
        _link_to_green(pytester_with_markers.path)

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.hits, warm.misses) == (cold.misses, 0)


@pytest.mark.medium
class DescribeRowsV1190WroteForALinkThatIsGone:
    def it_reports_the_verdicts_of_a_run_without_the_cache(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        write(pytester_with_markers, _LINKED_PROJECT)
        _link_to_green(pytester_with_markers.path)
        with monkeypatch.context() as patch:
            key_like_v1_19_0(patch)
            seeded = run(pytester_with_markers, _TARGETS, in_process=True)
        _no_link(pytester_with_markers.path)

        upgraded = run(pytester_with_markers, _TARGETS, in_process=True)

        uncached = run(pytester_with_markers, _TARGETS, cache=False)
        assert seeded.verdicts != uncached.verdicts
        assert upgraded.verdicts == uncached.verdicts
