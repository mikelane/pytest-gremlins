"""Pooled gremlins are forked from one warm template per worker, and no template outlives the run (#1326).

Each gremlin run of the project's test records its own pid, its parent and its parent's parent and command line,
so the test can tell a gremlin forked from a template (whose command line carries the template flag) from one
started fresh. Every process a run starts inherits a marker variable, so any process left behind afterwards shows
up in the process list.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import uuid

import pytest

from pytest_gremlins.parallel.fork_server import (
    FORK_SERVER_ENV_VAR,
    FORK_SERVER_FLAG,
)
from tests.integration._helpers import verdicts
from tests.process_helpers import (
    kill_all_quietly,
    kill_process_group,
    wait_for_file,
    wait_until_no_process_has_env_marker,
)

pytestmark = [
    pytest.mark.usefixtures('utf8_child_output'),
    pytest.mark.skipif(not hasattr(os, 'fork'), reason='templates are forked; Windows runs every gremlin fresh'),
]

HARD_DEADLINE_SECONDS = 180
_MARKER_NAME = 'GREMLINS_1326_RUN_MARKER'

_TARGET = """
def classify(a, b):
    if a > b:
        return a - b
    if a == b:
        return 0
    return b + a
"""

_RECORDING_TEST = """
import json
import os
import subprocess
import time

import sample


def _ps(field, pid):
    return subprocess.run(['ps', '-o', field + '=', '-p', str(pid)], capture_output=True, text=True).stdout.strip()


def _record():
    parent = os.getppid()
    record = {{
        'pid': os.getpid(),
        'parent': parent,
        'parent_is_template': {template_flag!r} in _ps('command', parent),
        'grandparent': int(_ps('ppid', parent)),
    }}
    runs = {runs_dir!r}
    with open(os.path.join(runs, str(os.getpid()) + '.json'), 'w') as out:
        json.dump(record, out)


def test_classify():
    if os.environ.get('ACTIVE_GREMLIN', 'NONE') != 'NONE':
        _record()
        {gremlin_action}
    assert sample.classify(3, 1) == 2
    assert sample.classify(2, 2) == 0
    assert sample.classify(1, 3) == 4
