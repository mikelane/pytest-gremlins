"""A gremlin whose pool worker crashed is reported as ERROR but never cached (issue #981).

The project's test kills the pool worker that launched it the first time a gremlin runs, the way an OOM kill would.
That worker is the test's parent, or, when the gremlin was forked from the worker's warm template (#1326), the
template's parent. The executor then fails the gremlins in flight with ``BrokenProcessPool``. Those ERRORs come
from the crash, not from running the gremlin's tests, so the next run, which does not crash, must test the
gremlins again rather than replay the ERRORs from the cache.
"""

from __future__ import annotations

from contextlib import closing
import json
import sqlite3
import sys
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.parallel.fork_server import (
    FORK_SERVER_ENV_VAR,
    FORK_SERVER_FLAG,
)
from tests.integration._helpers import verdicts

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = [
    pytest.mark.usefixtures('utf8_child_output'),
    pytest.mark.skipif(sys.platform == 'win32', reason='the project kills its parent with a POSIX signal'),
]

HARD_DEADLINE_SECONDS = 180

_TARGET = """
def is_larger(a, b):
    return a > b
"""

_TEST_THAT_KILLS_ITS_WORKER_ONCE = """
import os
import signal
import subprocess

import sample

_MARKER = {marker!r}
_TEMPLATE_FLAG = {template_flag!r}


def _ps(field, pid):
    return subprocess.run(['ps', '-o', field + '=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()


def _pool_worker_pid():
    parent = os.getppid()
    if _TEMPLATE_FLAG in _ps('command', parent):
        return int(_ps('ppid', parent)), 'forked'
    return parent, 'fresh'


def test_larger():
    if os.environ.get('ACTIVE_GREMLIN', 'NONE') != 'NONE':
        try:
            marker = os.open(_MARKER, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            pass
        else:
            worker, started_as = _pool_worker_pid()
            os.write(marker, started_as.encode())
            os.close(marker)
            os.kill(worker, signal.SIGKILL)
    assert sample.is_larger(2, 1)
    assert not sample.is_larger(1, 2)
"""


def _cached_statuses(project: Path) -> list[str]:
    database = project / '.gremlins_cache' / 'results.db'
    with closing(sqlite3.connect(f'file:{database}?mode=ro', uri=True)) as connection:
        rows = connection.execute('SELECT result_json FROM results').fetchall()
    return [json.loads(result_json)['status'] for (result_json,) in rows]


def _run_gremlins(pytester: pytest.Pytester) -> pytest.RunResult:
    return pytester.runpytest_subprocess(
        '--gremlins',
        '--gremlin-targets=sample.py',
        '--gremlin-parallel',
        '--gremlin-workers=1',
        '--gremlin-cache',
        '-p',
        'no:cacheprovider',
        timeout=HARD_DEADLINE_SECONDS,
    )


@pytest.mark.medium
class DescribeACrashedPoolWorker:
    @pytest.mark.parametrize(('fork_server_setting', 'started_as'), [('1', 'forked'), ('0', 'fresh')])
    def it_reports_the_crash_as_an_error_and_tests_the_gremlins_again_next_run(
        self,
        pytester_with_markers: pytest.Pytester,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        fork_server_setting: str,
        started_as: str,
    ) -> None:
        monkeypatch.setenv(FORK_SERVER_ENV_VAR, fork_server_setting)
        crashed_once = tmp_path / 'crashed-once'
        pytester_with_markers.makepyfile(sample=_TARGET)
        pytester_with_markers.makepyfile(
            test_sample=_TEST_THAT_KILLS_ITS_WORKER_ONCE.format(
                marker=str(crashed_once), template_flag=FORK_SERVER_FLAG
            )
        )

        first = _run_gremlins(pytester_with_markers)
        first_output = first.stdout.str() + first.stderr.str()
        assert crashed_once.exists(), 'no worker was killed: the test did not exercise a crash'
        assert crashed_once.read_text() == started_as
        assert verdicts(first_output)['Error'] > 0, first_output

        second = _run_gremlins(pytester_with_markers)

        second_output = second.stdout.str() + second.stderr.str()
        counts = verdicts(second_output)
        assert counts['Error'] == 0, second_output
        assert counts['Zapped'] > 0, second_output
        assert 'error' not in _cached_statuses(pytester_with_markers.path)
