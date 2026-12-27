"""A run that meets a locked cache database goes on without the cache and leaves the database alone (finding 2).

One scenario is run once for the module, because each locked run waits out SQLite's busy timeout.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys

import pytest

_SAMPLE = """
def add(a, b):
    return a + b
"""

_TEST = """
from sample import add


def test_add():
    assert add(2, 3) == 5
"""

_CONFTEST = """
import pytest


def pytest_configure(config):
    config.addinivalue_line('markers', 'small: marks tests as small (fast unit tests)')


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    for item in items:
        if not any(marker.name in ('small', 'medium', 'large') for marker in item.iter_markers()):
            item.add_marker(pytest.mark.small)
"""

_OPTIONS = ('--gremlins', '--gremlin-targets=sample.py', '-p', 'no:cacheprovider')
_SCORE_LINE = re.compile(r'(?:Zapped|Survived|Total gremlins)[^\n]*')


@dataclass(frozen=True)
class _Run:
    returncode: int
    output: str

    @property
    def verdicts(self) -> list[str]:
        return [str(line) for line in _SCORE_LINE.findall(self.output)]


@dataclass(frozen=True)
class _Scenario:
    locked: _Run
    locked_with_clear: _Run
    uncached: _Run
    inode_before: int
    inode_after: int
    rows_before: list[tuple[str, str]]
    rows_after: list[tuple[str, str]]


def _pytest(project: Path, *args: str) -> _Run:
    environment = {**os.environ, 'PYTHONIOENCODING': 'utf-8'}
    environment.pop('PYTEST_ADDOPTS', None)
    done = subprocess.run(
        [sys.executable, '-m', 'pytest', *_OPTIONS, *args],
        cwd=project,
        env=environment,
        capture_output=True,
        text=True,
        encoding='utf-8',
        check=False,
    )
    return _Run(done.returncode, done.stdout + done.stderr)


def _rows(db_path: Path) -> list[tuple[str, str]]:
    connection = sqlite3.connect(str(db_path))
    try:
        return [
            (str(key), str(value))
            for key, value in connection.execute('SELECT cache_key, result_json FROM results ORDER BY cache_key')
        ]
    finally:
        connection.close()


@pytest.fixture(scope='module')
def scenario(tmp_path_factory: pytest.TempPathFactory) -> _Scenario:
    project = tmp_path_factory.mktemp('locked-cache-project')
    (project / 'sample.py').write_text(_SAMPLE)
    (project / 'test_sample.py').write_text(_TEST)
    (project / 'conftest.py').write_text(_CONFTEST)
    _pytest(project, '--gremlin-cache')
    db_path = project / '.gremlins_cache' / 'results.db'
    inode_before, rows_before = db_path.stat().st_ino, _rows(db_path)
    holder = sqlite3.connect(str(db_path), isolation_level=None)
    holder.execute('BEGIN EXCLUSIVE')
    try:
        locked = _pytest(project, '--gremlin-cache')
        locked_with_clear = _pytest(project, '--gremlin-cache', '--gremlin-clear-cache')
    finally:
        holder.close()
    return _Scenario(
        locked=locked,
        locked_with_clear=locked_with_clear,
        uncached=_pytest(project),
        inode_before=inode_before,
        inode_after=db_path.stat().st_ino,
        rows_before=rows_before,
        rows_after=_rows(db_path),
    )


@pytest.mark.medium
class DescribeARunOnALockedCacheDatabase:
    def it_says_on_the_terminal_that_it_runs_without_the_cache(self, scenario: _Scenario) -> None:
        assert 'database is locked' in scenario.locked.output
        assert 'every gremlin is run again' in scenario.locked.output

    def it_keeps_the_same_database_file(self, scenario: _Scenario) -> None:
        assert scenario.inode_after == scenario.inode_before

    def it_keeps_every_cached_row(self, scenario: _Scenario) -> None:
        assert scenario.rows_before
        assert scenario.rows_after == scenario.rows_before

    def it_gives_the_verdicts_of_an_uncached_run(self, scenario: _Scenario) -> None:
        assert scenario.locked.verdicts
        assert scenario.locked.verdicts == scenario.uncached.verdicts
        assert scenario.locked.returncode == scenario.uncached.returncode

    def it_does_not_claim_the_cache_was_cleared(self, scenario: _Scenario) -> None:
        assert 'cache cleared' not in scenario.locked_with_clear.output
        assert 'was not cleared' in scenario.locked_with_clear.output

    def it_reports_no_cache_hits_or_misses(self, scenario: _Scenario) -> None:
        assert 'Cache:' not in scenario.locked.output