"""

_SLEEP_FOREVER = 'time.sleep(600)'
_KILL_POOL_WORKER_ONCE = """try:
            os.close(os.open({once!r}, os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            pass
        else:
            parent = os.getppid()
            worker = int(_ps('ppid', parent)) if {template_flag!r} in _ps('command', parent) else parent
            os.kill(worker, 9)
            time.sleep(600)"""


def _project(pytester: pytest.Pytester, tmp_path: Path, gremlin_action: str = 'pass') -> Path:
    runs = tmp_path / 'runs'
    runs.mkdir()
    pytester.makepyfile(sample=_TARGET)
    pytester.makepyfile(
        test_sample=_RECORDING_TEST.format(
            template_flag=FORK_SERVER_FLAG, runs_dir=str(runs), gremlin_action=gremlin_action
        )
    )
    return runs


def _records(runs: Path) -> list[dict[str, object]]:
    return [json.loads(path.read_text()) for path in sorted(runs.glob('*.json'))]


def _gremlin_args(workers: int = 2) -> list[str]:
    return [
        '--gremlins',
        '--gremlin-targets=sample.py',
        '--gremlin-parallel',
        f'--gremlin-workers={workers}',
        '--gremlin-mutant-timeout=600',
        '-p',
        'no:cacheprovider',
    ]


def _leftovers(marker: str) -> list[int]:
    leftover = wait_until_no_process_has_env_marker(marker)
    kill_all_quietly(leftover)
    return leftover


@pytest.fixture
def run_marker(monkeypatch: pytest.MonkeyPatch) -> str:
    value = uuid.uuid4().hex
    monkeypatch.setenv(_MARKER_NAME, value)
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
    return f'{_MARKER_NAME}={value}'


@pytest.mark.medium
class DescribeAPooledRun:
    def it_forks_every_gremlin_from_one_template_per_worker(
        self, pytester_with_markers: pytest.Pytester, tmp_path: Path, run_marker: str
    ) -> None:
        runs = _project(pytester_with_markers, tmp_path)

        result = pytester_with_markers.runpytest_subprocess(*_gremlin_args(), timeout=HARD_DEADLINE_SECONDS)

        records = _records(runs)
        templates_by_worker: dict[object, set[object]] = {}
        for record in records:
            templates_by_worker.setdefault(record['grandparent'], set()).add(record['parent'])
        assert len(records) > 2, result.stdout.str()
        assert all(record['parent_is_template'] for record in records), records
        assert all(len(templates) == 1 for templates in templates_by_worker.values()), templates_by_worker
        assert 1 <= len(templates_by_worker) <= 2
        assert _leftovers(run_marker) == []

    def it_starts_every_gremlin_fresh_when_the_switch_is_off(
        self,
        pytester_with_markers: pytest.Pytester,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        run_marker: str,
    ) -> None:
        monkeypatch.setenv(FORK_SERVER_ENV_VAR, '0')
        runs = _project(pytester_with_markers, tmp_path)

        pytester_with_markers.runpytest_subprocess(*_gremlin_args(), timeout=HARD_DEADLINE_SECONDS)

        records = _records(runs)
        assert records
        assert not any(record['parent_is_template'] for record in records), records
        assert _leftovers(run_marker) == []

    def it_starts_every_gremlin_fresh_in_a_sequential_run(
        self, pytester_with_markers: pytest.Pytester, tmp_path: Path, run_marker: str
    ) -> None:
        runs = _project(pytester_with_markers, tmp_path)

        pytester_with_markers.runpytest_subprocess(
            '--gremlins', '--gremlin-targets=sample.py', '-p', 'no:cacheprovider', timeout=HARD_DEADLINE_SECONDS
        )

        records = _records(runs)
        assert records
        assert not any(record['parent_is_template'] for record in records), records
        assert _leftovers(run_marker) == []


@pytest.mark.medium
class DescribeARunThatEndsEarly:
    def it_leaves_no_process_behind_after_a_ctrl_c(
        self, pytester_with_markers: pytest.Pytester, tmp_path: Path, run_marker: str
    ) -> None:
        runs = _project(pytester_with_markers, tmp_path, gremlin_action=_SLEEP_FOREVER)
        run = pytester_with_markers.popen(
            [sys.executable, '-m', 'pytest', *_gremlin_args()],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            _wait_until_a_gremlin_runs(runs)
            os.killpg(run.pid, signal.SIGINT)  # what a terminal sends the foreground process group on Ctrl-C
            run.wait(timeout=HARD_DEADLINE_SECONDS)
        finally:
            kill_process_group(run.pid)
            run.wait()

        assert _records(runs)[0]['parent_is_template']
        assert _leftovers(run_marker) == []

    @pytest.mark.parametrize(('fork_server_setting', 'started_as_template'), [('1', True), ('0', False)])
    def it_leaves_no_process_behind_when_a_pool_worker_is_killed(
        self,
        *,
        pytester_with_markers: pytest.Pytester,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        run_marker: str,
        fork_server_setting: str,
        started_as_template: bool,
    ) -> None:
        monkeypatch.setenv(FORK_SERVER_ENV_VAR, fork_server_setting)
        action = _KILL_POOL_WORKER_ONCE.format(once=str(tmp_path / 'killed-once'), template_flag=FORK_SERVER_FLAG)
        runs = _project(pytester_with_markers, tmp_path, gremlin_action=action)

        result = pytester_with_markers.runpytest_subprocess(*_gremlin_args(workers=1), timeout=HARD_DEADLINE_SECONDS)

        output = result.stdout.str() + result.stderr.str()
        assert verdicts(output)['Error'] > 0, output
        assert _records(runs)[0]['parent_is_template'] is started_as_template
        assert _leftovers(run_marker) == []


def _wait_until_a_gremlin_runs(runs: Path) -> None:
    deadline = time.monotonic() + HARD_DEADLINE_SECONDS
    while not any(runs.glob('*.json')):
        if time.monotonic() > deadline:
            pytest.fail('no gremlin started')
        time.sleep(0.1)
    wait_for_file(next(runs.glob('*.json')))
