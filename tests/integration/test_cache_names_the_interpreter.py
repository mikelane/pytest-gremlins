"""A cache written under one Python is not read under another, and is read again when that Python returns (#1316).

The child runs share one project and one ``.gremlins_cache``. A root ``conftest.py`` changes the interpreter identity
the plugin reports, so the test needs no second Python installed.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

# The repo guard requires this mark on every module that starts a pytest subprocess.
pytestmark = pytest.mark.usefixtures('utf8_child_output')

PRETEND_MINOR_VARIABLE = 'PRETEND_PYTHON_MINOR'

SOURCE = """\
def is_new(version):
    return version >= (3, 14)
"""

TEST = """\
from ver import is_new


def test_is_new():
    assert is_new((3, 14))
    assert not is_new((3, 13))
"""

PYPROJECT = """\
[tool.pytest.ini_options]
pythonpath = ["src"]

[tool.pytest-gremlins]
paths = ["src"]
"""

CONFTEST = f"""\
import dataclasses
import os

from pytest_gremlins.cache import versions

_real = versions.current_interpreter_identity


def _pretending():
    identity = _real()
    minor = os.environ.get({PRETEND_MINOR_VARIABLE!r})
    if minor is None:
        return identity
    return dataclasses.replace(identity, version=(3, int(minor), 0, 'final', 0))


versions.current_interpreter_identity = _pretending
"""

CACHE_LINE = re.compile(r'Cache: (\d+) hits, (\d+) misses')


@pytest.fixture(autouse=True)
def project(pytester: pytest.Pytester, utf8_child_output: None, monkeypatch: pytest.MonkeyPatch) -> Path:
    del utf8_child_output
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
    pytester.makefile('.toml', pyproject=PYPROJECT)
    pytester.makepyfile(**{'src/ver': SOURCE, 'test_ver': TEST})
    pytester.makeconftest(CONFTEST)
    return pytester.path


def _cache_counts(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, minor: str) -> tuple[int, int]:
    monkeypatch.setenv(PRETEND_MINOR_VARIABLE, minor)
    run = pytester.runpytest_subprocess('--gremlins', '--gremlin-cache', '-p', 'no:cacheprovider')
    match = CACHE_LINE.search(run.stdout.str())
    if match is None:
        pytest.fail(f'run printed no cache line (exit {run.ret}):\n{run.stdout.str()}\n{run.stderr.str()}')
    return int(match.group(1)), int(match.group(2))


@pytest.mark.medium
class DescribeTheCacheAcrossPythonVersions:
    def it_retests_every_gremlin_under_another_python(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _cache_counts(pytester, monkeypatch, '13')

        hits, _misses = _cache_counts(pytester, monkeypatch, '14')

        assert hits == 0

    def it_reads_every_gremlin_from_the_cache_under_the_same_python(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _cache_counts(pytester, monkeypatch, '13')

        _hits, misses = _cache_counts(pytester, monkeypatch, '13')

        assert misses == 0

    def it_reads_every_gremlin_again_when_the_first_python_returns(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        first_run_misses = _cache_counts(pytester, monkeypatch, '13')[1]
        _cache_counts(pytester, monkeypatch, '14')

        assert _cache_counts(pytester, monkeypatch, '13') == (first_run_misses, 0)
