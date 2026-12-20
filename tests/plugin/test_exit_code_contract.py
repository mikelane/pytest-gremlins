"""Contract: the exit code of every kind of ``--gremlins`` run, with and without the terminal reporter and xdist.

CI pipelines branch on the exit code, so each path is pinned here by its exact value. A new exit path, or a changed
code on an old one, fails one of these rows and has to be a deliberate, documented change
(``docs/guide/exit-codes.md``).
"""

from __future__ import annotations

from dataclasses import dataclass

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
_NO_TESTS = 'x = 1\n'


def _everywhere(code: pytest.ExitCode) -> dict[str, pytest.ExitCode]:
    return {'serial': code, 'xdist': code}


@dataclass(frozen=True)
class ExitPath:
    """One kind of run: the project files it runs on, the extra options it gets and the code it must exit with."""

    sample: str
    test: str
    args: tuple[str, ...]
    expected: dict[str, pytest.ExitCode]
    # Text the run prints (stdout or stderr, terminal reporter on or off) to say why it exited, so a row cannot pass
    # on the right code from the wrong path. Empty for the runs that exit 0: they print nothing in every mode.
    reason: str = ''


_OK = _everywhere(pytest.ExitCode.OK)
_FAILED = _everywhere(pytest.ExitCode.TESTS_FAILED)
_USAGE = _everywhere(pytest.ExitCode.USAGE_ERROR)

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
    _everywhere(pytest.ExitCode.INTERNAL_ERROR),
    reason='the baseline run ended with exit code 3',
)
NO_TESTS_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _NO_TESTS,
    (),
    _everywhere(pytest.ExitCode.NO_TESTS_COLLECTED),
    reason='no tests were collected',
)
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
    ('max-pardons', MAX_PARDONS_RUN),
    ('max-pardons-pct', MAX_PARDONS_PCT_RUN),
    ('failing-baseline', FAILING_BASELINE_RUN),
    ('collection-error', COLLECTION_ERROR_RUN),
    ('aborted-baseline', ABORTED_BASELINE_RUN),
    ('no-tests-collected', NO_TESTS_RUN),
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
        xdist_mode: str,
        xdist_args: tuple[str, ...],
    ) -> None:
        pytester_with_markers.makepyfile(sample=exit_path.sample, test_sample=exit_path.test)

        result = pytester_with_markers.runpytest_subprocess(*_COMMON_ARGS, *exit_path.args, *terminal_args, *xdist_args)

        assert result.ret == exit_path.expected[xdist_mode]

    @pytest.mark.parametrize('exit_path', REASONED_EXIT_PATHS)
    @pytest.mark.parametrize('terminal_args', TERMINAL_MODES)
    def it_says_why_it_exited_in_its_output(
        self,
        pytester_with_markers: pytest.Pytester,
        exit_path: ExitPath,
        terminal_args: tuple[str, ...],
    ) -> None:
        pytester_with_markers.makepyfile(sample=exit_path.sample, test_sample=exit_path.test)

        result = pytester_with_markers.runpytest_subprocess(*_COMMON_ARGS, *exit_path.args, *terminal_args)

        output = '\n'.join([*result.outlines, *result.errlines])
        assert exit_path.reason in output
