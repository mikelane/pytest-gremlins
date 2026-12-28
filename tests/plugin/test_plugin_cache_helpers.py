"""Tests for plugin cache and subprocess helper functions.

These tests cover the cache-related and subprocess helper functions in plugin.py,
including test hash building, cache lookup/store, and gremlin subprocess env vars.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import (
    MagicMock,
    patch,
)

import pytest

from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.plugin import (
    GREMLIN_SOURCES_ENV_VAR,
    GremlinSession,
    _build_test_hashes_for_gremlin,
    _cache_gremlin_result,
    _check_cache_for_gremlin,
)
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)
from pytest_gremlins.verdicts import (
    _test_gremlin,
)


@pytest.mark.small
class DescribeBuildTestHashesForGremlin:
    """Tests for _build_test_hashes_for_gremlin function.

    Callers pass the selection that ``_select_tests_for_gremlin_prioritized`` already filtered to node ids (#589).
    """

    def it_maps_a_node_id_to_its_test_file_hash(self) -> None:
        gs = GremlinSession(
            enabled=True,
            test_node_ids={'tests/test_m.py::test_method': 'tests/test_m.py::test_method'},
            test_hashes={'tests/test_m.py': 'abc123'},
        )

        result = _build_test_hashes_for_gremlin(['tests/test_m.py::test_method'], gs)

        assert result == {'tests/test_m.py::test_method': 'abc123'}

    @pytest.mark.parametrize('test_name', ['test_method', 'TestM.test_method', 'unknown.test_func'])
    def it_gives_no_hash_to_a_name_that_is_not_a_node_id(self, test_name: str) -> None:
        gs = GremlinSession(
            enabled=True,
            test_node_ids={'tests/test_m.py::test_method': 'tests/test_m.py::test_method'},
            test_hashes={'tests/test_m.py': 'abc123'},
            test_name_to_node_ids={'test_method': ['tests/test_m.py::test_method']},
        )

        result = _build_test_hashes_for_gremlin([test_name], gs)

        assert result == {}

    def it_ignores_the_hash_of_a_test_file_whose_path_only_ends_with_the_node_id_file(self) -> None:
        gs = GremlinSession(
            enabled=True,
            test_node_ids={'test_a.py::test_root': 'test_a.py::test_root'},
            test_hashes={'sub/test_a.py': 'unrelated_hash', 'test_a.py': 'covering_hash'},
        )

        result = _build_test_hashes_for_gremlin(['test_a.py::test_root'], gs)

        assert result == {'test_a.py::test_root': 'covering_hash'}


@pytest.mark.small
class DescribeCheckCacheForGremlin:
    """Tests for _check_cache_for_gremlin function (lines 1498-1519).

    Both the None-return paths and the hit path are tested so no single
    hardcoded return value satisfies all cases.
    """

    def it_returns_none_when_cache_disabled(self) -> None:
        """Returns None immediately when cache_enabled is False."""
        gs = GremlinSession(enabled=True, cache_enabled=False)
        gremlin = MagicMock()  # Gremlin is a frozen dataclass; spec= misses instance fields; bare-mock: ok

        result = _check_cache_for_gremlin(gremlin, [], gs)

        assert result is None

    def it_returns_none_when_source_hash_missing(self) -> None:
        """Returns None when gremlin's file_path has no entry in source_hashes."""
        mock_cache = MagicMock(spec=IncrementalCache)
        gs = GremlinSession(enabled=True, cache_enabled=True, cache=mock_cache, source_hashes={})
        gremlin = MagicMock()  # Gremlin is a frozen dataclass; spec= misses instance fields; bare-mock: ok
        gremlin.file_path = 'src/module.py'

        result = _check_cache_for_gremlin(gremlin, [], gs)

        assert result is None
        mock_cache.get_cached_result.assert_not_called()

    def it_returns_gremlin_result_on_cache_hit(self) -> None:
        """Returns a GremlinResult constructed from cached data when cache has a hit."""
        mock_cache = MagicMock(spec=IncrementalCache)
        mock_cache.get_cached_result.return_value = {'status': 'zapped', 'killing_test': 'test_foo'}
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=mock_cache,
            source_hashes={'src/module.py': 'hash123'},
        )
        gremlin = MagicMock()  # Gremlin is a frozen dataclass; spec= misses instance fields; bare-mock: ok
        gremlin.file_path = 'src/module.py'

        result = _check_cache_for_gremlin(gremlin, [], gs)

        assert result is not None
        assert result.status == GremlinResultStatus.ZAPPED


