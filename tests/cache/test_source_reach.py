"""The project files a cache key follows from its entry points through static imports (#1302)."""

from __future__ import annotations

import collections.abc
from importlib.machinery import (
    ModuleSpec,
    PathFinder,
)
import importlib.metadata
import importlib.util
import os
from pathlib import Path
import sys
import types
from typing import TYPE_CHECKING
from unittest.mock import (
    MagicMock,
    create_autospec,
)
import warnings

import pytest

from pytest_gremlins import plugin
from tests.cache.source_reach_runs import refuse_to_list

if TYPE_CHECKING:
    from collections.abc import Callable


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')


def _reach(root: Path, entry_point: str) -> set[str]:
    reached = plugin._project_reach(root, [root / entry_point], plugin._KeyMemo())
    return {path.relative_to(root).as_posix() for path in reached}


@pytest.mark.medium
class DescribeProjectReach:
    def it_reaches_every_parent_package_of_a_dotted_import(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            {
                'pkg/__init__.py': '',
                'pkg/sub/__init__.py': '',
                'pkg/sub/mod.py': '',
                'test_x.py': 'import pkg.sub.mod\n',
            },
        )

        assert _reach(tmp_path, 'test_x.py') == {
            'test_x.py',
            'pkg/__init__.py',
            'pkg/sub/__init__.py',
            'pkg/sub/mod.py',
        }

    def it_stops_at_files_inside_a_virtual_environment_under_rootdir(self, tmp_path: Path) -> None:
        _write(tmp_path, {'env/pyvenv.cfg': '', 'env/lib/dep.py': '', 'test_x.py': 'import dep\n'})
        memo = plugin._KeyMemo(import_search_directories=(tmp_path / 'env' / 'lib',))

        reached = plugin._project_reach(tmp_path, [tmp_path / 'test_x.py'], memo)

        assert reached == {tmp_path / 'test_x.py'}

    @pytest.mark.parametrize('directory', ['site-packages', 'dist-packages', '__pycache__'])
    def it_stops_at_files_in_an_installed_or_cache_directory(self, tmp_path: Path, directory: str) -> None:
        _write(tmp_path, {f'lib/{directory}/dep.py': '', 'test_x.py': 'import dep\n'})
        memo = plugin._KeyMemo(import_search_directories=(tmp_path / 'lib' / directory,))

        reached = plugin._project_reach(tmp_path, [tmp_path / 'test_x.py'], memo)

        assert reached == {tmp_path / 'test_x.py'}

    def it_ends_an_import_cycle(self, tmp_path: Path) -> None:
        _write(tmp_path, {'a.py': 'import b\n', 'b.py': 'import a\n', 'test_x.py': 'import a\n'})

        assert _reach(tmp_path, 'test_x.py') == {'test_x.py', 'a.py', 'b.py'}

    def it_gives_every_file_of_a_cycle_what_the_cycle_imports(self, tmp_path: Path) -> None:
        _write(tmp_path, {'a.py': 'import b\n', 'b.py': 'import a\nimport c\n', 'c.py': '', 'test_x.py': 'import a\n'})
        memo = plugin._KeyMemo()
        plugin._project_reach(tmp_path, [tmp_path / 'test_x.py'], memo)

        reached_from_a = plugin._project_reach(tmp_path, [tmp_path / 'a.py'], memo)

        assert reached_from_a == {tmp_path / 'a.py', tmp_path / 'b.py', tmp_path / 'c.py'}

    def it_reads_a_file_many_keys_reach_once(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _write(tmp_path, {'pkg/__init__.py': '', 'pkg/shared.py': 'import pkg.leaf\n', 'pkg/leaf.py': ''})
        _write(tmp_path, {f'tests/test_{index}.py': 'import pkg.shared\n' for index in range(20)})
        session = plugin.GremlinSession(enabled=True, cache_enabled=True)
        session.test_node_ids = {f'tests/test_{index}.py::test_x': '' for index in range(20)}
        reads: list[Path] = []
        real_read_bytes = Path.read_bytes

        def counting_read_bytes(path: Path) -> bytes:
            reads.append(path)
            return real_read_bytes(path)

        monkeypatch.setattr(Path, 'read_bytes', counting_read_bytes)

        plugin._hash_sources_and_tests_for_cache(
            session, {str(tmp_path / 'pkg/leaf.py'): ''}, tmp_path, import_search_directories=()
        )

        assert reads.count(tmp_path / 'pkg' / 'shared.py') == 1

    def it_leaves_out_a_module_on_a_pythonpath_entry_outside_rootdir(self, tmp_path: Path) -> None:
        _write(tmp_path, {'outside/dep.py': '', 'root/test_x.py': 'import dep\n'})
        memo = plugin._KeyMemo(import_search_directories=(tmp_path / 'outside',))

        reached = plugin._project_reach(tmp_path / 'root', [tmp_path / 'root' / 'test_x.py'], memo)

        assert reached == {tmp_path / 'root' / 'test_x.py'}

    @pytest.mark.parametrize(
        'source',
        [
            pytest.param('with open(__file__):\n    import dep\n', id='a with block'),
            pytest.param('try:\n    pass\nexcept Exception:\n    import dep\n', id='an except handler'),
            pytest.param('try:\n    pass\nfinally:\n    import dep\n', id='a finally block'),
            pytest.param('match 1:\n    case 1:\n        import dep\n', id='a match case'),
            pytest.param('class Holder:\n    import dep\n', id='a class body'),
            pytest.param('async def load():\n    async with x:\n        import dep\n', id='an async with block'),
            pytest.param('for _ in ():\n    pass\nelse:\n    import dep\n', id='a loop else block'),
        ],
    )
    def it_follows_an_import_nested_in(self, tmp_path: Path, source: str) -> None:
        _write(tmp_path, {'dep.py': '', 'test_x.py': source})

        assert _reach(tmp_path, 'test_x.py') == {'test_x.py', 'dep.py'}


def _flags_a_computed_import(root: Path, source: str) -> bool:
    _write(root, {'dep.py': '', 'mod.py': source})
    memo = plugin._KeyMemo()
    plugin._project_reach(root, [root / 'mod.py'], memo)
    return root / 'mod.py' in memo.files_with_unresolved_imports


@pytest.mark.medium
class DescribeImportsTheWalkCannotName:
    @pytest.mark.parametrize(
        'source',
        [
            pytest.param('import importlib\nimportlib.import_module("dep")\n', id='importlib.import_module'),
            pytest.param('from importlib import import_module\nimport_module("dep")\n', id='a bare import_module'),
            pytest.param('__import__("dep")\n', id='__import__'),
            pytest.param('import pytest\npytest.importorskip("dep")\n', id='pytest.importorskip'),
            pytest.param(
                'import pytest\npytest.importorskip("dep", minversion="1", reason="r", exc_type=ImportError)\n',
                id='pytest.importorskip with its keywords',
            ),
            pytest.param('import runpy\nrunpy.run_module("dep")\n', id='runpy.run_module'),
            pytest.param('import runpy\nrunpy.run_module("dep", run_name="__main__")\n', id='run_module with keywords'),
        ],
    )
    def it_follows_a_module_named_by_a_string_literal(self, tmp_path: Path, source: str) -> None:
        _write(tmp_path, {'dep.py': '', 'mod.py': source})

        assert _reach(tmp_path, 'mod.py') == {'mod.py', 'dep.py'}

    @pytest.mark.parametrize(
        'source',
        [
            pytest.param('import importlib\nname = "dep"\nimportlib.import_module(name)\n', id='a computed name'),
            pytest.param('name = "dep"\n__import__(name)\n', id='__import__ with a computed name'),
            pytest.param('import importlib\nimportlib.import_module(".dep", "pkg")\n', id='a relative name'),
            pytest.param('import importlib\nload = importlib.import_module\n', id='the function passed around'),
            pytest.param('import importlib\nload = getattr(importlib, "import_module")\n', id='a getattr lookup'),
            pytest.param(
                'from importlib import import_module as load\nload("dep")\n', id='import_module under another name'
            ),
            pytest.param('def broken(:\n', id='a file that does not parse'),
            pytest.param('__import__("dep", globals(), locals(), ["b"])\n', id='__import__ with a fromlist'),
            pytest.param('__import__("dep", None, None, [], 1)\n', id='__import__ with a level'),
            pytest.param('__import__("dep", fromlist=["b"])\n', id='__import__ with a keyword'),
            pytest.param('import pytest\nname = "dep"\npytest.importorskip(name)\n', id='importorskip a computed name'),
            pytest.param('import runpy\nname = "dep"\nrunpy.run_module(name)\n', id='run_module a computed name'),
        ],
    )
    def it_records_a_file_whose_imports_it_cannot_name(self, tmp_path: Path, source: str) -> None:
        assert _flags_a_computed_import(tmp_path, source)

    @pytest.mark.parametrize(
        'source',
        [
            pytest.param('import dep\n', id='a plain import'),
            pytest.param('import importlib\nimportlib.import_module("dep")\n', id='a literal name'),
            pytest.param('import importlib\nimportlib.import_module("dep", "pkg")\n', id='a literal name and package'),
        ],
    )
    def it_does_not_record_a_file_whose_imports_it_names(self, tmp_path: Path, source: str) -> None:
        assert not _flags_a_computed_import(tmp_path, source)

    def it_widens_the_key_of_a_target_whose_only_import_is_computed(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            {
                'pkg/__init__.py': '',
                'pkg/a.py': 'import importlib\nNAME = "pkg.b"\nimportlib.import_module(NAME)\n',
                'pkg/b.py': 'X = 1\n',
                'tests/test_a.py': 'import pkg.a\nimport pkg.b\n',
            },
        )
        before = _keys_with_record(tmp_path, {})
        _write(tmp_path, {'pkg/b.py': 'X = 2\n'})

        assert _keys_with_record(tmp_path, {})[0] != before[0]

    def it_widens_a_key_that_reaches_a_computed_import_to_the_run_s_static_reach(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            {
                'pkg/__init__.py': '',
                'pkg/dynamic.py': 'import importlib\nNAME = "pkg.other"\nimportlib.import_module(NAME)\n',
                'pkg/other.py': '',
                'tests/test_dynamic.py': 'import pkg.dynamic\n',
                'tests/test_other.py': 'import pkg.other\n',
            },
        )
        session = plugin.GremlinSession(enabled=True, cache_enabled=True)
        session.test_node_ids = {'tests/test_dynamic.py::t': '', 'tests/test_other.py::t': ''}
        plugin._hash_sources_and_tests_for_cache(session, {}, tmp_path)
        before = dict(session.test_hashes)
        _write(tmp_path, {'pkg/other.py': 'X = 1\n'})
        session.test_hashes.clear()

        plugin._hash_sources_and_tests_for_cache(session, {}, tmp_path)

        assert session.test_hashes['tests/test_dynamic.py'] != before['tests/test_dynamic.py']

    def it_widens_the_key_of_a_lone_target_to_a_project_file_nothing_reaches(self, tmp_path: Path) -> None:
        _write(tmp_path, {**_LONE_COMPUTED_IMPORT, 'lib/limits.py': 'ALLOW = False\n'})
        before = _key_of_the_lone_target(tmp_path)
        _write(tmp_path, {'lib/limits.py': 'ALLOW = True\n'})

        assert _key_of_the_lone_target(tmp_path) != before

    def it_widens_the_key_of_a_lone_test_file_to_a_project_file_nothing_reaches(self, tmp_path: Path) -> None:
        test_source = 'import importlib\nNAME = "lib.limits"\nimportlib.import_module(NAME)\n'
        _write(tmp_path, {'test_x.py': test_source, 'lib/limits.py': 'ALLOW = False\n'})
        before = _hash_of_the_lone_test_file(tmp_path)
        _write(tmp_path, {'lib/limits.py': 'ALLOW = True\n'})

        assert _hash_of_the_lone_test_file(tmp_path) != before

    def it_notes_a_windows_junction_like_a_link(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        _write(tmp_path, {**_LONE_COMPUTED_IMPORT, 'lib/current/limits.py': 'ALLOW = False\n'})
        before = _key_of_the_lone_target(tmp_path)
        monkeypatch.setattr(plugin, '_is_junction', lambda directory: directory.endswith('current'))

        assert _key_of_the_lone_target(tmp_path) != before


def _hash_of_the_lone_test_file(root: Path) -> str:
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'test_x.py::t': ''}
    plugin._hash_sources_and_tests_for_cache(session, {}, root)
    return session.test_hashes['test_x.py']


_LONE_COMPUTED_IMPORT = {'calc.py': 'import importlib\nNAME = "lib.limits"\nimportlib.import_module(NAME)\n'}


def _key_of_the_lone_target(root: Path) -> str:
    target = root / 'calc.py'
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    plugin._hash_sources_and_tests_for_cache(session, {str(target): target.read_text(encoding='utf-8')}, root)
    return session.source_hashes[str(target)]


def _test_hash(root: Path) -> str:
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_x.py::t': ''}
    plugin._hash_sources_and_tests_for_cache(session, {}, root)
    return session.test_hashes['tests/test_x.py']


def _key_of_a(root: Path) -> str:
    targets = {str(root / 'pkg' / name): (root / 'pkg' / name).read_text(encoding='utf-8') for name in ('a.py', 'b.py')}
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_a.py::t': ''}
    plugin._hash_sources_and_tests_for_cache(session, targets, root)
    return session.source_hashes[str(root / 'pkg' / 'a.py')]


def _key_of_a_after_editing_b(root: Path, files: dict[str, str]) -> tuple[str, str]:
    _write(root, {'pkg/__init__.py': '', 'pkg/a.py': 'A = 1\n', 'pkg/b.py': 'B = 1\n', **files})
    before = _key_of_a(root)
    _write(root, {'pkg/b.py': 'B = 2\n'})
    return before, _key_of_a(root)


_PLUGIN_PROJECT = {
    'pkg/__init__.py': '',
    'pkg/a.py': 'def over(x, limit):\n    return x > limit\n',
    'tools/__init__.py': '',
    'tools/limits.py': 'LIMIT = 30\n',
    'tools/fixtures.py': 'from tools import limits\n',
    'tests/test_a.py': 'from pkg.a import over\n',
    'tests/test_b.py': 'from tools import limits\n',
}


def _key_with_plugins(
    root: Path, plugin_modules: tuple[str, ...], import_search_directories: tuple[Path, ...] = ()
) -> str:
    target = root / 'pkg' / 'a.py'
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_a.py::t': '', 'tests/test_b.py::t': ''}
    plugin._hash_sources_and_tests_for_cache(
        session,
        {str(target): target.read_text(encoding='utf-8')},
        root,
        import_search_directories=import_search_directories,
        plugin_modules=plugin_modules,
    )
    return session.source_hashes[str(target)]


@pytest.mark.medium
class DescribeAProjectPluginThePluginManagerLoads:
    def it_changes_every_key_when_a_module_the_plugin_imports_changes(self, tmp_path: Path) -> None:
        _write(tmp_path, _PLUGIN_PROJECT)
        before = _key_with_plugins(tmp_path, ('tools.fixtures',))
        _write(tmp_path, {'tools/limits.py': 'LIMIT = 20\n'})

        assert _key_with_plugins(tmp_path, ('tools.fixtures',)) != before

    def it_keeps_the_key_when_the_plugin_is_not_loaded(self, tmp_path: Path) -> None:
        _write(tmp_path, _PLUGIN_PROJECT)
        before = _key_with_plugins(tmp_path, ())
        _write(tmp_path, {'tools/limits.py': 'LIMIT = 20\n'})

        assert _key_with_plugins(tmp_path, ()) == before

    def it_keeps_the_key_when_a_plugin_installed_in_a_virtual_environment_under_the_rootdir_changes(
        self, tmp_path: Path
    ) -> None:
        site_packages = tmp_path / '.venv' / 'lib' / 'site-packages'
        _write(tmp_path, {**_PLUGIN_PROJECT, '.venv/pyvenv.cfg': '', '.venv/lib/site-packages/vplug.py': 'A = 1\n'})
        before = _key_with_plugins(tmp_path, ('vplug',), (site_packages,))
        _write(tmp_path, {'.venv/lib/site-packages/vplug.py': 'A = 2\n'})

        assert _key_with_plugins(tmp_path, ('vplug',), (site_packages,)) == before


def _keys_with_record(
    root: Path, record: dict[str, frozenset[Path]], digests: dict[Path, str] | None = None
) -> tuple[str, str]:
    """Return the key parts of the gremlins in ``pkg/a.py`` covered by ``tests/test_a.py``: source, then test."""
    target = root / 'pkg' / 'a.py'
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_a.py::t': ''}
    plugin._hash_sources_and_tests_for_cache(
        session,
        {str(target): target.read_text(encoding='utf-8')},
        root,
        recorded_modules=record,
        recorded_digests=digests,
    )
    return session.source_hashes[str(target)], session.test_hashes['tests/test_a.py']


def _keys_with_record_and_finders(root: Path, finders: tuple[object, ...]) -> tuple[str, str]:
    target = root / 'pkg' / 'a.py'
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_a.py::t': ''}
    plugin._hash_sources_and_tests_for_cache(
        session, {str(target): target.read_text(encoding='utf-8')}, root, recorded_modules={}, import_finders=finders
    )
    return session.source_hashes[str(target)], session.test_hashes['tests/test_a.py']


def _keys_with_limits_loaded_from(root: Path, where: Path, digest: str) -> tuple[str, str]:
    _write(root, _SYS_PATH_PROJECT)
    limits = where / 'limits.py'
    return _keys_with_record(root, {'limits': frozenset({limits})}, {limits: digest})


_BRANCH_IMPORT_OF_A_PACKAGE_MODULE = {
    'pkg/__init__.py': '',
    'pkg/a.py': 'def over(x):\n    if x > 100:\n        from tools.limits import flag\n    return False\n',
    'scripts/tools/__init__.py': '',
    'scripts/tools/limits.py': 'def flag():\n    return False\n',
}
_TEST_ADDING_SCRIPTS = 'import sys\n\nsys.path.insert(0, "scripts")\n\nfrom pkg.a import over\n'


def _key_after_editing(root: Path, test_source: str, edit: str) -> tuple[tuple[str, str], tuple[str, str]]:
    _write(root, {**_BRANCH_IMPORT_OF_A_PACKAGE_MODULE, 'tests/test_a.py': test_source})
    before = _keys_with_record(root, {})
    _write(root, {edit: '# edited\n'})
    return before, _keys_with_record(root, {})


@pytest.mark.medium
class DescribeAnImportAPathChangeCanRedirect:
    @pytest.mark.parametrize(
        'edit',
        [
            pytest.param('scripts/tools/limits.py', id='the module'),
            pytest.param('scripts/tools/__init__.py', id='its parent package'),
        ],
    )
    def it_changes_the_key_when_a_file_the_import_could_load_changes(self, tmp_path: Path, edit: str) -> None:
        before, after = _key_after_editing(tmp_path, _TEST_ADDING_SCRIPTS, edit)

        assert before[0] != after[0]

    def it_keeps_the_keys_when_no_reached_file_changes_the_import_path(self, tmp_path: Path) -> None:
        before, after = _key_after_editing(tmp_path, 'from pkg.a import over\n', 'scripts/tools/limits.py')

        assert before == after

    def it_changes_the_key_when_a_file_only_the_redirected_module_imports_changes(self, tmp_path: Path) -> None:
        _write(tmp_path, {'vendor/extra.py': ''})
        _write(tmp_path, {**_BRANCH_IMPORT_OF_A_PACKAGE_MODULE, 'tests/test_a.py': _TEST_ADDING_SCRIPTS})
        _write(tmp_path, {'scripts/tools/limits.py': 'from extra import flag\n'})
        before = _keys_with_record(tmp_path, {})
        _write(tmp_path, {'vendor/extra.py': '# edited\n'})

        assert _keys_with_record(tmp_path, {})[0] != before[0]

    def it_keeps_the_keys_when_a_file_of_the_same_name_in_another_package_changes(self, tmp_path: Path) -> None:
        _write(tmp_path, {'other/limits.py': ''})

        before, after = _key_after_editing(tmp_path, _TEST_ADDING_SCRIPTS, 'other/limits.py')

        assert before == after


_STAR_IMPORT_PROJECT = {
    'pkg/__init__.py': '',
    'pkg/a.py': 'def f(v):\n    if v > 1:\n        from pkg import bridge\n        return bridge.x.L\n    return 0\n',
    'tests/test_a.py': 'import sys\n\nsys.path.insert(0, "alt")\n\nfrom pkg.a import f\n',
    'helpers/__init__.py': '__all__ = ["x"]\n',
    'helpers/x.py': 'L = 1\n',
    'alt/helpers/__init__.py': '__all__ = ["x"]\n',
    'alt/helpers/x.py': 'L = 1\n',
}


@pytest.mark.medium
class DescribeASubmoduleAStarImportLoads:
    @pytest.mark.parametrize(
        'bridge',
        [
            pytest.param('from helpers import *\n', id='named by __all__'),
            pytest.param('from helpers import x\n', id='named explicitly'),
        ],
    )
    def it_changes_the_key_when_the_copy_an_import_path_change_can_load_changes(
        self, tmp_path: Path, bridge: str
    ) -> None:
        _write(tmp_path, {**_STAR_IMPORT_PROJECT, 'pkg/bridge.py': bridge})
        before = _keys_with_record(tmp_path, {})
        _write(tmp_path, {'alt/helpers/x.py': 'L = 22\n'})

        assert _keys_with_record(tmp_path, {}) != before


_TWO_IMPORTERS_OF_ONE_NAME = {
    'pkg/__init__.py': '',
    'b/__init__.py': '',
    'b/user.py': 'from helpers import later\n',
    'tests/test_a.py': _TEST_ADDING_SCRIPTS,
    'tests/test_b.py': 'from b import user\n',
}


def _key_of_a_after_editing_b_helpers(root: Path, files: dict[str, str]) -> tuple[tuple[str, str], tuple[str, str]]:
    _write(root, {**_TWO_IMPORTERS_OF_ONE_NAME, **files})
    before = _keys_with_record(root, {})
    _write(root, {'b/helpers.py': '# edited\n'})
    return before, _keys_with_record(root, {})


_SELECTIVE_PROJECT = {
    'pkg/__init__.py': '',
    'pkg/a.py': 'A = 1\n',
    'pkg/b.py': 'B = 1\n',
    'tests/conftest.py': 'import sys\n\nsys.path.insert(0, "scripts")\n',
    'tests/test_a.py': 'from pkg.a import A\n',
    'tests/test_b.py': 'from pkg.b import B\n',
}


@pytest.mark.medium
class DescribeANameSeveralImportersResolve:
    @pytest.mark.parametrize(
        'files',
        [
            pytest.param(
                {
                    'pkg/a.py': 'def over(x):\n    if x > 100:\n        from helpers import later\n    return False\n',
                    'pkg/helpers.py': 'later = 1\n',
                    'b/helpers.py': 'later = 1\n',
                },
                id='to different files',
            ),
            pytest.param(
                {
                    'pkg/a.py': 'def over(x):\n    if x > 100:\n        from helpers import later\n    return False\n',
                    'b/helpers.py': 'later = 1\n',
                },
                id='to a file and to nothing',
            ),
        ],
    )
    def it_changes_the_key_when_a_file_another_importer_resolved_changes(
        self, tmp_path: Path, files: dict[str, str]
    ) -> None:
        before, after = _key_of_a_after_editing_b_helpers(tmp_path, files)

        assert before[0] != after[0]

    def it_keeps_the_keys_of_gremlins_that_do_not_reach_a_module_every_importer_resolves_alike(
        self, tmp_path: Path
    ) -> None:
        _write(tmp_path, _SELECTIVE_PROJECT)
        before = _keys_with_record(tmp_path, {})
        _write(tmp_path, {'pkg/b.py': 'B = 2\n'})

        assert _keys_with_record(tmp_path, {}) == before


@pytest.mark.medium
class DescribeALoadedModuleOutsideTheRootdir:
    def it_keeps_the_keys_when_the_same_content_is_loaded_from_another_directory(self, tmp_path: Path) -> None:
        _write(
            tmp_path, {'run1/limits.py': 'from consts import LIMIT\n', 'run2/limits.py': 'from consts import LIMIT\n'}
        )

        assert _keys_with_limits_loaded_from(tmp_path / 'root', tmp_path / 'run1', 'd1') == (
            _keys_with_limits_loaded_from(tmp_path / 'root', tmp_path / 'run2', 'd1')
        )

    def it_changes_the_test_key_when_the_recorded_content_changes(self, tmp_path: Path) -> None:
        _write(tmp_path, {'run1/limits.py': 'LIMIT = 30\n'})

        assert (
            _keys_with_limits_loaded_from(tmp_path / 'root', tmp_path / 'run1', 'd1')[1]
            != (_keys_with_limits_loaded_from(tmp_path / 'root', tmp_path / 'run1', 'd2')[1])
        )

    def it_keeps_the_keys_when_a_file_gone_before_the_record_moves(self, tmp_path: Path) -> None:
        assert _keys_with_limits_loaded_from(tmp_path / 'root', tmp_path / 'run1', 'missing') == (
            _keys_with_limits_loaded_from(tmp_path / 'root', tmp_path / 'run2', 'missing')
        )

    def it_keys_a_file_the_walk_reaches_from_a_loaded_module_by_name_and_content(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            {
                'run1/limits.py': 'from consts import LIMIT\n',
                'run1/consts.py': 'LIMIT = 30\n',
                'run2/limits.py': 'from consts import LIMIT\n',
                'run2/consts.py': 'LIMIT = 30\n',
            },
        )
        root = tmp_path / 'root'

        def keys(where: Path) -> tuple[str, str]:
            _write(root, _SYS_PATH_PROJECT)
            record = {'limits': frozenset({where / 'limits.py'}), 'consts': frozenset({where / 'consts.py'})}
            return _keys_with_record(root, record, {where / 'limits.py': 'd1'})

        assert keys(tmp_path / 'run1') == keys(tmp_path / 'run2')


_SYS_PATH_PROJECT = {
    'pkg/__init__.py': '',
    'pkg/a.py': 'def over(x, limit):\n    return x > limit\n',
    'tests/test_a.py': 'from pkg.a import over\nfrom limits import LIMIT\n',
}


@pytest.mark.medium
class DescribeAModuleThePreScanLoaded:
    def it_changes_the_key_of_a_test_that_imports_it_by_a_name_the_walk_cannot_place(self, tmp_path: Path) -> None:
        _write(tmp_path, {**_SYS_PATH_PROJECT, 'scripts/limits.py': 'LIMIT = 30\n'})
        record = {'limits': frozenset({tmp_path / 'scripts' / 'limits.py'})}
        before = _keys_with_record(tmp_path, record)
        _write(tmp_path, {'scripts/limits.py': 'LIMIT = 20\n'})

        assert _keys_with_record(tmp_path, record)[1] != before[1]

    def it_follows_the_imports_of_a_loaded_module_outside_the_rootdir(self, tmp_path: Path) -> None:
        root = tmp_path / 'project'
        _write(root, _SYS_PATH_PROJECT)
        _write(tmp_path, {'libs/limits.py': 'from consts import LIMIT\n', 'libs/consts.py': 'LIMIT = 30\n'})
        record = {
            'limits': frozenset({tmp_path / 'libs' / 'limits.py'}),
            'consts': frozenset({tmp_path / 'libs' / 'consts.py'}),
        }
        before = _keys_with_record(root, record)
        _write(tmp_path, {'libs/consts.py': 'LIMIT = 20\n'})

        assert _keys_with_record(root, record)[1] != before[1]

    def it_follows_every_file_one_name_was_loaded_from(self, tmp_path: Path) -> None:
        _write(tmp_path, {**_SYS_PATH_PROJECT, 'one/limits.py': 'LIMIT = 30\n', 'two/limits.py': 'LIMIT = 30\n'})
        record = {'limits': frozenset({tmp_path / 'one' / 'limits.py', tmp_path / 'two' / 'limits.py'})}
        before = _keys_with_record(tmp_path, record)
        _write(tmp_path, {'two/limits.py': 'LIMIT = 20\n'})

        assert _keys_with_record(tmp_path, record)[1] != before[1]

    def it_puts_a_loaded_module_no_walk_names_and_its_reach_in_every_key(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            {
                **_SYS_PATH_PROJECT,
                'tests/test_a.py': 'from pkg.a import over\n',
                'hidden/entry.py': 'import helper\n',
                'hidden/helper.py': 'LIMIT = 30\n',
            },
        )
        record = {'entry_1302': frozenset({tmp_path / 'hidden' / 'entry.py'})}
        before = _keys_with_record(tmp_path, record)
        _write(tmp_path, {'hidden/helper.py': 'LIMIT = 20\n'})

        assert _keys_with_record(tmp_path, record)[0] != before[0]

    def it_puts_a_loaded_module_no_walk_names_in_a_key_a_computed_import_widens(self, tmp_path: Path) -> None:
        _write(
            tmp_path,
            {
                'pkg/__init__.py': '',
                'pkg/a.py': 'import importlib\nNAME = "entry_1302"\nimportlib.import_module(NAME)\n',
                'tests/test_a.py': 'import pkg.a\n',
                'hidden/entry.py': 'LIMIT = 30\n',
            },
        )
        record = {'entry_1302': frozenset({tmp_path / 'hidden' / 'entry.py'})}
        before = _keys_with_record(tmp_path, record)
        _write(tmp_path, {'hidden/entry.py': 'LIMIT = 20\n'})

        assert _keys_with_record(tmp_path, record)[0] != before[0]

    def it_keeps_the_keys_when_a_loaded_module_nothing_reaches_is_unchanged(self, tmp_path: Path) -> None:
        _write(tmp_path, {**_SYS_PATH_PROJECT, 'scripts/limits.py': 'LIMIT = 30\n', 'other.py': ''})
        record = {'limits': frozenset({tmp_path / 'scripts' / 'limits.py'})}
        before = _keys_with_record(tmp_path, record)
        _write(tmp_path, {'other.py': 'X = 1\n'})

        assert _keys_with_record(tmp_path, record) == before


@pytest.mark.medium
class DescribeTheRecordedPaths:
    def it_spells_a_file_under_a_symlinked_rootdir_through_the_rootdir(self, tmp_path: Path) -> None:
        _write(tmp_path, {'real/scripts/limits.py': ''})
        rootdir = tmp_path / 'link'
        rootdir.symlink_to(tmp_path / 'real')
        recorded = {'limits': frozenset({(str(tmp_path / 'real' / 'scripts' / 'limits.py'), 'd1')})}

        files_by_name, digests = plugin._recorded_paths(rootdir, recorded)

        assert files_by_name == {'limits': frozenset({rootdir / 'scripts' / 'limits.py'})}
        assert digests == {rootdir / 'scripts' / 'limits.py': 'd1'}

    def it_keeps_every_digest_the_pre_scan_processes_took_of_one_file(self, tmp_path: Path) -> None:
        file = tmp_path / 'limits.py'
        recorded = {'limits': frozenset({(str(file), 'd2'), (str(file), 'd1')})}

        _files_by_name, digests = plugin._recorded_paths(tmp_path, recorded)

        assert list(digests.values()) == ['d1+d2']


def _hashes_without_a_record(root: Path, files: dict[str, str]) -> tuple[set[str], set[str]]:
    """Hash ``pkg/a.py`` against ``tests/test_a.py`` with no pre-scan record; return the hashed sources and tests."""
    _write(root, {'pkg/__init__.py': '', 'pkg/a.py': 'X = 1\n', 'tests/test_a.py': 'import pkg.a\n', **files})
    target = root / 'pkg' / 'a.py'
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_a.py::t': '', 'tests/test_other.py::t': '', 'tests/sub/test_a.py::t': ''}
    plugin._hash_sources_and_tests_for_cache(session, {str(target): target.read_text(encoding='utf-8')}, root)
    return {Path(file).name for file in session.source_hashes}, set(session.test_hashes)


_IMPORT_PATH_EDITS = [
    pytest.param('import sys\nsys.path.insert(0, "scripts")\n', id='sys.path.insert'),
    pytest.param('import sys\nsys.path[:0] = ["scripts"]\n', id='a slice assignment to sys.path'),
    pytest.param('import sys as s\ns.path.append("scripts")\n', id='an alias of sys'),
    pytest.param(
        'import sys\nsys.p\N{FULLWIDTH LATIN SMALL LETTER A}th.append("scripts")\n',
        id='an identifier Python normalizes',
    ),
    pytest.param('from sys import path\npath.append("scripts")\n', id='path imported from sys'),
    pytest.param('import site\nsite.addsitedir("scripts")\n', id='site.addsitedir'),
    pytest.param('from site import addsitedir\naddsitedir("scripts")\n', id='addsitedir imported from site'),
    pytest.param(
        'def test_x(monkeypatch):\n    monkeypatch.syspath_prepend("scripts")\n', id='monkeypatch.syspath_prepend'
    ),
]


@pytest.mark.medium
class DescribeARunWithoutAPreScanRecord:
    @pytest.mark.parametrize('edit', _IMPORT_PATH_EDITS)
    def it_leaves_out_a_test_file_that_changes_the_import_path(self, tmp_path: Path, edit: str) -> None:
        _sources, tests = _hashes_without_a_record(
            tmp_path, {'tests/test_a.py': f'{edit}import pkg.a\n', 'tests/test_other.py': 'import pkg\n'}
        )

        assert tests == {'tests/test_other.py'}

    def it_leaves_out_a_test_file_whose_conftest_changes_the_import_path(self, tmp_path: Path) -> None:
        _sources, tests = _hashes_without_a_record(
            tmp_path, {'tests/sub/conftest.py': _IMPORT_PATH_EDIT, 'tests/sub/test_a.py': 'import pkg.a\n'}
        )

        assert tests == {'tests/test_a.py'}

    def it_leaves_out_a_target_that_reaches_a_file_changing_the_import_path(self, tmp_path: Path) -> None:
        sources, _tests = _hashes_without_a_record(
            tmp_path, {'pkg/a.py': 'from pkg import paths\n', 'pkg/paths.py': _IMPORT_PATH_EDIT}
        )

        assert sources == set()

    def it_leaves_out_a_test_file_with_a_computed_import_when_another_test_changes_the_import_path(
        self, tmp_path: Path
    ) -> None:
        computed = 'import importlib\nNAME = "pkg.a"\nimportlib.import_module(NAME)\n'

        _sources, tests = _hashes_without_a_record(
            tmp_path, {'tests/test_a.py': computed, 'tests/test_other.py': _IMPORT_PATH_EDIT}
        )

        assert tests == set()

    @pytest.mark.parametrize(
        'source',
        [
            pytest.param('import os\nos.path.join("a")\n', id='os.path'),
            pytest.param('from os import path\npath.join("a")\n', id='path imported from os'),
        ],
    )
    def it_hashes_a_project_that_leaves_the_import_path_alone(self, tmp_path: Path, source: str) -> None:
        assert _hashes_without_a_record(tmp_path, {'tests/test_other.py': source}) == (
            {'a.py'},
            {'tests/test_a.py', 'tests/test_other.py'},
        )


_IMPORT_PATH_EDIT = 'import sys\nsys.path.insert(0, "scripts")\n'


class _AgePlugin:
    pass


_AgePlugin.__module__ = 'agelimits.impl'


def _config_with_entry_points(entry_points: list[tuple[str, str, object]], loaded: list[str]) -> MagicMock:
    """Return a config whose plugin manager loaded the named ``pytest11`` entry points of one distribution."""
    distribution = types.SimpleNamespace(
        entry_points=[importlib.metadata.EntryPoint(name, value, 'pytest11') for name, value, _ in entry_points]
    )
    plugins = {name: plugin_object for name, _, plugin_object in entry_points if name in loaded}
    names = {id(plugin_object): name for name, plugin_object in plugins.items()}
    config = MagicMock(spec=pytest.Config)
    config.pluginmanager = create_autospec(pytest.PytestPluginManager, instance=True)
    config.pluginmanager.list_plugin_distinfo.return_value = [
        (plugin_object, distribution) for plugin_object in plugins.values()
    ]
    config.pluginmanager.get_name.side_effect = lambda plugin_object: names[id(plugin_object)]
    return config


@pytest.mark.small
class DescribeThePluginManagerModuleNames:
    @pytest.mark.parametrize(
        ('option_plugins', 'environment', 'expected'),
        [
            pytest.param(['tools.fixtures'], {}, ('tools.fixtures',), id='a -p name'),
            pytest.param(['no:cacheprovider', 'x'], {}, ('x',), id='a no: name is a block, not a module'),
            pytest.param(None, {'PYTEST_PLUGINS': 'a.b, c'}, ('a.b', 'c'), id='PYTEST_PLUGINS'),
            pytest.param(['a'], {'PYTEST_PLUGINS': 'a,,'}, ('a',), id='each name once'),
        ],
    )
    def it_returns_the_modules_it_imports_by_name(
        self, option_plugins: list[str] | None, environment: dict[str, str], expected: tuple[str, ...]
    ) -> None:
        assert plugin._plugin_manager_module_names(option_plugins, environment) == expected

    @pytest.mark.parametrize(
        ('value', 'loaded'),
        [
            pytest.param('agelimits.plugin', types.ModuleType('agelimits.plugin'), id='a module'),
            pytest.param('agelimits.plugin:AgePlugin', _AgePlugin, id='a class from another module'),
            pytest.param('agelimits.plugin:PLUGIN', _AgePlugin(), id='an instance of a class from another module'),
        ],
    )
    def it_returns_the_module_each_loaded_entry_point_names(self, value: str, loaded: object) -> None:
        config = _config_with_entry_points([('agelimits', value, loaded)], loaded=['agelimits'])

        assert plugin._entry_point_plugin_modules(config) == ['agelimits.plugin']

    def it_returns_only_the_entry_points_pytest_loaded_from_a_distribution(self) -> None:
        config = _config_with_entry_points(
            [('first', 'twoplugins.first', object()), ('second', 'twoplugins.second', object())], loaded=['second']
        )

        assert plugin._entry_point_plugin_modules(config) == ['twoplugins.second']

    def it_leaves_out_the_entry_points_of_pytest_gremlins_itself(self) -> None:
        config = _config_with_entry_points(
            [('gremlins', 'pytest_gremlins.plugin', types.ModuleType('pytest_gremlins.plugin'))], loaded=['gremlins']
        )

        assert plugin._entry_point_plugin_modules(config) == []


@pytest.mark.medium
class DescribeATestRootTheRunLeftOut:
    def it_counts_a_target_its_test_files_import_as_reached(self, tmp_path: Path) -> None:
        before, after = _key_of_a_after_editing_b(
            tmp_path, {'tests/test_a.py': 'import pkg.a\n', 'itests/test_b.py': 'import pkg.b\n'}
        )

        assert before == after

    @pytest.mark.parametrize(
        'files',
        [
            pytest.param({'venv/pyvenv.cfg': '', 'venv/test_b.py': 'import pkg.b\n'}, id='a virtual environment'),
            pytest.param({'.tox/test_b.py': 'import pkg.b\n'}, id='a hidden directory'),
            pytest.param({'itests/node_modules/test_b.py': 'import pkg.b\n'}, id='a nested node_modules'),
            pytest.param({'itests/env/pyvenv.cfg': '', 'itests/env/test_b.py': 'import pkg.b\n'}, id='a nested venv'),
        ],
    )
    def it_does_not_count_a_test_file_in_a_skipped_directory(self, tmp_path: Path, files: dict[str, str]) -> None:
        before, after = _key_of_a_after_editing_b(tmp_path, {'tests/test_a.py': 'import pkg.a\n', **files})

        assert before != after


@pytest.mark.medium
class DescribeAReachedFileThatMoves:
    @pytest.mark.parametrize(
        'move',
        [
            pytest.param(lambda root: (root / 'pkg' / 'b.py').unlink(), id='deleting it'),
            pytest.param(lambda root: (root / 'pkg' / 'b.py').rename(root / 'pkg' / 'c.py'), id='renaming it'),
        ],
    )
    def it_changes_the_key_of_a_test_that_imports_it(self, tmp_path: Path, move: Callable[[Path], object]) -> None:
        _write(tmp_path, {'pkg/__init__.py': '', 'pkg/b.py': 'X = 1\n', 'tests/test_x.py': 'from pkg import b\n'})
        before = _test_hash(tmp_path)
        move(tmp_path)

        assert _test_hash(tmp_path) != before

    def it_changes_the_key_when_two_files_of_one_name_swap_contents(self, tmp_path: Path) -> None:
        _write(tmp_path, {'one/limits.py': 'X = 1\n', 'two/limits.py': 'X = 2\n'})
        _write(tmp_path, {'tests/test_x.py': 'import one.limits\nimport two.limits\n'})
        before = _test_hash(tmp_path)
        _write(tmp_path, {'one/limits.py': 'X = 2\n', 'two/limits.py': 'X = 1\n'})

        assert _test_hash(tmp_path) != before

    def it_reaches_every_file_an_import_could_name(self, tmp_path: Path) -> None:
        _write(tmp_path, {'dep.py': '', 'tests/dep.py': '', 'tests/test_x.py': 'import dep\n'})

        assert _reach(tmp_path, 'tests/test_x.py') == {'tests/test_x.py', 'tests/dep.py', 'dep.py'}


@pytest.mark.medium
class DescribeATargetOutsideTheRootdir:
    def it_changes_the_key_of_the_other_targets_when_it_changes(self, tmp_path: Path) -> None:
        root = tmp_path / 'root'
        inside, outside = root / 'a.py', tmp_path / 'outside.py'
        _write(tmp_path, {'root/a.py': '', 'outside.py': 'X = 1\n', 'root/tests/test_x.py': 'import a\n'})

        def key_of_the_inside_target() -> str:
            session = plugin.GremlinSession(enabled=True, cache_enabled=True)
            session.test_node_ids = {'tests/test_x.py::t': ''}
            targets = {str(path): path.read_text(encoding='utf-8') for path in (inside, outside)}
            plugin._hash_sources_and_tests_for_cache(session, targets, root)
            return session.source_hashes[str(inside)]

        before = key_of_the_inside_target()
        _write(tmp_path, {'outside.py': 'X = 2\n'})

        assert key_of_the_inside_target() != before


@pytest.mark.small
class DescribeTheSweepsOfARootdir:
    def it_never_descends_from_the_filesystem_root(self, tmp_path: Path) -> None:
        filesystem_root = Path(tmp_path.anchor)

        assert plugin._sweeps_of_rootdir(filesystem_root, plugin._KeyMemo()) == [(filesystem_root, False)]


def _hashed(root: Path, *test_files: str) -> tuple[set[str], set[str]]:
    """Hash ``calc.py`` and the test files; return the names of the targets and test files that got a key."""
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {f'{test_file}::t': '' for test_file in test_files}
    target = root / 'calc.py'
    sources = {str(target): target.read_text(encoding='utf-8')}
    plugin._hash_sources_and_tests_for_cache(session, sources, root)
    return {Path(file).name for file in session.source_hashes}, set(session.test_hashes)


@pytest.mark.medium
class DescribeAScanThatMissesADirectory:
    @pytest.mark.parametrize('missed', ['lib/deep', 'lib', '.'])
    def it_leaves_out_a_target_with_a_computed_import(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, missed: str
    ) -> None:
        _write(tmp_path, {**_LONE_COMPUTED_IMPORT, 'lib/deep/limits.py': 'ALLOW = False\n'})
        refuse_to_list(monkeypatch, tmp_path / missed)

        assert _hashed(tmp_path) == (set(), set())

    def it_keeps_the_key_of_a_target_whose_imports_are_all_named(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(tmp_path, {'calc.py': 'X = 1\n', 'lib/deep/limits.py': 'ALLOW = False\n'})
        refuse_to_list(monkeypatch, tmp_path / 'lib/deep')

        assert _hashed(tmp_path) == ({'calc.py'}, set())

    def it_leaves_out_only_the_test_files_whose_test_root_holds_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tests = {'unit/test_a.py': 'import calc\n', 'system/test_b.py': 'import calc\n', 'unit/helpers/h.py': ''}
        _write(tmp_path, {'calc.py': 'X = 1\n', **tests})
        refuse_to_list(monkeypatch, tmp_path / 'unit/helpers')

        assert _hashed(tmp_path, 'unit/test_a.py', 'system/test_b.py') == ({'calc.py'}, {'system/test_b.py'})

    def it_leaves_out_a_target_with_a_computed_import_below_the_filesystem_root(self, tmp_path: Path) -> None:
        _write(tmp_path, _LONE_COMPUTED_IMPORT)
        target = tmp_path / 'calc.py'
        session = plugin.GremlinSession(enabled=True, cache_enabled=True)

        sources = {str(target): target.read_text(encoding='utf-8')}
        plugin._hash_sources_and_tests_for_cache(session, sources, Path(tmp_path.anchor))

        assert session.source_hashes == {}

    def it_still_reaches_the_package_a_plain_import_names(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write(tmp_path, {'calc.py': 'from lib import ALLOW\n', 'lib/__init__.py': 'ALLOW = False\n'})
        refuse_to_list(monkeypatch, tmp_path / 'lib')

        assert _reach(tmp_path, 'calc.py') == {'calc.py', 'lib/__init__.py'}

    def it_names_the_first_five_directories_in_the_notice(
        self, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        missed = {tmp_path / f'd{number}': 'Permission denied' for number in range(7)}

        plugin._report_directories_the_scans_missed(tmp_path, missed)

        output = capsys.readouterr()
        assert 'd4: Permission denied; and 2 more)' in output.out + output.err

    def it_does_not_take_a_link_into_a_hidden_test_root_as_covered(self, tmp_path: Path) -> None:
        _write(tmp_path, {**_LONE_COMPUTED_IMPORT, '.tests/test_a.py': '', '.tests/blue/test_limits.py': 'ALLOW = 1\n'})
        (tmp_path / 'lib').mkdir()
        (tmp_path / 'lib/current').symlink_to('../.tests/blue', target_is_directory=True)

        assert _hashed(tmp_path, '.tests/test_a.py') == (set(), {'.tests/test_a.py'})


@pytest.mark.small
class DescribeCountingThePreScanProcesses:
    @pytest.mark.parametrize(
        ('workers', 'expected'),
        [
            pytest.param(1, 1, id='a serial pre-scan'),
            pytest.param(2, 2, id='a worker per test file'),
            pytest.param(4, 2, id='more workers than test files'),
        ],
    )
    def it_counts_one_record_per_process_that_runs(self, workers: int, expected: int) -> None:
        assert plugin._prescan_process_count(['a.py::t1', 'a.py::t2', 'b.py::t1'], workers) == expected


class _MappingFinder:
    """A finder like a setuptools editable install's: it maps one top-level name to a directory."""

    def __init__(self, name: str, directory: Path) -> None:
        self._name = name
        self._directory = directory

    def find_spec(self, fullname: str, *_: object) -> ModuleSpec | None:
        return PathFinder.find_spec(fullname, [str(self._directory)]) if fullname == self._name else None


class _RenamingFinder:
    """A finder like setuptools' editable one under ``package-dir``: the package directory has another name."""

    def __init__(self, name: str, package_dir: Path) -> None:
        self._name = name
        self._package_dir = package_dir

    def find_spec(self, fullname: str, *_: object) -> ModuleSpec | None:
        if fullname != self._name:
            return None
        init = self._package_dir / '__init__.py'
        return importlib.util.spec_from_file_location(fullname, init, submodule_search_locations=[str(init.parent)])


def _target_key(root: Path, target: str, finder: object) -> str:
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_x.py::t': ''}
    path = root / target
    plugin._hash_sources_and_tests_for_cache(
        session, {str(path): path.read_text(encoding='utf-8')}, root, import_finders=(finder,)
    )
    return session.source_hashes[str(path)]


class _DistutilsMetaFinder:
    """Stands in for setuptools' finder, which swaps distutils in and out when asked about it or pip."""

    __module__ = '_distutils_hack'

    def find_spec(self, fullname: str, *_: object) -> ModuleSpec | None:
        raise AssertionError(fullname)


def _finder_defined_in(module: str) -> object:
    return type('_Finder', (), {'__module__': module, 'find_spec': lambda *_: None})()


class _BrokenFinder:
    def find_spec(self, fullname: str, *_: object) -> ModuleSpec | None:
        raise RuntimeError(fullname)


class _ThreeArgumentFinder:
    """A finder whose ``find_spec`` takes the target too, with no defaults, as the import system calls it."""

    def __init__(self, name: str, directory: Path) -> None:
        self._name = name
        self._directory = directory

    def find_spec(self, fullname: str, _path: object, _target: object) -> ModuleSpec | None:
        return PathFinder.find_spec(fullname, [str(self._directory)]) if fullname == self._name else None


@pytest.mark.medium
class DescribeAnEditableInstallFinder:
    @pytest.mark.parametrize(
        ('files', 'name', 'test_source', 'reached'),
        [
            pytest.param(
                {'src/pkg/__init__.py': '', 'src/pkg/b.py': ''},
                'pkg',
                'from pkg import b\n',
                'src/pkg/b.py',
                id='a package',
            ),
            pytest.param({'src/b.py': ''}, 'b', 'import b\n', 'src/b.py', id='a module'),
        ],
    )
    def it_resolves_a_top_level_name_where_the_finder_places_it(
        self, tmp_path: Path, files: dict[str, str], name: str, test_source: str, reached: str
    ) -> None:
        _write(tmp_path, {**files, 'tests/test_x.py': test_source})
        memo = plugin._KeyMemo(import_finders=(_MappingFinder(name, tmp_path / 'src'),))

        found = plugin._project_reach(tmp_path, [tmp_path / 'tests' / 'test_x.py'], memo)

        assert tmp_path / reached in found

    @pytest.mark.parametrize('edited', ['lib/consts.py', 'lib/__init__.py'])
    def it_changes_a_target_s_key_when_a_module_of_a_renamed_package_directory_changes(
        self, tmp_path: Path, edited: str
    ) -> None:
        _write(
            tmp_path,
            {
                'lib/__init__.py': '',
                'lib/core.py': 'from renamed.consts import LIMIT\n',
                'lib/consts.py': 'LIMIT = 30\n',
                'tests/test_x.py': 'from renamed.core import LIMIT\n',
            },
        )
        finder = _RenamingFinder('renamed', tmp_path / 'lib')
        before = _target_key(tmp_path, 'lib/core.py', finder)
        _write(tmp_path, {edited: 'LIMIT = 20\n'})

        assert _target_key(tmp_path, 'lib/core.py', finder) != before

    def it_asks_a_finder_with_the_arguments_the_import_system_passes(self, tmp_path: Path) -> None:
        _write(tmp_path, {'src/b.py': '', 'tests/test_x.py': 'import b\n'})
        memo = plugin._KeyMemo(import_finders=(_ThreeArgumentFinder('b', tmp_path / 'src'),))

        found = plugin._project_reach(tmp_path, [tmp_path / 'tests' / 'test_x.py'], memo)

        assert tmp_path / 'src' / 'b.py' in found

    def it_leaves_an_import_a_finder_raises_on_to_the_pre_scan_record(self, tmp_path: Path) -> None:
        _write(tmp_path, {'tests/test_x.py': 'import b\n'})
        memo = plugin._KeyMemo(import_finders=(_BrokenFinder(),))

        plugin._project_reach(tmp_path, [tmp_path / 'tests' / 'test_x.py'], memo)

        assert memo.files_changing_the_import_path == {tmp_path / 'tests' / 'test_x.py'}

    def it_caches_no_gremlin_whose_tests_import_a_name_a_finder_raised_on_without_a_pre_scan(
        self, tmp_path: Path
    ) -> None:
        _write(
            tmp_path, {'pkg/__init__.py': '', 'pkg/a.py': 'A = 1\n', 'tests/test_a.py': 'import b\n\nimport pkg.a\n'}
        )
        target = tmp_path / 'pkg' / 'a.py'
        session = plugin.GremlinSession(enabled=True, cache_enabled=True)
        session.test_node_ids = {'tests/test_a.py::t': ''}

        plugin._hash_sources_and_tests_for_cache(
            session, {str(target): 'A = 1\n'}, tmp_path, import_finders=(_BrokenFinder(),)
        )

        assert session.test_hashes == {}

    def it_changes_the_key_when_a_file_a_raising_finder_could_load_changes(self, tmp_path: Path) -> None:
        _write(tmp_path, {'pkg/__init__.py': '', 'pkg/a.py': 'A = 1\n', 'lib/b.py': 'B = 1\n'})
        _write(tmp_path, {'tests/test_a.py': 'import b\n\nfrom pkg.a import A\n'})
        before = _keys_with_record_and_finders(tmp_path, (_BrokenFinder(),))
        _write(tmp_path, {'lib/b.py': 'B = 22\n'})

        assert _keys_with_record_and_finders(tmp_path, (_BrokenFinder(),)) != before

    def it_ignores_a_place_outside_rootdir(self, tmp_path: Path) -> None:
        _write(tmp_path, {'outside/b.py': '', 'root/tests/test_x.py': 'import b\n'})
        memo = plugin._KeyMemo(import_finders=(_MappingFinder('b', tmp_path / 'outside'),))
        test_file = tmp_path / 'root' / 'tests' / 'test_x.py'

        assert plugin._project_reach(tmp_path / 'root', [test_file], memo) == {test_file}

    @pytest.mark.parametrize(
        ('finder', 'kept'),
        [
            pytest.param(PathFinder, False, id='the standard path finder'),
            pytest.param(_MappingFinder('pkg', Path()), True, id='an editable install finder'),
            pytest.param(_DistutilsMetaFinder(), False, id="setuptools' distutils finder"),
            pytest.param(_finder_defined_in('_frozen_importlib_external'), False, id="Python's external finder"),
            pytest.param(_finder_defined_in('six.moves'), False, id="a finder in six's package"),
            pytest.param(_finder_defined_in('sixpack_finder'), True, id='a finder whose module name starts with six'),
            pytest.param(_finder_defined_in('importlib_resources'), True, id='a finder named like importlib'),
        ],
    )
    def it_keeps_only_the_finders_an_install_added(self, finder: object, kept: bool) -> None:
        assert (finder in plugin._finders_an_install_added((finder,))) is kept


_DEEPER_THAN_THE_PARSER_GOES = 100_000


@pytest.mark.medium
class DescribeAFileThatWouldCrashTheWalk:
    @pytest.mark.parametrize(
        'source',
        [
            pytest.param('import importlib\nimportlib.import_module("a\\0b")\n', id='a NUL in a named module'),
            pytest.param('import importlib\nimportlib.import_module("a\\0b.c")\n', id='a NUL in a dotted module'),
            pytest.param('pytest_plugins = ["a\\0b.c"]\n', id='a NUL in a pytest_plugins entry'),
        ],
    )
    def it_reaches_nothing_through_a_module_name_no_file_can_have(self, tmp_path: Path, source: str) -> None:
        _write(tmp_path, {'mod.py': source})

        assert _reach(tmp_path, 'mod.py') == {'mod.py'}

    def it_records_a_file_too_deeply_nested_to_parse(self, tmp_path: Path) -> None:
        assert _flags_a_computed_import(tmp_path, 'X = ' + '+'.join(['1'] * _DEEPER_THAN_THE_PARSER_GOES) + '\n')

    def it_records_a_file_too_complex_to_parse(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        def _out_of_memory(*_: object, **__: object) -> None:
            raise MemoryError

        monkeypatch.setattr(plugin.ast, 'parse', _out_of_memory)

        assert _flags_a_computed_import(tmp_path, 'X = 1\n')


@pytest.fixture
def unreadable_module(tmp_path: Path) -> collections.abc.Iterator[Path]:
    _write(tmp_path, {'pkg/__init__.py': '', 'pkg/b.py': 'X = 1\n', 'tests/test_x.py': 'from pkg import b\n'})
    yield tmp_path / 'pkg' / 'b.py'
    (tmp_path / 'pkg' / 'b.py').chmod(0o644)


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='Windows has no mode bits that deny reading')
@pytest.mark.skipif(getattr(os, 'geteuid', lambda: 1)() == 0, reason='root reads a file whatever its mode')
class DescribeAReachedFileThatCannotBeRead:
    def it_keys_the_file_apart_from_its_content(self, tmp_path: Path, unreadable_module: Path) -> None:
        readable = _test_hash(tmp_path)
        unreadable_module.chmod(0)

        assert _test_hash(tmp_path) != readable

    def it_keys_the_file_the_same_way_on_every_run(self, tmp_path: Path, unreadable_module: Path) -> None:
        unreadable_module.chmod(0)

        assert _test_hash(tmp_path) == _test_hash(tmp_path)


_INVALID_ESCAPE = 'import re\nPATTERN = re.compile("\\d")\n'


@pytest.mark.medium
class DescribeAFileThePythonCompilerWarnsAbout:
    def it_does_not_pass_the_warning_on(self, tmp_path: Path) -> None:
        _write(tmp_path, {'mod.py': _INVALID_ESCAPE})
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            _reach(tmp_path, 'mod.py')

        assert caught == []

    def it_reads_the_file_s_imports_when_warnings_are_errors(self, tmp_path: Path) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter('error')
            flagged = _flags_a_computed_import(tmp_path, _INVALID_ESCAPE)

        assert not flagged


def _key_after_edit(root: Path, files: dict[str, str], edited: str) -> tuple[str, str]:
    """Return the key of ``tests/test_x.py`` before and after appending a line to ``edited``."""
    _write(root, files)
    before = _test_hash(root)
    _write(root, {edited: files[edited] + 'EDITED = True\n'})
    return before, _test_hash(root)


_RUN_A_PACKAGE = {
    'pkg/__init__.py': '',
    'pkg/__main__.py': 'import pkg.c\n',
    'pkg/c.py': '',
    'tests/test_x.py': 'import runpy\nrunpy.run_module("pkg")\n',
}


@pytest.mark.medium
class DescribeRunningAPackageAsAModule:
    @pytest.mark.parametrize('edited', ['pkg/__main__.py', 'pkg/c.py'])
    def it_changes_the_key_when_the_package_s_main_or_its_imports_change(self, tmp_path: Path, edited: str) -> None:
        before, after = _key_after_edit(tmp_path, _RUN_A_PACKAGE, edited)

        assert after != before


@pytest.mark.medium
class DescribeAStarImport:
    @pytest.mark.parametrize(
        ('files', 'edited'),
        [
            pytest.param(
                {
                    'pkg/__init__.py': '__all__ = ["b"]\n',
                    'pkg/b.py': '',
                    'tests/test_x.py': 'from pkg import *\n',
                },
                'pkg/b.py',
                id='a submodule its __all__ names',
            ),
            pytest.param(
                {
                    'pkg/__init__.py': '__all__ = ("sub",)\n',
                    'pkg/sub/__init__.py': '',
                    'tests/test_x.py': 'from pkg import *\n',
                },
                'pkg/sub/__init__.py',
                id='a subpackage its __all__ names',
            ),
            pytest.param(
                {
                    'pkg/__init__.py': '__all__ = ["b"]\n',
                    'pkg/b.py': '',
                    'pkg/c.py': 'from . import *\n',
                    'tests/test_x.py': 'import pkg.c\n',
                },
                'pkg/b.py',
                id='a relative star import',
            ),
            pytest.param(
                {
                    'pkg/__init__.py': 'from .sub import *\n',
                    'pkg/sub/__init__.py': '__all__ = ["d"]\n',
                    'pkg/sub/d.py': '',
                    'tests/test_x.py': 'import pkg\n',
                },
                'pkg/sub/d.py',
                id='a nested package star import',
            ),
        ],
    )
    def it_changes_the_key_when_a_submodule_it_loads_changes(
        self, tmp_path: Path, files: dict[str, str], edited: str
    ) -> None:
        before, after = _key_after_edit(tmp_path, files, edited)

        assert after != before

    def it_keeps_the_key_when_the_package_has_no_all(self, tmp_path: Path) -> None:
        files = {'pkg/__init__.py': '', 'pkg/b.py': '', 'tests/test_x.py': 'from pkg import *\n'}

        before, after = _key_after_edit(tmp_path, files, 'pkg/b.py')

        assert after == before

    @pytest.mark.parametrize(
        'all_source',
        [
            pytest.param('__all__ = ["a"] + ["b"]\n', id='a computed __all__'),
            pytest.param('NAMES = ["b"]\n__all__ = ["a", *NAMES]\n', id='an __all__ that unpacks a variable'),
            pytest.param('__all__ = ["a"]\n__all__ += ["b"]\n', id='an __all__ added to'),
            pytest.param('__all__ = ["a"]\n__all__.extend(["b"])\n', id='an extended __all__'),
            pytest.param('NAMES = ["b"]\n__all__ = NAMES\n', id='an __all__ named by a variable'),
            pytest.param('from ._names import __all__\n', id='an imported __all__'),
            pytest.param('from ._names import NAMES as __all__\n', id='an __all__ imported under that name'),
            pytest.param('import sys\nsys.modules[__name__].__all__ = ["b"]\n', id='an __all__ set as an attribute'),
            pytest.param('def _export():\n    global __all__\n    __all__ = ["b"]\n', id='a global __all__'),
        ],
    )
    def it_widens_the_key_when_the_package_builds_its_all(self, tmp_path: Path, all_source: str) -> None:
        files = {
            'pkg/__init__.py': all_source,
            'pkg/_names.py': '__all__ = ["b"]\nNAMES = ["b"]\n',
            'pkg/other.py': '',
            'tests/test_x.py': 'from pkg import *\n',
            'tests/test_other.py': 'import pkg.other\n',
        }

        before, after = _key_after_edit(tmp_path, files, 'pkg/other.py')

        assert after != before
