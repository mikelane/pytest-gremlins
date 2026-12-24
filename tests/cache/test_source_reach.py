"""The project files a cache key follows from its entry points through static imports (#1302)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins import plugin

if TYPE_CHECKING:
    from pathlib import Path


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
