"""Option and ini values are checked before they are used, not cast (#1147).

pytest hands back ``Any`` for ini values and the known-args namespace, and argparse leaves unset flags as ``None``.
A value of an unexpected type counts as not given, so it falls back to the documented default.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from pytest_gremlins import plugin
from pytest_gremlins.plugin import (
    DEFAULT_TEST_FILE_PATTERNS,
    _float_option,
)


def _session(*, cache_enabled: bool = True) -> plugin.GremlinSession:
    return plugin.GremlinSession(enabled=True, cache_enabled=cache_enabled)


def _config(tmp_path: Path, ini: dict[str, object], confcutdir: object = '.') -> SimpleNamespace:
    return SimpleNamespace(
        getini=ini.__getitem__,
        rootpath=tmp_path,
        invocation_params=SimpleNamespace(dir=tmp_path / 'invoked'),
        known_args_namespace=SimpleNamespace(confcutdir=confcutdir),
    )


@pytest.mark.small
class DescribeFloatOptionReading:
    @pytest.mark.parametrize(('stored', 'expected'), [(12.5, 12.5), (40, 40)])
    def it_returns_the_number_the_option_holds(self, stored: object, expected: float) -> None:
        assert _float_option(SimpleNamespace(pct=stored), 'pct') == expected

    @pytest.mark.parametrize('stored', [None, 'half', [1.0]])
    def it_returns_none_for_a_value_that_is_not_a_number(self, stored: object) -> None:
        assert _float_option(SimpleNamespace(pct=stored), 'pct') is None

    def it_returns_none_for_an_option_that_was_never_registered(self) -> None:
        assert _float_option(SimpleNamespace(), 'pct') is None


@pytest.mark.small
class DescribeTestFilePatternsReading:
    def it_returns_the_configured_globs(self, tmp_path: Path) -> None:
        config = _config(tmp_path, {'python_files': ['check_*.py']})

        assert plugin._test_file_patterns(_session(), config) == ('check_*.py',)  # type: ignore[arg-type]

    @pytest.mark.parametrize('configured', [None, 'check_*.py', 5])
    def it_falls_back_to_the_defaults_when_the_ini_value_is_not_a_list(
        self, tmp_path: Path, configured: object
    ) -> None:
        config = _config(tmp_path, {'python_files': configured})

        assert plugin._test_file_patterns(_session(), config) == DEFAULT_TEST_FILE_PATTERNS  # type: ignore[arg-type]


@pytest.mark.small
class DescribePythonpathEntriesReading:
    def it_resolves_each_entry_against_the_rootdir(self, tmp_path: Path) -> None:
        config = _config(tmp_path, {'pythonpath': ['src', 'lib']})

        assert plugin._pythonpath_entries(_session(), config) == (tmp_path / 'src', tmp_path / 'lib')  # type: ignore[arg-type]

    @pytest.mark.parametrize('configured', [None, 'src', 5])
    def it_returns_no_entries_when_the_ini_value_is_not_a_list(self, tmp_path: Path, configured: object) -> None:
        config = _config(tmp_path, {'pythonpath': configured})

        assert plugin._pythonpath_entries(_session(), config) == ()  # type: ignore[arg-type]


@pytest.mark.small
class DescribeSessionConfcutdirReading:
    def it_resolves_a_relative_confcutdir_from_where_pytest_started(self, tmp_path: Path) -> None:
        config = _config(tmp_path, {}, confcutdir='tests')

        assert plugin._session_confcutdir(config) == tmp_path / 'invoked' / 'tests'  # type: ignore[arg-type]

    @pytest.mark.parametrize('confcutdir', [None, 5])
    def it_uses_the_rootdir_when_confcutdir_is_not_a_string(self, tmp_path: Path, confcutdir: object) -> None:
        config = _config(tmp_path, {}, confcutdir=confcutdir)

        assert plugin._session_confcutdir(config) == tmp_path  # type: ignore[arg-type]
