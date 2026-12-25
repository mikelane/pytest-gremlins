"""A cached verdict belongs to the interpreter and platform that produced it (#1316)."""

from __future__ import annotations

import dataclasses
import platform
import sys
import sysconfig
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.cache import versions
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.cache.versions import (
    InterpreterIdentity,
    current_interpreter_identity,
    installed_versions_fingerprint,
)

from .interpreter_pin import PINNED_INTERPRETER

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_gremlins.cache.types import CachedGremlinResult

TEST_HASHES = {'tests/test_x.py::test_a': 'hash_a'}
ZAPPED: CachedGremlinResult = {'status': 'zapped', 'killing_test': 'tests/test_x.py::test_a', 'execution_time_ms': 1.0}

PYTHON_313 = PINNED_INTERPRETER

DIFFERENCES = {
    'implementation name': {'implementation': 'pypy'},
    'minor version': {'version': (3, 14, 1, 'final', 0)},
    'patch version': {'version': (3, 13, 2, 'final', 0)},
    'release level': {'version': (3, 13, 1, 'candidate', 1)},
    'implementation version': {'implementation_version': (3, 13, 2, 'final', 0)},
    'free-threaded build': {'free_threaded': True},
    'pointer width': {'pointer_bits': 32},
    'sys.platform': {'platform': 'linux'},
    'machine architecture': {'machine': 'x86_64'},
}


@pytest.fixture(autouse=True)
def no_operator_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(versions, 'entry_points', lambda **_kwargs: ())


def _run_as(monkeypatch: pytest.MonkeyPatch, identity: InterpreterIdentity) -> None:
    monkeypatch.setattr(versions, 'current_interpreter_identity', lambda: identity)


@pytest.mark.small
class DescribeCurrentInterpreterIdentity:
    def it_reads_the_implementation_name(self) -> None:
        assert current_interpreter_identity().implementation == sys.implementation.name

    def it_reads_the_full_version_with_release_level(self) -> None:
        info = sys.version_info

        assert current_interpreter_identity().version == (
            info.major,
            info.minor,
            info.micro,
            info.releaselevel,
            info.serial,
        )

    def it_reads_whether_the_build_is_free_threaded(self) -> None:
        assert current_interpreter_identity().free_threaded is bool(sysconfig.get_config_var('Py_GIL_DISABLED'))

    def it_reads_the_implementation_version(self) -> None:
        info = sys.implementation.version

        assert current_interpreter_identity().implementation_version == (
            info.major,
            info.minor,
            info.micro,
            info.releaselevel,
            info.serial,
        )

    def it_reads_the_pointer_width_in_bits(self) -> None:
        assert current_interpreter_identity().pointer_bits == (64 if sys.maxsize > 2**32 else 32)

    def it_reads_the_platform_and_machine(self) -> None:
        identity = current_interpreter_identity()

        assert (identity.platform, identity.machine) == (sys.platform, platform.machine())


@pytest.mark.medium
class DescribeInterpreterInFingerprint:
    def it_names_the_interpreter_in_the_fingerprint(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _run_as(monkeypatch, PYTHON_313)

        assert (
            installed_versions_fingerprint().split('|')[1]
            == 'interpreter=cpython-3.13.1-final.0-impl-3.13.1-final.0-gil-64bit-darwin-arm64'
        )

    def it_names_a_free_threaded_build_differently(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _run_as(monkeypatch, dataclasses.replace(PYTHON_313, free_threaded=True))

        assert (
            installed_versions_fingerprint().split('|')[1]
            == 'interpreter=cpython-3.13.1-final.0-impl-3.13.1-final.0-freethreaded-64bit-darwin-arm64'
        )

    @pytest.mark.parametrize('part', list(DIFFERENCES), ids=list(DIFFERENCES))
    def it_changes_the_fingerprint_when_one_part_of_the_identity_differs(
        self, monkeypatch: pytest.MonkeyPatch, part: str
    ) -> None:
        _run_as(monkeypatch, PYTHON_313)
        before = installed_versions_fingerprint()

        _run_as(monkeypatch, dataclasses.replace(PYTHON_313, **DIFFERENCES[part]))

        assert installed_versions_fingerprint() != before

    def it_keeps_the_fingerprint_for_the_same_identity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _run_as(monkeypatch, PYTHON_313)
        before = installed_versions_fingerprint()

        _run_as(monkeypatch, dataclasses.replace(PYTHON_313))

        assert installed_versions_fingerprint() == before


SURVIVED: CachedGremlinResult = {**ZAPPED, 'status': 'survived'}
OTHER = dataclasses.replace(PYTHON_313, version=(3, 14, 0, 'final', 0))


@pytest.mark.medium
class DescribeInterpreterInCacheKey:
    def _write(
        self,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        identity: InterpreterIdentity,
        result: CachedGremlinResult,
    ) -> None:
        _run_as(monkeypatch, identity)
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            cache.cache_result('g001', 'src', TEST_HASHES, result)

    def _read(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, identity: InterpreterIdentity
    ) -> CachedGremlinResult | None:
        _run_as(monkeypatch, identity)
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            return cache.get_cached_result('g001', 'src', TEST_HASHES)

    def it_misses_under_another_python_version(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._write(tmp_path, monkeypatch, PYTHON_313, ZAPPED)

        assert self._read(tmp_path, monkeypatch, OTHER) is None

    def it_hits_under_the_same_interpreter(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self._write(tmp_path, monkeypatch, PYTHON_313, ZAPPED)

        assert self._read(tmp_path, monkeypatch, dataclasses.replace(PYTHON_313)) == ZAPPED

    def it_hits_again_after_going_back_to_the_first_interpreter(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self._write(tmp_path, monkeypatch, PYTHON_313, ZAPPED)
        self._write(tmp_path, monkeypatch, OTHER, SURVIVED)

        assert self._read(tmp_path, monkeypatch, PYTHON_313) == ZAPPED

    def it_keeps_the_other_interpreters_rows_when_pruning_stale_sources(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _run_as(monkeypatch, PYTHON_313)
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            cache.cache_result('mod_ab12_g001', 'src', TEST_HASHES, ZAPPED)
        _run_as(monkeypatch, OTHER)
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            cache.cache_result('mod_ab12_g001', 'stale_src', TEST_HASHES, SURVIVED)
            cache.prune_stale_sources({'mod_ab12': {'src'}})
        _run_as(monkeypatch, PYTHON_313)
        with IncrementalCache(tmp_path / '.gremlins_cache') as cache:
            kept = cache.get_cached_result('mod_ab12_g001', 'src', TEST_HASHES)
            rows_left = cache.get_stats()['total_entries']

        assert (kept, rows_left) == (ZAPPED, 1)