@pytest.mark.small
class DescribeCacheGremlinResult:
    """Tests for _cache_gremlin_result function (lines 1536-1555).

    Verifies that cache.cache_result_deferred is called when a source hash exists,
    and skipped when it does not.
    """

    def it_calls_cache_deferred_when_source_hash_exists(self) -> None:
        """cache_result_deferred is called when gremlin's file has a source hash."""
        mock_cache = MagicMock(spec=IncrementalCache)
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=mock_cache,
            source_hashes={'src/module.py': 'hash123'},
        )
        gremlin = MagicMock()  # Gremlin is a frozen dataclass; spec= misses instance fields; bare-mock: ok
        gremlin.file_path = 'src/module.py'
        gremlin.gremlin_id = 'g001'
        result = GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED)

        _cache_gremlin_result(gremlin, [], result, gs)

        mock_cache.cache_result_deferred.assert_called_once()

    def it_skips_caching_when_a_selected_test_file_has_no_hash(self) -> None:
        mock_cache = MagicMock(spec=IncrementalCache)
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=mock_cache,
            source_hashes={'src/module.py': 'hash123'},
            test_node_ids={'test_ext': '::test_ext'},
            test_hashes={},
        )
        gremlin = MagicMock()  # Gremlin is a frozen dataclass; spec= misses instance fields; bare-mock: ok
        gremlin.file_path = 'src/module.py'
        gremlin.gremlin_id = 'g001'
        result = GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED)

        _cache_gremlin_result(gremlin, ['test_ext'], result, gs)

        mock_cache.cache_result_deferred.assert_not_called()

    def it_skips_caching_when_source_hash_missing(self) -> None:
        """cache_result_deferred is NOT called when gremlin's file has no source hash."""
        mock_cache = MagicMock(spec=IncrementalCache)
        gs = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=mock_cache,
            source_hashes={},
        )
        gremlin = MagicMock()  # Gremlin is a frozen dataclass; spec= misses instance fields; bare-mock: ok
        gremlin.file_path = 'src/module.py'
        result = GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED)

        _cache_gremlin_result(gremlin, [], result, gs)

        mock_cache.cache_result_deferred.assert_not_called()


@pytest.mark.medium
class DescribeGremlinSubprocessEnvVars:
    """Tests for _test_gremlin function (lines 1737-1739).

    Verifies that GREMLIN_SOURCES_ENV_VAR is injected into the subprocess env
    when instrumented_dir is not None, but not when it is None. Medium: every gremlin run makes a temporary
    directory for the child's first-failure record.
    """

    def it_sets_sources_env_var_when_instrumented_dir_provided(self, tmp_path: Path) -> None:
        """GREMLIN_SOURCES_ENV_VAR is set to '<instrumented_dir>/sources.json' in env."""
        gremlin = MagicMock()  # Gremlin is a frozen dataclass; spec= misses instance fields; bare-mock: ok
        gremlin.gremlin_id = 'g001'
        captured_sources: list[str | None] = []

        def capture_env(_cmd: list[str], **kwargs: object) -> object:
            env = kwargs.get('env')
            if isinstance(env, dict):
                captured_sources.append(env.get(GREMLIN_SOURCES_ENV_VAR))
            result = MagicMock()  # subprocess.CompletedProcess: generic return mock; bare-mock: ok
            result.returncode = 0
            return result

        with patch('pytest_gremlins.process_tree.run_bounded', autospec=True, side_effect=capture_env):
            _test_gremlin(gremlin, ['pytest'], tmp_path, instrumented_dir=tmp_path, timeout=30, run_root=None)

        assert captured_sources == [str(tmp_path / 'sources.json')]

    def it_omits_sources_env_var_when_instrumented_dir_is_none(self, tmp_path: Path) -> None:
        """GREMLIN_SOURCES_ENV_VAR is NOT set when instrumented_dir is None."""
        gremlin = MagicMock()  # Gremlin is a frozen dataclass; spec= misses instance fields; bare-mock: ok
        gremlin.gremlin_id = 'g001'
        captured_sources: list[str | None] = []

        def capture_env(_cmd: list[str], **kwargs: object) -> object:
            env = kwargs.get('env')
            if isinstance(env, dict):
                captured_sources.append(env.get(GREMLIN_SOURCES_ENV_VAR))
            result = MagicMock()  # subprocess.CompletedProcess: generic return mock; bare-mock: ok
            result.returncode = 0
            return result

        with patch('pytest_gremlins.process_tree.run_bounded', autospec=True, side_effect=capture_env):
            _test_gremlin(gremlin, ['pytest'], tmp_path, instrumented_dir=None, timeout=30, run_root=None)

        assert captured_sources == [None]
