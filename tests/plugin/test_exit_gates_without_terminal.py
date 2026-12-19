"""The exit-status gates decide in ``pytest_sessionfinish``, so they hold without the terminal reporter (issue #1204).

Every test drives a real ``pytest --gremlins`` run in a child process. With ``-p no:terminal`` pytest never calls
``pytest_terminal_summary``, so a gate that lives there neither fails the run nor prints anything.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_COMMON_ARGS = ('--gremlins', '--gremlin-targets=sample.py', '-p', 'no:cacheprovider')

_PARDONED_SAMPLE = """
def add(a, b):
    return a + b  # gremlin: pardon[equivalent] addition is equivalent here
"""

_PARDONED_TEST = """
from sample import add


def test_add():
    assert add(2, 3) == 5
"""

_PARDONED_AND_ERRORING_SAMPLE = """
def is_positive(x):
    return x > 0


def add(a, b):
    return a + b  # gremlin: pardon[equivalent] addition is equivalent here
"""

_PARDONED_AND_ERRORING_TEST = """
import os

import pytest
from sample import add, is_positive


def test_is_positive():
    if os.environ.get('ACTIVE_GREMLIN'):
        pytest.exit('stop', returncode=3)
    assert is_positive(1) is True


def test_add():
    assert add(2, 3) == 5
"""

_ERRORING_SAMPLE = """
def is_positive(x):
    return x > 0
"""

_ERRORING_TEST = """
import os

import pytest
from sample import is_positive


def test_is_positive():
    if os.environ.get('ACTIVE_GREMLIN'):
        pytest.exit('stop', returncode=3)
    assert is_positive(1) is True
"""

_PARDONED_FILES = {'sample': _PARDONED_SAMPLE, 'test_sample': _PARDONED_TEST}
_ERRORING_FILES = {'sample': _ERRORING_SAMPLE, 'test_sample': _ERRORING_TEST}
_BOTH_FILES = {'sample': _PARDONED_AND_ERRORING_SAMPLE, 'test_sample': _PARDONED_AND_ERRORING_TEST}


def _run(pytester: pytest.Pytester, files: dict[str, str], *args: str) -> pytest.RunResult:
    pytester.makepyfile(**files)
    return pytester.runpytest_subprocess(*_COMMON_ARGS, *args)


@pytest.mark.medium
class DescribeGatesWithoutTheTerminalReporter:
    """A failing gate exits non-zero and says which gate failed on stderr, whatever the terminal reporter does."""

    @pytest.mark.parametrize(
        ('files', 'gate_args', 'expected_stderr'),
        [
            pytest.param(_PARDONED_FILES, ('--strict-pardons',), '--strict-pardons', id='strict-pardons'),
            pytest.param(_PARDONED_FILES, ('--max-pardons=0',), '--max-pardons=0', id='max-pardons'),
            pytest.param(
                _PARDONED_FILES, ('--gremlin-max-pardons-pct=0',), 'exceed the 0.0% limit', id='max-pardons-pct'
            ),
            pytest.param(
                _ERRORING_FILES, ('--gremlin-min-completeness-pct=50',), 'Completeness gate failed', id='completeness'
            ),
        ],
    )
    def it_exits_non_zero_and_names_the_failed_gate_on_stderr(
        self,
        pytester_with_markers: pytest.Pytester,
        files: dict[str, str],
        gate_args: tuple[str, ...],
        expected_stderr: str,
    ) -> None:
        result = _run(pytester_with_markers, files, '-p', 'no:terminal', *gate_args)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        assert expected_stderr in result.stderr.str()

    def it_exits_zero_and_prints_nothing_when_no_gate_fails(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _PARDONED_FILES, '-p', 'no:terminal', '--max-pardons=5')

        assert result.ret == pytest.ExitCode.OK
        assert 'gate' not in result.stderr.str().lower()


@pytest.mark.medium
class DescribeEveryFailingGateIsPrinted:
    """A run that fails a pardon gate and the completeness gate prints both gates' lines."""

    _GATES = ('--max-pardons=0', '--gremlin-min-completeness-pct=50')

    def it_prints_both_lines_with_the_terminal_reporter(self, pytester_with_markers: pytest.Pytester) -> None:
        result = _run(pytester_with_markers, _BOTH_FILES, *self._GATES)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        output = result.stdout.str()
        assert 'Max pardons exceeded' in output
        assert 'Completeness gate failed' in output

    def it_prints_both_lines_to_stderr_without_the_terminal_reporter(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        result = _run(pytester_with_markers, _BOTH_FILES, '-p', 'no:terminal', *self._GATES)

        assert result.ret == pytest.ExitCode.TESTS_FAILED
        errors = result.stderr.str()
        assert 'Max pardons exceeded' in errors
        assert 'Completeness gate failed' in errors
