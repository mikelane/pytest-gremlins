"""Keys over a computed-import reach never equal a key v1.19.0 wrote, so its rows are not replayed (#1329).

v1.19.0 widened such a key to the run's static reach only. A module that only a mutated branch imports, and that was
deleted before the first run of this version, left the widened set equal to the old one and the digest identical, so
a verdict recorded while the module existed would have been replayed. The widened digest now carries a policy tag.
The same holds for what v1.19.0 never looked at: a directory link that is gone by the upgrade, and an import function
named by a split literal or by an identifier Python normalizes.

The recorded prefixes are the first 8 hex digits of the keys v1.19.0's own code computed for the projects below, with
``_keys`` below. To reproduce them, from the repository root::

    git archive v1.19.0 src | tar -x -C /tmp/v1190
    PYTHONPATH=/tmp/v1190/src:. python -B -c "import pathlib, tempfile
    from tests.cache import test_computed_import_upgrade_keys as t
    for n, f in vars(t).items():
        if n[1:].isupper() and isinstance(f, dict):
            r = pathlib.Path(tempfile.mkdtemp()); t._write_project(r, f); print(n, t._keys(r))"

The digests hash relative paths and contents only, so the output does not depend on the directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_gremlins import plugin
from tests.cache.v1_19_0_key_policy import key_like_v1_19_0

_COMPUTED = 'import importlib\nNAME = "lib.limits"\nimportlib.import_module(NAME)\n'
_LITERAL = 'import importlib\nimportlib.import_module("lib.limits")\n'
_PLAIN = 'def f():\n    return 1\n'
_TEST = 'import calc\n\n\ndef test_f():\n    assert calc\n'

_LONE_TARGET = {'calc.py': _COMPUTED}
_LONE_TEST = {'test_x.py': _COMPUTED}
_TARGET_AND_TEST = {'calc.py': _COMPUTED, 'test_calc.py': _TEST}
_CONFTEST_PROJECT = {'calc.py': _PLAIN, 'tests/conftest.py': _COMPUTED, 'tests/test_calc.py': _TEST}
_HELPER_PROJECT = {'calc.py': _PLAIN, 'tests/helpers.py': _COMPUTED, 'tests/test_calc.py': _TEST}
_PLUGIN_PROJECT = {'calc.py': _PLAIN, 'plug.py': _COMPUTED, 'test_calc.py': _TEST}
_UNREACHED_TARGET_PROJECT = {'calc.py': _PLAIN, 'other.py': _COMPUTED, 'test_calc.py': _TEST}
_PLAIN_PROJECT = {'calc.py': _PLAIN, 'test_calc.py': _TEST}
_LITERAL_PROJECT = {'calc.py': _LITERAL, 'test_calc.py': _TEST, 'lib/limits.py': 'ALLOW = False\n'}

_CHANGED_IMPORT_PATH_PROJECT = {
    'calc.py': _PLAIN,
    'paths.py': 'import sys\nsys.path.insert(0, "lib")\n',
    'test_calc.py': 'import paths\n' + _TEST,
}
_SPLIT_NAME_PROJECT = {
    'calc.py': 'import importlib\ngetattr(importlib, "import_" "module")("lib.limits")\n',
    'test_calc.py': _TEST,
}
_NORMALIZED_NAME_PROJECT = {
    'calc.py': 'import importlib\nimportlib.import_\N{FULLWIDTH LATIN SMALL LETTER M}odule("lib.limits")\n',
    'test_calc.py': _TEST,
}

_PREFIX = 8


def _keys(root: Path) -> tuple[dict[str, str], dict[str, str]]:
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {f'{path.relative_to(root).as_posix()}::t': '' for path in root.rglob('test_*.py')}
    sources = {
        str(path): path.read_text(encoding='utf-8')
        for path in root.glob('*.py')
        if not path.name.startswith('test_') and path.name != 'plug.py'
    }
    plugin_modules = ('plug',) if (root / 'plug.py').is_file() else ()
    # A project that changes the import path gets keys only with a pre-scan record; an empty one is enough here.
    recorded: dict[str, frozenset[Path]] | None = {} if (root / 'paths.py').is_file() else None
    plugin._hash_sources_and_tests_for_cache(
        session, sources, root, plugin_modules=plugin_modules, recorded_modules=recorded
    )
    return (
        {Path(path).name: digest[:_PREFIX] for path, digest in session.source_hashes.items()},
        {name: digest[:_PREFIX] for name, digest in session.test_hashes.items()},
    )


def _write_project(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        (root / relative).parent.mkdir(parents=True, exist_ok=True)
        (root / relative).write_text(text, encoding='utf-8')


@pytest.mark.medium
class DescribeKeysAfterTheModuleOnlyAMutantImportsIsDeleted:
    @pytest.mark.parametrize(
        ('files', 'old_source', 'old_test'),
        [
            pytest.param(_LONE_TARGET, {'calc.py': '9b4efd2f'}, {}, id='lone-target'),
            pytest.param(_LONE_TEST, {}, {'test_x.py': '9b4efd2f'}, id='lone-test-file'),
            pytest.param(
                _TARGET_AND_TEST,
                {'calc.py': 'a319ceab'},
                {'test_calc.py': 'de31a2d5'},
                id='target-and-test',
            ),
            pytest.param(_CONFTEST_PROJECT, {}, {'tests/test_calc.py': '9b3ad4b4'}, id='computed-import-in-a-conftest'),
            pytest.param(
                _HELPER_PROJECT, {}, {'tests/test_calc.py': '8c69cb07'}, id='computed-import-in-a-swept-helper'
            ),
            pytest.param(
                _PLUGIN_PROJECT,
                {'calc.py': '85487590'},
                {'test_calc.py': '4969a4dc'},
                id='computed-import-in-a-plugin-module',
            ),
            pytest.param(
                _UNREACHED_TARGET_PROJECT,
                {'other.py': '35eea2ff'},
                {'test_calc.py': 'a73ace07'},
                id='computed-import-in-a-target-no-test-reaches',
            ),
            pytest.param(
                _CHANGED_IMPORT_PATH_PROJECT,
                {'paths.py': '809b5686', 'calc.py': '5b76d096'},
                {},
                id='changed-import-path',
            ),
            pytest.param(
                _SPLIT_NAME_PROJECT,
                {'calc.py': '6ad78936'},
                {'test_calc.py': '4c24b9df'},
                id='import-function-named-by-a-split-literal',
            ),
            pytest.param(
                _NORMALIZED_NAME_PROJECT,
                {'calc.py': '3be44c93'},
                {'test_calc.py': '5c2f9230'},
                id='import-function-named-by-an-identifier-python-normalizes',
            ),
        ],
    )
    def it_differs_from_every_key_v1_19_0_wrote(
        self, tmp_path: Path, files: dict[str, str], old_source: dict[str, str], old_test: dict[str, str]
    ) -> None:
        _write_project(tmp_path, files)

        source, test = _keys(tmp_path)

        assert set(old_source) <= set(source)
        assert set(old_test) <= set(test)
        assert set(source.items()).isdisjoint(old_source.items())
        assert set(test.items()).isdisjoint(old_test.items())

    @pytest.mark.parametrize(
        ('files', 'old_source', 'old_test'),
        [
            pytest.param(
                _PLAIN_PROJECT, {'calc.py': '5b76d096'}, {'test_calc.py': '992d4d04'}, id='no-computed-import'
            ),
            pytest.param(
                _LITERAL_PROJECT,
                {'calc.py': '65f06487'},
                {'test_calc.py': '3b44939e'},
                id='literal-name-import',
            ),
        ],
    )
    def it_keeps_every_key_v1_19_0_wrote_when_no_import_is_computed(
        self, tmp_path: Path, files: dict[str, str], old_source: dict[str, str], old_test: dict[str, str]
    ) -> None:
        _write_project(tmp_path, files)

        assert _keys(tmp_path) == (old_source, old_test)

    def it_matches_the_recorded_keys_when_computed_as_v1_19_0_did(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _write_project(tmp_path, _TARGET_AND_TEST)
        key_like_v1_19_0(monkeypatch)

        assert _keys(tmp_path) == ({'calc.py': 'a319ceab'}, {'test_calc.py': 'de31a2d5'})


@pytest.mark.medium
class DescribeKeysAfterAHiddenDirectoryAnEarlierBuildLeftOutIsDeleted:
    """The development build at 6b450a35 already used the ``rf24`` marker, but left most hidden directories out."""

    @pytest.mark.parametrize(
        ('files', 'old_source'),
        [
            pytest.param(_TARGET_AND_TEST, {'calc.py': '3cc0207b'}, id='computed-import'),
            pytest.param(
                _CHANGED_IMPORT_PATH_PROJECT, {'paths.py': '4c1c658f', 'calc.py': 'e150240f'}, id='changed-import-path'
            ),
        ],
    )
    def it_differs_from_every_target_key_that_build_wrote(
        self, tmp_path: Path, files: dict[str, str], old_source: dict[str, str]
    ) -> None:
        _write_project(tmp_path, files)

        source, _ = _keys(tmp_path)

        assert set(source) == set(old_source)
        assert set(source.items()).isdisjoint(old_source.items())
