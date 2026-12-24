"""The project files a cache key follows from its entry points through static imports (#1302)."""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_gremlins import plugin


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
        memo = plugin._KeyMemo(pythonpath=(tmp_path / 'env' / 'lib',))

        reached = plugin._project_reach(tmp_path, [tmp_path / 'test_x.py'], memo)

        assert reached == {tmp_path / 'test_x.py'}

    @pytest.mark.parametrize('directory', ['site-packages', 'dist-packages', '__pycache__'])
    def it_stops_at_files_in_an_installed_or_cache_directory(self, tmp_path: Path, directory: str) -> None:
        _write(tmp_path, {f'lib/{directory}/dep.py': '', 'test_x.py': 'import dep\n'})
        memo = plugin._KeyMemo(pythonpath=(tmp_path / 'lib' / directory,))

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

        plugin._hash_sources_and_tests_for_cache(session, {str(tmp_path / 'pkg/leaf.py'): ''}, tmp_path, pythonpath=())

        assert reads.count(tmp_path / 'pkg' / 'shared.py') == 1

    def it_leaves_out_a_module_on_a_pythonpath_entry_outside_rootdir(self, tmp_path: Path) -> None:
        _write(tmp_path, {'outside/dep.py': '', 'root/test_x.py': 'import dep\n'})
        memo = plugin._KeyMemo(pythonpath=(tmp_path / 'outside',))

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
