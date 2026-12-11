"""A timed-out gremlin keeps the tail of the output its run printed before the kill (#984)."""

from __future__ import annotations

import ast
from pathlib import Path
import subprocess
import sys

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel import (
    persistent_pool,
    pool,
)
from pytest_gremlins.parallel.lightweight import (
    TIMEOUT_OUTPUT_TAIL_CHARS,
    describe_timeout_output,
)
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.verdicts import _test_gremlin

STDOUT_MARKER = 'RUNNING test_checkout_total'
STDERR_MARKER = 'WARNING cache is cold'
HANG_AFTER_PRINTING = [
    sys.executable,
    '-c',
    (
        'import sys, time; '
        f'print({STDOUT_MARKER!r}, flush=True); '
        f'print({STDERR_MARKER!r}, file=sys.stderr, flush=True); '
        'time.sleep(60)'
    ),
]


@pytest.fixture(autouse=True)
def _no_coverage_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)


@pytest.fixture
def sample_gremlin() -> Gremlin:
    return Gremlin(
        gremlin_id='g001',
        file_path='/path/to/source.py',
        line_number=42,
        original_node=ast.parse('x > 0').body[0].value,  # type: ignore[attr-defined]
        mutated_node=ast.parse('x >= 0').body[0].value,  # type: ignore[attr-defined]
        operator_name='ComparisonOperatorSwap',
        description='> to >=',
    )


def _expired(output: bytes | None, stderr: bytes | None) -> subprocess.TimeoutExpired:
    return subprocess.TimeoutExpired(['pytest'], 1, output=output, stderr=stderr)


@pytest.mark.small
class DescribeTimeoutOutputTail:
    """The helper keeps a bounded tail of each stream and says which stream it came from."""

    def it_keeps_only_the_end_of_an_oversized_stream(self) -> None:
        noise = b'z' * 5000

        message = describe_timeout_output(_expired(noise + b'LAST LINE', None))

        assert 'LAST LINE' in message
        assert message.count('z') == TIMEOUT_OUTPUT_TAIL_CHARS - len('LAST LINE')

    def it_cuts_each_stream_to_the_tail_limit(self) -> None:
        message = describe_timeout_output(_expired(b'o' * 50_000, b'e' * 50_000))

        assert len(message) < 2 * TIMEOUT_OUTPUT_TAIL_CHARS + 200

    def it_labels_each_stream(self) -> None:
        message = describe_timeout_output(_expired(b'to stdout', b'to stderr'))

        assert 'stdout' in message
        assert 'to stdout' in message
        assert 'stderr' in message
        assert 'to stderr' in message

    def it_leaves_out_a_stream_that_printed_nothing(self) -> None:
        message = describe_timeout_output(_expired(b'only stdout', b''))

        assert 'stderr' not in message

    def it_returns_an_empty_string_when_nothing_was_printed(self) -> None:
        assert describe_timeout_output(_expired(None, None)) == ''

    def it_replaces_bytes_that_are_not_utf8(self) -> None:
        assert 'ok' in describe_timeout_output(_expired(b'\xff\xfe ok', None))

    def it_keeps_the_tail_of_output_that_is_already_text(self) -> None:
        expired = subprocess.TimeoutExpired(['pytest'], 1, output='text out', stderr='text err')

        message = describe_timeout_output(expired)

        assert 'text out' in message
        assert 'text err' in message


@pytest.mark.medium
class DescribeTimeoutPartialOutput:
    """Each of the three subprocess call sites reports what the run printed before the timeout."""

    def it_keeps_the_partial_output_of_a_timed_out_gremlin_in_the_parallel_pool(self, tmp_path: Path) -> None:
        result = pool._run_gremlin_test('g001', HANG_AFTER_PRINTING, str(tmp_path), {}, timeout=2)

        assert result.status == GremlinResultStatus.TIMEOUT
        assert STDOUT_MARKER in result.error_output
        assert STDERR_MARKER in result.error_output

    def it_keeps_the_partial_output_of_a_timed_out_gremlin_in_the_persistent_pool(self, tmp_path: Path) -> None:
        result = persistent_pool._run_gremlin_test('g001', HANG_AFTER_PRINTING, str(tmp_path), {}, timeout=2)

        assert result.status == GremlinResultStatus.TIMEOUT
        assert STDOUT_MARKER in result.error_output
        assert STDERR_MARKER in result.error_output

    def it_keeps_the_partial_output_of_a_timed_out_gremlin_in_the_sequential_path(
        self, tmp_path: Path, sample_gremlin: Gremlin
    ) -> None:
        result = _test_gremlin(sample_gremlin, HANG_AFTER_PRINTING, tmp_path, instrumented_dir=None, timeout=2)

        assert result.status == GremlinResultStatus.TIMEOUT
        assert STDOUT_MARKER in result.error_output
        assert STDERR_MARKER in result.error_output
