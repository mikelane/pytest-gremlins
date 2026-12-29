"""Which hidden directories the cache keys cover, and what bounds the search through them (#1329)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins import plugin

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterator,
    )

_NO_CHANGE = {'app/calc.py': 'from limits import ALLOW\n', 'tests/test_calc.py': 'import app.calc\n'}
_PLAIN = {
    'app/calc.py': 'import sys\nsys.path.insert(0, D)\nfrom limits import ALLOW\n',
    'tests/test_calc.py': 'import app.calc\n',
}
_COMPUTED = {
    'app/calc.py': 'import importlib\nimportlib.import_module(NAME)\n',
    'tests/test_calc.py': 'import app.calc\n',
}
_IMPORTS = [pytest.param(_PLAIN, id='changed path'), pytest.param(_COMPUTED, id='computed name')]


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(text, encoding='utf-8')


def _keys(root: Path) -> tuple[dict[str, str], dict[str, str]]:
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_calc.py::test_it': ''}
    target = root / 'app/calc.py'
    plugin._hash_sources_and_tests_for_cache(
        session, {str(target): target.read_text(encoding='utf-8')}, root, recorded_modules={}
    )
    return session.source_hashes, session.test_hashes


def _keys_change(root: Path, edited: str) -> bool:
    _write(root, {edited: 'ALLOW = False\n'})
    before = _keys(root)
    _write(root, {edited: 'ALLOW = True\n'})
    return _keys(root) != before


@pytest.mark.medium
class DescribeTheHiddenDirectoriesInAKey:
    @pytest.mark.parametrize('files', _IMPORTS)
    @pytest.mark.parametrize('edited', ['.ci/limits.py', 'tools/.ci/limits.py', '.ci/.more/limits.py'])
    def it_covers_each_one_an_import_could_reach(self, tmp_path: Path, files: dict[str, str], edited: str) -> None:
        _write(tmp_path, files)

        assert _keys_change(tmp_path, edited)

    @pytest.mark.parametrize('files', _IMPORTS)
    @pytest.mark.parametrize('edited', ['.git/limits.py', '.hg/limits.py', '.venv/limits.py', '.tox/py/limits.py'])
    def it_leaves_out_version_control_and_environments(
        self, tmp_path: Path, files: dict[str, str], edited: str
    ) -> None:
        _write(tmp_path, {**files, '.venv/pyvenv.cfg': '', '.tox/py/pyvenv.cfg': ''})

        assert not _keys_change(tmp_path, edited)

    @pytest.mark.parametrize('files', _IMPORTS)
    def it_leaves_out_the_environment_the_run_uses_when_nothing_marks_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str]
    ) -> None:
        _write(tmp_path, files)
        monkeypatch.setattr(sys, 'prefix', str(tmp_path / '.pixi/envs/default'))

        assert not _keys_change(tmp_path, '.pixi/envs/default/lib/limits.py')
        assert _keys_change(tmp_path, '.pixi/limits.py')

    def it_leaves_them_all_out_when_no_import_could_reach_one(self, tmp_path: Path) -> None:
        _write(tmp_path, _NO_CHANGE)

        assert not _keys_change(tmp_path, '.ci/limits.py')

    @pytest.mark.parametrize('change', ["vars(sys)['path']", "getattr(sys, 'pa' + 'th')"])
    def it_leaves_them_all_out_when_the_path_changes_in_a_way_the_docs_name_as_a_limit(
        self, tmp_path: Path, change: str
    ) -> None:
        _write(tmp_path, {'app/calc.py': f'import sys\n{change}.insert(0, D)\nfrom limits import ALLOW\n'})
        _write(tmp_path, {'tests/test_calc.py': 'import app.calc\n'})

        assert not _keys_change(tmp_path, '.ci/limits.py')

    def it_leaves_out_a_file_no_import_names_when_every_name_is_known(self, tmp_path: Path) -> None:
        _write(tmp_path, {**_PLAIN, '.ci/limits.py': ''})

        assert not _keys_change(tmp_path, '.ci/unrelated.py')

    @pytest.mark.skipif(sys.platform == 'win32', reason='a link needs a privilege on Windows')
    def it_ends_when_links_in_one_form_a_loop(self, tmp_path: Path) -> None:
        _write(tmp_path, {**_PLAIN, '.ci/limits.py': ''})
        (tmp_path / '.ci/loop').symlink_to(tmp_path / '.ci', target_is_directory=True)

        assert _keys_change(tmp_path, '.ci/limits.py')


@pytest.mark.medium
class DescribeALargeHiddenDirectory:
    def it_is_covered_whole_when_it_holds_more_files_than_the_walk_follows(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(plugin, '_HIDDEN_FILES_TO_FOLLOW', 1)
        _write(tmp_path, {**_PLAIN, '.ci/limits.py': 'import helper\n', '.ci/helper.py': ''})

        assert _keys_change(tmp_path, '.ci/unrelated.py')

    @pytest.mark.parametrize('files', _IMPORTS)
    @pytest.mark.parametrize('limit', ['_HIDDEN_FILES_TO_READ', '_HIDDEN_ENTRIES_TO_LIST'])
    def it_leaves_the_gremlins_without_a_key_beyond_the_limit_and_names_the_largest_directory(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        capfd: pytest.CaptureFixture[str],
        files: dict[str, str],
        limit: str,
    ) -> None:
        monkeypatch.setattr(plugin, limit, 3)
        _write(tmp_path, {**files, '.a/one.py': '', '.big/one.py': '', '.big/two.py': '', '.big/three.py': ''})

        assert _keys(tmp_path) == ({}, {})

        output = ''.join(capfd.readouterr())
        assert '(.big: ' in output
        assert 'neither read from nor written to the cache' in output

    @pytest.mark.parametrize('limit', ['_HIDDEN_FILES_TO_READ', '_HIDDEN_ENTRIES_TO_LIST'])
    def it_stops_listing_at_the_limit(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str) -> None:
        monkeypatch.setattr(plugin, limit, 3)
        _write(tmp_path, {**_PLAIN, **{f'.big/d{n}/m.py': '' for n in range(50)}})
        listed: list[str] = []
        walk = os.walk

        def _walk_noting(
            top: Path, onerror: Callable[[OSError], object] | None = None
        ) -> Iterator[tuple[str, list[str], list[str]]]:
            for entry in walk(top, onerror=onerror):
                listed.append(entry[0])
                yield entry

        monkeypatch.setattr(plugin.os, 'walk', _walk_noting)

        _keys(tmp_path)

        assert len([directory for directory in listed if '.big' in directory]) < 10

    def it_costs_no_key_when_no_import_could_reach_it(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(plugin, '_HIDDEN_FILES_TO_READ', 1)
        _write(tmp_path, {**_NO_CHANGE, '.big/one.py': '', '.big/two.py': ''})

        source, test = _keys(tmp_path)

        assert (len(source), len(test)) == (1, 1)


@pytest.mark.medium
class DescribeAModuleOnlyAComputedImportLoads:
    @pytest.mark.parametrize(
        'statement',
        [
            'import env.limits',
            'import os, env.limits',
            'import env . limits',
            'from env import limits',
            'from env \\\n    import limits',
            'from env.limits import ALLOW',
            'import app, env',
            'import app, \\\n    env',
            'from . import env',
            'from . import (  # both (of them)\n    app,\n    env,\n)',
            "__import__('env.limits')",
            "import importlib\nimportlib.import_module(\n    'env',\n)",
        ],
    )
    def it_counts_an_environment_it_imports_however_the_import_is_written(self, tmp_path: Path, statement: str) -> None:
        _write(tmp_path, {**_COMPUTED, 'bridge.py': f'{statement}\n', 'env/pyvenv.cfg': ''})
        _write(tmp_path, {'env/__init__.py': 'from env import limits\n'})

        assert _keys_change(tmp_path, 'env/limits.py')

    def it_is_not_read_for_imports_when_it_only_mentions_the_name(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(
            tmp_path, {**_COMPUTED, 'bridge.py': "# See the docs. The env is 'env'.\nenv = 1\n", 'env/pyvenv.cfg': ''}
        )
        parsed: list[Path] = []
        targets = plugin._import_targets_under

        def _targets_noting(rootdir: Path, scope: Path | None, path: Path, memo: plugin._KeyMemo) -> frozenset[Path]:
            parsed.append(path)
            return targets(rootdir, scope, path, memo)

        monkeypatch.setattr(plugin, '_import_targets_under', _targets_noting)

        _keys(tmp_path)

        assert tmp_path / 'app/calc.py' in parsed
        assert tmp_path / 'bridge.py' not in parsed
