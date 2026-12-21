"""Where a custom operator named on the command line must be registered (#1247).

Operator names are checked in ``pytest_configure``. pytest loads the root ``conftest.py`` and the conftests of the
directories named on the command line (or in ``testpaths``) before that hook; any other conftest loads at collection.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_TARGET = 'def add(a, b):\n    return a + b\n'
_TEST = 'from target import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n'
_OPERATOR_CONFTEST = """
from pytest_gremlins.instrumentation.transformer import get_default_registry


class SubdirOperator:
    name = 'subdir-custom'
    description = 'never mutates'

    def can_mutate(self, node):
        return False

    def mutate(self, node):
        return []


get_default_registry().register(SubdirOperator)
"""


def _write_project(pytester: pytest.Pytester, conftest_dir: str) -> None:
    pytester.makepyfile(target=_TARGET)
    directory = pytester.path.joinpath(conftest_dir)
    directory.mkdir(parents=True)
    directory.joinpath('conftest.py').write_text(_OPERATOR_CONFTEST)
    directory.joinpath('test_target.py').write_text(_TEST)


def _run(pytester: pytest.Pytester, *paths: str) -> pytest.RunResult:
    return pytester.runpytest_subprocess(
        '--gremlins', '--gremlin-targets=target.py', '--gremlin-operators=subdir-custom,comparison', *paths
    )


@pytest.mark.medium
class DescribeCustomOperatorInASubdirectoryConftest:
    def it_accepts_an_operator_from_a_conftest_in_a_directory_named_on_the_command_line(
        self, pytester: pytest.Pytester
    ) -> None:
        _write_project(pytester, 'tests')

        result = _run(pytester, 'tests')

        assert result.ret == pytest.ExitCode.OK

    def it_accepts_an_operator_from_a_conftest_in_a_testpaths_directory(self, pytester: pytest.Pytester) -> None:
        _write_project(pytester, 'tests')
        pytester.makepyprojecttoml('[tool.pytest.ini_options]\ntestpaths = ["tests"]\n')

        result = _run(pytester)

        assert result.ret == pytest.ExitCode.OK

    def it_rejects_an_operator_from_a_conftest_below_a_directory_named_on_the_command_line(
        self, pytester: pytest.Pytester
    ) -> None:
        _write_project(pytester, 'tests/deep')

        result = _run(pytester, 'tests')

        assert result.ret == pytest.ExitCode.USAGE_ERROR
        result.stderr.fnmatch_lines(["*--gremlin-operators has unknown operator 'subdir-custom'*"])

    def it_names_where_a_custom_operator_must_be_registered_in_the_error(self, pytester: pytest.Pytester) -> None:
        _write_project(pytester, 'tests/deep')

        result = _run(pytester, 'tests')

        result.stderr.fnmatch_lines(
            ['*root conftest.py*directory named on the command line or in testpaths*entry point*']
        )
