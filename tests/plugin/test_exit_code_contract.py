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


PASSING_RUN = ExitPath(_COMPARISON_SAMPLE, _KILLING_TEST, (), _everywhere(pytest.ExitCode.OK))
SURVIVORS_RUN = ExitPath(_COMPARISON_SAMPLE, _SURVIVING_TEST, (), _everywhere(pytest.ExitCode.OK))
ALL_ERRORED_RUN = ExitPath(_COMPARISON_SAMPLE, _ERRORING_TEST, (), _everywhere(pytest.ExitCode.OK))
COMPLETENESS_GATE_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _ERRORING_TEST,
    ('--gremlin-min-completeness-pct=50',),
    _everywhere(pytest.ExitCode.TESTS_FAILED),
)
STRICT_PARDONS_RUN = ExitPath(
    _PARDONED_SAMPLE, _PARDONED_TEST, ('--strict-pardons',), _everywhere(pytest.ExitCode.TESTS_FAILED)
)
MAX_PARDONS_RUN = ExitPath(
    _PARDONED_SAMPLE, _PARDONED_TEST, ('--max-pardons=0',), _everywhere(pytest.ExitCode.TESTS_FAILED)
)
MAX_PARDONS_PCT_RUN = ExitPath(
    _PARDONED_SAMPLE, _PARDONED_TEST, ('--gremlin-max-pardons-pct=0',), _everywhere(pytest.ExitCode.TESTS_FAILED)
)
FAILING_BASELINE_RUN = ExitPath(_COMPARISON_SAMPLE, _FAILING_TEST, (), _everywhere(pytest.ExitCode.TESTS_FAILED))
# pytest-xdist reports a collection error as exit 1, not pytest's own 2, with or without --gremlins.
COLLECTION_ERROR_RUN = ExitPath(
    _COMPARISON_SAMPLE,
    _UNIMPORTABLE_TEST,
    (),
    {'serial': pytest.ExitCode.INTERRUPTED, 'xdist': pytest.ExitCode.TESTS_FAILED},
)
ABORTED_BASELINE_RUN = ExitPath(_COMPARISON_SAMPLE, _ABORTING_TEST, (), _everywhere(pytest.ExitCode.INTERNAL_ERROR))
NO_TESTS_RUN = ExitPath(_COMPARISON_SAMPLE, _NO_TESTS, (), _everywhere(pytest.ExitCode.NO_TESTS_COLLECTED))
INVALID_OPTION_RUN = ExitPath(
    _COMPARISON_SAMPLE, _KILLING_TEST, ('--gremlin-max-pardons-pct=150',), _everywhere(pytest.ExitCode.USAGE_ERROR)
)
REMOVED_EXECUTOR_RUN = ExitPath(
    _COMPARISON_SAMPLE, _KILLING_TEST, ('--gremlin-executor=fork',), _everywhere(pytest.ExitCode.USAGE_ERROR)
)

EXIT_PATHS = [
    pytest.param(PASSING_RUN, id='pass'),
    pytest.param(SURVIVORS_RUN, id='survivors-do-not-fail'),
    pytest.param(ALL_ERRORED_RUN, id='all-errored-without-a-gate'),
    pytest.param(COMPLETENESS_GATE_RUN, id='too-few-verdicts'),
    pytest.param(STRICT_PARDONS_RUN, id='strict-pardons'),
    pytest.param(MAX_PARDONS_RUN, id='max-pardons'),
    pytest.param(MAX_PARDONS_PCT_RUN, id='max-pardons-pct'),
    pytest.param(FAILING_BASELINE_RUN, id='failing-baseline'),
    pytest.param(COLLECTION_ERROR_RUN, id='collection-error'),
    pytest.param(ABORTED_BASELINE_RUN, id='aborted-baseline'),
    pytest.param(NO_TESTS_RUN, id='no-tests-collected'),
    pytest.param(INVALID_OPTION_RUN, id='invalid-option'),
    pytest.param(REMOVED_EXECUTOR_RUN, id='removed-executor'),
]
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
