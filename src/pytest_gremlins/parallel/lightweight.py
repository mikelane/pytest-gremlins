"""Lightweight test runner command builder.

Shared utility for constructing lightweight runner commands that skip
full pytest startup overhead. Used by pool.py, persistent_pool.py,
and plugin.py.

The runner script is no longer written, so ``build_lightweight_command`` always returns
``None`` and every gremlin uses the pytest bootstrap. Disabled pending
https://github.com/mikelane/pytest-gremlins/issues/538.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING

from pytest_gremlins.parallel.exit_codes import REWRITE_API_BROKEN_EXIT_CODE

if TYPE_CHECKING:
    from collections.abc import Iterable
    import subprocess

LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE = 70
"""Exit code the runner uses to abstain; pytest uses 0-5 and 1 is reserved for a caught mutant."""

REWRITE_API_BROKEN_PREFIX = 'pytest-gremlins: assertion rewriting is unavailable with pytest'
"""Start of the ``error_output`` of a run aborted because pytest's assertion-rewrite API changed (#617)."""

RUNNER_ERROR_MAX_CHARS = 2000
"""Characters of a failed run's stderr kept in its ``error_output``."""

RUNNER_ERROR_HEAD_CHARS = 1000
"""Characters kept from the start of an overlong stderr; the rest of the budget goes to its end."""

RUNNER_ERROR_CUT_MARK = '\n[...]\n'
"""Marks where the middle of an overlong stderr was dropped."""

TIMEOUT_OUTPUT_TAIL_CHARS = 1000
"""Characters kept from the end of each stream (stdout, stderr) of a timed-out run (#984)."""

SAFE_TESTS_FILENAME = 'lightweight_safe_tests.json'
"""Sibling of the runner script listing node IDs the runner can judge faithfully."""


def describe_runner_error(returncode: int, stderr: bytes | None) -> str:
    """Build the ``error_output`` for a subprocess that exited with an error code.

    The runner's abstention code gets an explanatory prefix so the report says
    the verdict was withheld rather than showing a bare traceback, and so does the
    bootstrap's abort when pytest's assertion-rewrite API changed (#617).

    Args:
        returncode: Exit code of the test subprocess.
        stderr: Captured stderr, if any.

    Returns:
        Up to ``RUNNER_ERROR_MAX_CHARS`` characters of stderr, prefixed for those two exit codes.
    """
    detail = _keep_both_ends(stderr.decode(errors='replace')) if stderr is not None else ''
    if returncode == LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE:
        return f'lightweight runner could not verify the selected tests: {detail}'.rstrip()
    if returncode == REWRITE_API_BROKEN_EXIT_CODE:
        # The child exits while pytest may capture its stderr, so its own explanation is often lost.
        # Imported only here: the pool modules that share this helper stay free of pytest.
        import pytest  # noqa: PLC0415

        return (
            f'{REWRITE_API_BROKEN_PREFIX} {pytest.__version__}, which changed '
            f'the private pytest API pytest-gremlins relies on, so the gremlin run was aborted. {detail}'
        ).rstrip()
    return detail


def _keep_both_ends(text: str) -> str:
    """Cut an overlong stderr in the middle, keeping its start and its end.

    The start holds the bootstrap's own one-line explanation of a crash; the end holds the exception
    line of a traceback, which startup noise (a failing ``.pth`` hook, say) would push out of a head-only cut.
    """
    if len(text) <= RUNNER_ERROR_MAX_CHARS:
        return text
    tail_chars = RUNNER_ERROR_MAX_CHARS - RUNNER_ERROR_HEAD_CHARS - len(RUNNER_ERROR_CUT_MARK)
    return text[:RUNNER_ERROR_HEAD_CHARS] + RUNNER_ERROR_CUT_MARK + text[-tail_chars:]


def describe_timeout_output(expired: subprocess.TimeoutExpired) -> str:
    """Build the ``error_output`` of a timed-out gremlin from the output its run printed before the kill.

    The tail of each stream is the best evidence of where the run hung: the test it was in, and the
    last thing it said. Each stream is cut to its last ``TIMEOUT_OUTPUT_TAIL_CHARS`` characters.

    Args:
        expired: The timeout raised by ``process_tree.run_bounded``, carrying the output read before the kill.

    Returns:
        The labelled tails of the non-empty streams, or an empty string when the run printed nothing.
    """
    streams = (('stdout', expired.output), ('stderr', expired.stderr))
    sections = []
    for name, captured in streams:
        tail = _decode_tail(captured)
        if tail:
            sections.append(f'{name} (last {TIMEOUT_OUTPUT_TAIL_CHARS} chars at timeout):\n{tail}')
    return '\n'.join(sections)


def _decode_tail(captured: bytes | str | None) -> str:
    """Return the last ``TIMEOUT_OUTPUT_TAIL_CHARS`` characters of captured output, decoded and stripped."""
    if captured is None:
        return ''
    text = captured if isinstance(captured, str) else captured.decode(errors='replace')
    return text[-TIMEOUT_OUTPUT_TAIL_CHARS:].strip()


def write_safe_tests(instrumented_dir: Path, safe_node_ids: Iterable[str]) -> None:
    """Record which node IDs the lightweight runner may execute.

    Has no production caller while the runner is disabled; kept as groundwork for
    https://github.com/mikelane/pytest-gremlins/issues/538.

    Written next to the runner script so every process that builds a lightweight
    command (including pool workers) reads the same answer without extra plumbing.

    Args:
        instrumented_dir: Directory holding the runner script and ``sources.json``.
        safe_node_ids: Node IDs of tests that pass ``is_lightweight_safe``.
    """
    (instrumented_dir / SAFE_TESTS_FILENAME).write_text(json.dumps(sorted(safe_node_ids)), encoding='utf-8')


def _load_safe_tests(instrumented_dir: Path) -> frozenset[str]:
    """Load the recorded safe node IDs; missing or unreadable means none are safe."""
    try:
        return frozenset(json.loads((instrumented_dir / SAFE_TESTS_FILENAME).read_text(encoding='utf-8')))
    except (OSError, ValueError, TypeError):
        return frozenset()


def build_lightweight_command(
    test_command: list[str],
    env_vars: dict[str, str],
) -> list[str] | None:
    """Build a lightweight runner command if the runner script exists.

    Extracts test node IDs from the full test command and builds a
    command using the lightweight runner (no pytest overhead). The runner
    calls tests as bare callables, so it is only returned when every
    selected test was recorded as safe (see ``write_safe_tests``); otherwise
    the caller runs the full pytest bootstrap.

    Args:
        test_command: Original test command (e.g. [python, bootstrap.py, -x, ...]).
        env_vars: Environment variables that may contain sources file path.

    Returns:
        Lightweight command list, or None if the runner is unavailable or any
        selected test is not safe to run without pytest.
    """
    sources_file = env_vars.get('PYTEST_GREMLINS_SOURCES_FILE', '')
    if not sources_file:
        return None

    runner_path = Path(sources_file).parent / 'gremlin_lightweight_runner.py'
    if not runner_path.exists():
        return None

    # Extract test node IDs from test_command (args containing '::')
    test_ids = [arg for arg in test_command[2:] if '::' in arg]
    if not test_ids:
        return None

    if not frozenset(test_ids) <= _load_safe_tests(runner_path.parent):
        return None

    return [test_command[0], str(runner_path), *test_ids]
