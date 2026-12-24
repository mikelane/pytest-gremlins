"""The cache keys are computed after the coverage pre-scan, from the modules it recorded (#1302)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from pytest_gremlins import plugin


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')


def _keyed_session(root: Path) -> plugin.GremlinSession:
    _write(root, {'pkg/__init__.py': '', 'pkg/a.py': 'X = 1\n', 'tests/test_a.py': 'from pkg.a import X\n'})
    target = root / 'pkg' / 'a.py'
    session = plugin.GremlinSession(enabled=True, cache_enabled=True)
    session.test_node_ids = {'tests/test_a.py::t': 'tests/test_a.py::t'}
    session.cache_key_inputs = plugin._CacheKeyInputs(
        source_files={str(target): target.read_text(encoding='utf-8')}, rootdir=root
    )
    return session


def _session() -> MagicMock:
    """A session whose ``config`` the stubbed steps never read."""
    session = MagicMock(spec=pytest.Session)
    session.config = None
    return session


def _stop_after_the_pre_scan(monkeypatch: pytest.MonkeyPatch, events: list[str]) -> None:
    monkeypatch.setattr(plugin, '_reload_pytest_cov_data', lambda _config: None)
    monkeypatch.setattr(plugin, '_maybe_short_circuit_for_explain', lambda _session: True)
    monkeypatch.setattr(plugin, '_prune_stale_cache_rows', lambda _session: events.append('prune'))


@pytest.mark.medium
class DescribeKeyingTheCache:
    def it_hashes_and_prunes_only_after_the_pre_scan_recorded_its_modules(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gremlin_session = _keyed_session(tmp_path)
        events: list[str] = []
        _stop_after_the_pre_scan(monkeypatch, events)

        def pre_scan(session: plugin.GremlinSession, _rootdir: Path) -> dict[str, frozenset[Path]]:
            events.append(f'pre-scan with {len(session.source_hashes)} hashes')
            return {}

        monkeypatch.setattr(plugin, '_collect_coverage', pre_scan)

        plugin._collect_coverage_then_run_gremlins(_session(), gremlin_session, tmp_path)

        assert events == ['pre-scan with 0 hashes', 'prune']
        assert gremlin_session.source_hashes

    def it_leaves_every_gremlin_uncached_when_the_pre_scan_left_no_record(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        gremlin_session = _keyed_session(tmp_path)
        events: list[str] = []
        _stop_after_the_pre_scan(monkeypatch, events)
        monkeypatch.setattr(plugin, '_collect_coverage', lambda _session, _rootdir: None)

        plugin._collect_coverage_then_run_gremlins(_session(), gremlin_session, tmp_path)

        assert (gremlin_session.source_hashes, events) == ({}, [])
        assert 'no gremlin result is read from or written to the cache' in capsys.readouterr().err

    def it_keys_a_run_without_a_pre_scan_from_the_static_walk(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        gremlin_session = _keyed_session(tmp_path)
        gremlin_session.skip_coverage_prescan = True
        events: list[str] = []
        _stop_after_the_pre_scan(monkeypatch, events)

        plugin._collect_coverage_then_run_gremlins(_session(), gremlin_session, tmp_path)

        assert events == ['prune']
        assert gremlin_session.source_hashes
