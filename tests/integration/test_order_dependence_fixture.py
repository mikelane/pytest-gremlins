"""A real kill is told apart from a failure that only test order causes (issue #1288, part of epic #1210).

``tests/fixtures/order_dependence_sample`` has two gremlins. The ``+`` in ``add`` is killed by a test that checks the
sum. The ``==`` in ``is_at_limit`` is selected only for the test that reads a limit another test set, so that test fails
whenever it runs without the other, with the mutation off too. The failure comes from the selection, not the mutant.

Until the confirm-kill hook lands (#1286), the second gremlin is reported as zapped and the cache keeps that verdict, so
the assertions that need it to be a non-kill are strict xfails: they start failing the day the hook works.
"""

from __future__ import annotations

import json
from pathlib import Path
import shutil

import pytest

# The repo guard requires this mark on every module that starts a pytest subprocess.
pytestmark = pytest.mark.usefixtures('utf8_child_output')

FIXTURE_DIRECTORY = Path(__file__).resolve().parents[1] / 'fixtures' / 'order_dependence_sample'
REAL_KILL_OPERATOR = 'arithmetic'
ORDER_DEPENDENT_OPERATOR = 'comparison'
# The sample has exactly two gremlins, so a warm run reads both from the cache.
CACHE_HIT_LINE = 'Cache: 2 hits, 0 misses'

needs_confirm_kill_hook = pytest.mark.xfail(
    raises=AssertionError,
    strict=True,
    reason='#1286: without the confirm-kill hook a failure that test order causes is reported as a kill',
)


def _results(project: Path) -> list[dict[str, str]]:
    report = json.loads(Path(project, 'coverage', 'gremlins', 'gremlins.json').read_text(encoding='utf-8'))
    return [{key: str(value) for key, value in entry.items()} for entry in report['results']]


def _statuses_by_operator(project: Path) -> dict[str, str]:
    return {entry['operator']: entry['status'] for entry in _results(project)}


def _run_gremlins(pytester: pytest.Pytester) -> pytest.RunResult:
    # The child inherits PYTHONIOENCODING from the autouse project fixture, which runs before cold_run and warm_run.
    # pytest.fail raises Failed, not AssertionError, so a crashed run is never mistaken for the expected xfail.
    run = pytester.runpytest_subprocess('--gremlins', '--gremlin-cache', '-p', 'no:cacheprovider')
    if run.ret != 0:
        pytest.fail(f'gremlins run exited {run.ret}:\n{run.stdout.str()}\n{run.stderr.str()}')
    return run


@pytest.fixture(autouse=True)
def project(pytester: pytest.Pytester, utf8_child_output: None) -> Path:
    # The mark above satisfies the guard; this dependency orders the setup, because a mark applies after the
    # class-level cold_run fixture has already started the child.
    del utf8_child_output
    shutil.copytree(FIXTURE_DIRECTORY, pytester.path, dirs_exist_ok=True)
    return pytester.path


@pytest.fixture
def cold_run(pytester: pytest.Pytester) -> pytest.RunResult:
    return _run_gremlins(pytester)


@pytest.fixture
def warm_run(pytester: pytest.Pytester) -> pytest.RunResult:
    _run_gremlins(pytester)
    result = _run_gremlins(pytester)
    if not any(line.startswith('Cache:') for line in result.outlines):
        pytest.fail(f'warm run printed no cache line:\n{result.stdout.str()}')
    return result


@pytest.mark.medium
@pytest.mark.usefixtures('cold_run')
class DescribeAColdRunOnTheOrderDependenceSample:
    def it_exits_zero(self, cold_run: pytest.RunResult) -> None:
        assert cold_run.ret == 0

    def it_reports_one_gremlin_for_each_operator(self, project: Path) -> None:
        assert sorted(entry['operator'] for entry in _results(project)) == [
            REAL_KILL_OPERATOR,
            ORDER_DEPENDENT_OPERATOR,
        ]

    def it_zaps_the_gremlin_a_test_really_kills(self, project: Path) -> None:
        assert _statuses_by_operator(project)[REAL_KILL_OPERATOR] == 'zapped'

    @needs_confirm_kill_hook
    def it_does_not_count_the_order_dependent_gremlin_as_zapped(self, project: Path) -> None:
        assert _statuses_by_operator(project)[ORDER_DEPENDENT_OPERATOR] != 'zapped'


@pytest.mark.medium
@pytest.mark.usefixtures('warm_run')
class DescribeARerunWithTheCacheOnTheOrderDependenceSample:
    def it_reads_both_gremlins_from_the_cache(self, warm_run: pytest.RunResult) -> None:
        warm_run.stdout.fnmatch_lines([CACHE_HIT_LINE + '*'])

    def it_still_zaps_the_gremlin_a_test_really_kills(self, project: Path) -> None:
        assert _statuses_by_operator(project)[REAL_KILL_OPERATOR] == 'zapped'

    @needs_confirm_kill_hook
    def it_does_not_count_the_order_dependent_gremlin_as_zapped_from_the_cache(self, project: Path) -> None:
        assert _statuses_by_operator(project)[ORDER_DEPENDENT_OPERATOR] != 'zapped'
