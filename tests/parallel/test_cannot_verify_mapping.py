"""The runner's "cannot verify" exit code must map to ERROR at every call site, never ZAPPED."""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys
from unittest.mock import create_autospec

import pytest

from pytest_gremlins import process_tree
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel import (
    persistent_pool,
    pool,
)
from pytest_gremlins.parallel.lightweight import (
    LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE,
    describe_runner_error,
)
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.verdicts import (
    _test_gremlin,
)

REASON = 'test requires arguments (fixtures or parametrization)'
EXIT_WITH_REASON = [
    sys.executable,
    '-c',
    f'import sys; sys.stderr.write({REASON!r}); sys.exit({LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE})',
]


@pytest.mark.small
class DescribeDescribeRunnerError:
    """The helper names the runner so a user can tell the verdict was withheld."""

    def it_prefixes_the_cannot_verify_exit_code_with_an_explanation(self) -> None:
        message = describe_runner_error(LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE, REASON.encode())

        assert message.startswith('lightweight runner could not verify')
        assert REASON in message

    @pytest.mark.parametrize('exit_code', [2, 3, 4, 5, 139])
    def it_returns_plain_stderr_for_other_exit_codes(self, exit_code: int) -> None:
        assert describe_runner_error(exit_code, b'boom') == 'boom'

    def it_truncates_long_stderr(self) -> None:
        assert len(describe_runner_error(2, b'x' * 5000)) == 2000

    def it_keeps_the_exception_line_at_the_end_of_long_stderr(self) -> None:
        stderr = b'  File "noise.py", line 1, in <module>\n' * 100 + b'RuntimeError: boom'

        assert describe_runner_error(2, stderr).endswith('\nRuntimeError: boom')

    def it_keeps_the_first_line_of_long_stderr(self) -> None:
        stderr = b'pytest-gremlins: the gremlin subprocess crashed\n' + b'x' * 5000

        assert describe_runner_error(2, stderr).startswith('pytest-gremlins: the gremlin subprocess crashed\nxxx')

    def it_marks_where_the_middle_of_long_stderr_was_dropped(self) -> None:
        stderr = b'a' * 3000 + b'b' * 3000

        assert describe_runner_error(2, stderr) == 'a' * 1000 + '\n[...]\n' + 'b' * 993

    def it_keeps_stderr_of_exactly_the_limit_whole(self) -> None:
        assert describe_runner_error(2, b'y' * 2000) == 'y' * 2000

    def it_prefixes_an_empty_stderr_with_the_lightweight_runner_message(self) -> None:
        assert describe_runner_error(LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE, b'').startswith('lightweight runner')


@pytest.fixture
def sample_gremlin() -> Gremlin:
    return Gremlin(
        gremlin_id='g001',
        file_path='/path/to/source.py',
        line_number=42,
        original_node=ast.parse('x > 0', mode='eval').body,
        mutated_node=ast.parse('x >= 0', mode='eval').body,
        operator_name='ComparisonOperatorSwap',
        description='> to >=',
    )


@pytest.mark.medium
class DescribeCannotVerifyMapping:
    """ERROR with the runner's reason, at all three subprocess call sites."""

    def it_maps_to_error_in_the_sequential_path(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        sample_gremlin: Gremlin,
    ) -> None:
        def fake_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess(
                args=['x'], returncode=LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE, stdout=b'', stderr=REASON.encode()
            )

        monkeypatch.setattr(
            'pytest_gremlins.process_tree.run_bounded', create_autospec(process_tree.run_bounded, side_effect=fake_run)
        )

        result = _test_gremlin(sample_gremlin, ['pytest'], tmp_path, instrumented_dir=None, timeout=30, run_root=None)

        assert result.status == GremlinResultStatus.ERROR
        assert 'lightweight runner could not verify' in result.error_output
        assert REASON in result.error_output

    def it_maps_to_error_in_the_parallel_pool(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
        result = pool._run_gremlin_test('g001', EXIT_WITH_REASON, str(tmp_path), {}, timeout=30)

        assert result.status == GremlinResultStatus.ERROR
        assert 'lightweight runner could not verify' in result.error_output
        assert REASON in result.error_output

    def it_maps_to_error_in_the_persistent_pool(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
    ) -> None:
        monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
        result = persistent_pool._run_gremlin_test('g001', EXIT_WITH_REASON, str(tmp_path), {}, timeout=30)

        assert result.status == GremlinResultStatus.ERROR
        assert 'lightweight runner could not verify' in result.error_output
        assert REASON in result.error_output
