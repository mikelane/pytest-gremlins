"""Option and ini values are checked before they are used, not cast (#1147).

pytest hands back ``Any`` for ini values and the known-args namespace, and argparse leaves unset flags as ``None``.
A value of an unexpected type counts as not given, so it falls back to the documented default.
"""

from __future__ import annotations

from pathlib import Path
from typing import cast

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.plugin import (
    DEFAULT_TEST_FILE_PATTERNS,
    _read_float_option,
)


def _session() -> plugin.GremlinSession:
    return plugin.GremlinSession(enabled=True, cache_enabled=True)


class _FakeInvocationParams:
    def __init__(self, directory: Path) -> None:
        self.dir = directory


class _FakeKnownArgs:
    def __init__(self, confcutdir: object) -> None:
        self.confcutdir = confcutdir


class _FakeConfig:
    """The ``pytest.Config`` attributes the option readers use, holding whatever value a test stores in them."""

    def __init__(self, tmp_path: Path, ini: dict[str, object], confcutdir: object) -> None:
        self._ini = ini
        self.rootpath = tmp_path
        self.invocation_params = _FakeInvocationParams(tmp_path / 'invoked')
        self.known_args_namespace = _FakeKnownArgs(confcutdir)
        self.stash = pytest.Stash()

    def getini(self, name: str) -> object:
        return self._ini[name]


class _OptionsWithPct:
    """An options namespace with a ``pct`` attribute holding any stored value."""

    def __init__(self, pct: object) -> None:
        self.pct = pct


class _NoOptions:
    """An options namespace on which no option was registered."""


def _config(tmp_path: Path, ini: dict[str, object], confcutdir: object = '.') -> pytest.Config:
    # cast: pytest.Config is final, so no fake can subclass it; the fake has what the option readers use
    return cast('pytest.Config', _FakeConfig(tmp_path, ini, confcutdir))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads


@pytest.mark.small
class DescribeFloatOptionReading:
    @pytest.mark.parametrize(('stored', 'expected'), [(12.5, 12.5), (40, 40)])
    def it_returns_the_number_the_option_holds(self, stored: object, expected: float) -> None:
        assert _read_float_option(_OptionsWithPct(stored), 'pct') == expected

    @pytest.mark.parametrize('stored', [None, 'half', [1.0]])
    def it_returns_none_for_a_value_that_is_not_a_number(self, stored: object) -> None:
        assert _read_float_option(_OptionsWithPct(stored), 'pct') is None

    def it_returns_none_for_an_option_that_was_never_registered(self) -> None:
        assert _read_float_option(_NoOptions(), 'pct') is None


@pytest.mark.small
class DescribeTestFilePatternsReading:
    def it_returns_the_configured_globs(self, tmp_path: Path) -> None:
        config = _config(tmp_path, {'python_files': ['check_*.py']})

        assert plugin._test_file_patterns(_session(), config) == ('check_*.py',)

    @pytest.mark.parametrize('configured', [None, 'check_*.py', 5])
    def it_falls_back_to_the_defaults_when_the_ini_value_is_not_a_list(
        self, tmp_path: Path, configured: object
    ) -> None:
        config = _config(tmp_path, {'python_files': configured})

        assert plugin._test_file_patterns(_session(), config) == DEFAULT_TEST_FILE_PATTERNS


@pytest.mark.small
class DescribePythonpathEntriesReading:
    def it_resolves_each_entry_against_the_rootdir(self, tmp_path: Path) -> None:
        config = _config(tmp_path, {'pythonpath': ['src', 'lib']})

        assert plugin._import_search_directories(_session(), config) == (tmp_path / 'src', tmp_path / 'lib')

    def it_adds_each_configure_time_import_path_entry_under_the_rootdir(self, tmp_path: Path) -> None:
        config = _config(tmp_path, {'pythonpath': ['src']})
        config.stash[plugin._configured_import_path_key] = (str(tmp_path / 'lib'), str(tmp_path.parent))

        assert plugin._import_search_directories(_session(), config) == (tmp_path / 'src', tmp_path / 'lib')

    def it_reads_an_empty_import_path_entry_as_the_working_directory(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.chdir(tmp_path)
        config = _config(tmp_path, {'pythonpath': []})
        config.stash[plugin._configured_import_path_key] = ('',)

        assert plugin._import_search_directories(_session(), config) == (tmp_path,)

    @pytest.mark.parametrize('configured', [None, 'src', 5])
    def it_returns_no_entries_when_the_ini_value_is_not_a_list(self, tmp_path: Path, configured: object) -> None:
        config = _config(tmp_path, {'pythonpath': configured})

        assert plugin._import_search_directories(_session(), config) == ()


@pytest.mark.small
class DescribeSessionConfcutdirReading:
    def it_resolves_a_relative_confcutdir_from_where_pytest_started(self, tmp_path: Path) -> None:
        config = _config(tmp_path, {}, confcutdir='tests')

        assert plugin._session_confcutdir(config) == tmp_path / 'invoked' / 'tests'

    @pytest.mark.parametrize('confcutdir', [None, 5])
    def it_uses_the_rootdir_when_confcutdir_is_not_a_string(self, tmp_path: Path, confcutdir: object) -> None:
        config = _config(tmp_path, {}, confcutdir=confcutdir)

        assert plugin._session_confcutdir(config) == tmp_path
