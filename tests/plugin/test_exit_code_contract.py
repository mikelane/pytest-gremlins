"""Contract: the exit code of every kind of ``--gremlins`` run, with and without the terminal reporter and xdist.

CI pipelines branch on the exit code, so each path is pinned here by its exact value. A new exit path, or a changed
code on an old one, fails one of these rows and has to be a deliberate, documented change
(``docs/guide/exit-codes.md``).

This file pins only the exit code and the printed reason for each path. The mechanics of each gate are tested in the
per-feature files (``test_min_completeness_gate.py``, ``test_exit_gates_without_terminal.py`` and
``test_invalid_toml_usage_error.py``).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

import pytest

pytest.importorskip('xdist')

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_COMMON_ARGS = ('--gremlins', '--gremlin-targets=sample.py', '-p', 'no:cacheprovider')

_COMPARISON_SAMPLE = 'def is_positive(x):\n    return x > 0\n'
_KILLING_TEST = (
    'from sample import is_positive\n'
    '\n'
    '\n'
    'def test_is_positive():\n'
    '    assert is_positive(1) is True\n'
    '    assert is_positive(0) is False\n'
    '    assert is_positive(-1) is False\n'
)
_SURVIVING_TEST = 'from sample import is_positive\n\n\ndef test_is_positive():\n    assert is_positive(1) is True\n'
_ERRORING_TEST = (
    'import os\n'
    '\n'
    'import pytest\n'
    'from sample import is_positive\n'
    '\n'
    '\n'
    'def test_is_positive():\n'
    "    if os.environ.get('ACTIVE_GREMLIN'):\n"
    "        pytest.exit('stop', returncode=3)\n"
    '    assert is_positive(1) is True\n'
)
_PARDONED_SAMPLE = 'def add(a, b):\n    return a + b  # gremlin: pardon[equivalent] addition is equivalent here\n'
_PARDONED_TEST = 'from sample import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n'
_FAILING_TEST = 'from sample import is_positive\n\n\ndef test_is_positive():\n    assert is_positive(1) is False\n'
_UNIMPORTABLE_TEST = 'import module_that_does_not_exist\n\n\ndef test_never_collected():\n    pass\n'
_ABORTING_TEST = (
    'import pytest\n\n\ndef test_aborts_the_baseline():\n    pytest.exit("stop the baseline", returncode=3)\n'
)
_TEST_FILE_WITHOUT_TESTS = 'x = 1\n'
_INTERRUPTED_TEST = 'def test_interrupted_by_the_user():\n    raise KeyboardInterrupt\n'
_BROKEN_CONFTEST = 'raise RuntimeError("conftest cannot be imported")\n'


def _test_that_exits_the_baseline_with(returncode: int) -> str:
    return (
        f'import pytest\n\n\ndef test_exits_the_baseline():\n    pytest.exit("stop early", returncode={returncode})\n'
    )


XdistMode = Literal['serial', 'xdist']


def _same_code_in_serial_and_xdist(code: pytest.ExitCode) -> Mapping[XdistMode, pytest.ExitCode]:
    return {'serial': code, 'xdist': code}


@dataclass(frozen=True)
class ExitPath:
    """One kind of run: the project files it runs on, the extra options it gets and the code it must exit with."""

    sample_source: str
    test_source: str
    args: tuple[str, ...]
    expected_by_mode: Mapping[XdistMode, pytest.ExitCode]
    # Text the run prints (stdout or stderr, terminal reporter on or off) to say why it exited, so a row cannot pass
    # on the right code from the wrong path. Empty for the runs that exit 0: they print nothing in every mode.
    reason: str = ''
    conftest_source: str = ''


_OK = _same_code_in_serial_and_xdist(pytest.ExitCode.OK)
_FAILED = _same_code_in_serial_and_xdist(pytest.ExitCode.TESTS_FAILED)
_USAGE = _same_code_in_serial_and_xdist(pytest.ExitCode.USAGE_ERROR)

PASSING_RUN = ExitPath(_COMPARISON_SAMPLE, _KILLING_TEST, (), _OK)
SURVIVORS_RUN = ExitPath(_COMPARISON_SAMPLE, _SURVIVING_TEST, (), _OK)
ALL_ERRORED_RUN = ExitPath(_COMPARISON_SAMPLE, _ERRORING_TEST, (), _OK)
COMPLETENESS_GATE_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _ERRORING_TEST,
    ('--gremlin-min-completeness-pct=50',),
    _FAILED,
    reason='Completeness gate failed: 0.0% of eligible gremlins reached a verdict (0 of 5)',
)
STRICT_PARDONS_RUN = ExitPath(
    _PARDONED_SAMPLE,
    _PARDONED_TEST,
    ('--strict-pardons',),
    _FAILED,
    reason='--strict-pardons: 2 pardoned gremlins exist',
)
MAX_PARDONS_RUN = ExitPath(
    _PARDONED_SAMPLE,
    _PARDONED_TEST,
    ('--max-pardons=0',),
    _FAILED,
    reason='--max-pardons=0 exceeded',
)
MAX_PARDONS_PCT_RUN = ExitPath(
    _PARDONED_SAMPLE,
    _PARDONED_TEST,
    ('--gremlin-max-pardons-pct=0',),
    _FAILED,
    reason='Pardoned gremlins (100.0%) exceed the 0.0% limit',
)
FAILING_BASELINE_RUN = ExitPath(_COMPARISON_SAMPLE, _FAILING_TEST, (), _FAILED, reason='1 baseline test(s) failed')
# pytest-xdist reports a collection error as exit 1, not pytest's own 2, with or without --gremlins.
COLLECTION_ERROR_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _UNIMPORTABLE_TEST,
    (),
    {'serial': pytest.ExitCode.INTERRUPTED, 'xdist': pytest.ExitCode.TESTS_FAILED},
    reason='test collection failed (1 error(s))',
)
ABORTED_BASELINE_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _ABORTING_TEST,
    (),
    _same_code_in_serial_and_xdist(pytest.ExitCode.INTERNAL_ERROR),
    reason='the baseline run ended with exit code 3',
)
NO_TESTS_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _TEST_FILE_WITHOUT_TESTS,
    (),
    _same_code_in_serial_and_xdist(pytest.ExitCode.NO_TESTS_COLLECTED),
    reason='no tests were collected',
)
INTERRUPTED_BASELINE_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _INTERRUPTED_TEST,
    (),
    _same_code_in_serial_and_xdist(pytest.ExitCode.INTERRUPTED),
    reason='baseline test session was interrupted; rerun it to completion first',
)
EXIT_2_BASELINE_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _test_that_exits_the_baseline_with(2),
    (),
    _same_code_in_serial_and_xdist(pytest.ExitCode.INTERRUPTED),
    reason='baseline test session was interrupted; rerun it to completion first',
)
EXIT_4_BASELINE_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _test_that_exits_the_baseline_with(4),
    (),
    _USAGE,
    reason='skipping mutation testing because pytest reported a usage error (exit 4)',
)
COLLECT_ONLY_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _KILLING_TEST,
    ('--collect-only',),
    _OK,
    reason='--collect-only detected, skipping mutation testing',
)
# pytest-xdist itself crashes on pytest.exit(returncode=0 or 1) inside a test (INTERNALERROR, exit 3, an
# `assert not crashitem` in xdist's dsession.py), with or without --gremlins. That is pytest-xdist behavior that
# pytest-gremlins does not promise: it is pinned here only so that we notice when a fixed xdist release changes it,
# and then the row is updated without an upgrade note.
_XDIST_CRASH = pytest.ExitCode.INTERNAL_ERROR
EXIT_0_BASELINE_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _test_that_exits_the_baseline_with(0),
    (),
    {'serial': pytest.ExitCode.OK, 'xdist': _XDIST_CRASH},
    reason='stopped early (pytest.exit)',
)
EXIT_1_BASELINE_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _test_that_exits_the_baseline_with(1),
    (),
    {'serial': pytest.ExitCode.TESTS_FAILED, 'xdist': _XDIST_CRASH},
    reason='stopped early (pytest.exit)',
)
BROKEN_CONFTEST_RUN = ExitPath(_COMPARISON_SAMPLE, _KILLING_TEST, (), _USAGE, conftest_source=_BROKEN_CONFTEST)
INVALID_OPTION_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _KILLING_TEST,
    ('--gremlin-max-pardons-pct=150',),
    _USAGE,
    reason='--gremlin-max-pardons-pct must be between 0 and 100, got 150.0',
)
REMOVED_EXECUTOR_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _KILLING_TEST,
    ('--gremlin-executor=fork',),
    _USAGE,
    reason='--gremlin-executor=fork was removed',
)

_ROWS = (
    ('pass', PASSING_RUN),
    ('survivors-do-not-fail', SURVIVORS_RUN),
    ('all-errored-without-a-gate', ALL_ERRORED_RUN),
    ('too-few-verdicts', COMPLETENESS_GATE_RUN),
    ('strict-pardons', STRICT_PARDONS_RUN),
    ('max-pardons-count', MAX_PARDONS_RUN),
    ('max-pardons-percentage', MAX_PARDONS_PCT_RUN),
    ('failing-baseline', FAILING_BASELINE_RUN),
    ('collection-error', COLLECTION_ERROR_RUN),
    ('aborted-baseline', ABORTED_BASELINE_RUN),
    ('no-tests-collected', NO_TESTS_RUN),
    ('interrupted-baseline', INTERRUPTED_BASELINE_RUN),
    ('pytest-exit-2-in-baseline', EXIT_2_BASELINE_RUN),
    ('pytest-exit-4-in-baseline', EXIT_4_BASELINE_RUN),
    ('collect-only', COLLECT_ONLY_RUN),
    ('pytest-exit-0-in-baseline', EXIT_0_BASELINE_RUN),
    ('pytest-exit-1-in-baseline', EXIT_1_BASELINE_RUN),
    ('conftest-import-error', BROKEN_CONFTEST_RUN),
    ('invalid-option', INVALID_OPTION_RUN),
    ('removed-executor', REMOVED_EXECUTOR_RUN),
)
EXIT_PATHS = [pytest.param(path, id=name) for name, path in _ROWS]
REASONED_EXIT_PATHS = [pytest.param(path, id=name) for name, path in _ROWS if path.reason]
TERMINAL_MODES = [
    pytest.param((), id='terminal-on'),
    pytest.param(('-p', 'no:terminal'), id='terminal-off'),
]
XDIST_MODES = [
    pytest.param('serial', (), id='serial'),
    pytest.param('xdist', ('-n', '2'), id='xdist'),
]


@pytest.mark.medium
class DescribeExitCodeContract:
    """Every path a ``--gremlins`` run can take ends with one exact exit code, whatever the reporter or xdist do."""

    @pytest.mark.parametrize('exit_path', EXIT_PATHS)
    @pytest.mark.parametrize('terminal_args', TERMINAL_MODES)
    @pytest.mark.parametrize(('xdist_mode', 'xdist_args'), XDIST_MODES)
    def it_exits_with_the_pinned_code(
        self,
        pytester_with_markers: pytest.Pytester,
        exit_path: ExitPath,
        terminal_args: tuple[str, ...],
        xdist_mode: XdistMode,
        xdist_args: tuple[str, ...],
    ) -> None:
        pytester_with_markers.makepyfile(
            sample=exit_path.sample_source, test_sample=exit_path.test_source, conftest=exit_path.conftest_source
        )

        result = pytester_with_markers.runpytest_subprocess(*_COMMON_ARGS, *exit_path.args, *terminal_args, *xdist_args)

        assert result.ret == exit_path.expected_by_mode[xdist_mode]

    @pytest.mark.parametrize('exit_path', REASONED_EXIT_PATHS)
    @pytest.mark.parametrize('terminal_args', TERMINAL_MODES)
    def it_says_why_it_exited_in_its_output(
        self,
        pytester_with_markers: pytest.Pytester,
        exit_path: ExitPath,
        terminal_args: tuple[str, ...],
    ) -> None:
        pytester_with_markers.makepyfile(
            sample=exit_path.sample_source, test_sample=exit_path.test_source, conftest=exit_path.conftest_source
        )

        result = pytester_with_markers.runpytest_subprocess(*_COMMON_ARGS, *exit_path.args, *terminal_args)

        output = '\n'.join([*result.outlines, *result.errlines])
        assert exit_path.reason in output
