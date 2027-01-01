"""The ``# pragma: posix cover`` markers in process_tree and fork_server hide only code Windows never runs.

On Windows the CI coverage step sets ``GREMLINS_COVERAGE_OTHER_PLATFORM=posix``, and the ``exclude_also`` entry in
``pyproject.toml`` then excludes ``# pragma: posix cover``. These tests read that real configuration through the public
``coverage.Coverage`` API. A pragma on a line that Windows executes, such as a ``sys.platform`` guard that Windows
evaluates and skips, would hide measured Windows code from the Windows report.
"""

from __future__ import annotations

import gc
from pathlib import Path
import warnings

import coverage
import pytest

import pytest_gremlins.parallel.fork_server as fork_server_module
import pytest_gremlins.process_tree as process_tree_module

PLATFORM_VARIABLE = 'GREMLINS_COVERAGE_OTHER_PLATFORM'
POSIX_PRAGMA = '# pragma: posix cover'
PYPROJECT = Path(__file__).resolve().parents[2] / 'pyproject.toml'
PROCESS_TREE = Path(process_tree_module.__file__)
FORK_SERVER = Path(fork_server_module.__file__)


def _load_config(monkeypatch: pytest.MonkeyPatch, other_platform: str | None) -> coverage.Coverage:
    if other_platform is None:
        monkeypatch.delenv(PLATFORM_VARIABLE, raising=False)
    else:
        monkeypatch.setenv(PLATFORM_VARIABLE, other_platform)
    return coverage.Coverage(data_file=None, config_file=str(PYPROJECT))


def _excluded_lines(cov: coverage.Coverage, module: Path = PROCESS_TREE) -> set[int]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')  # no data was collected: only the exclusion analysis is wanted
            _, _, excluded, _, _ = cov.analysis2(str(module))
    finally:
        cov.get_data().close(force=True)  # the analysis opens a database connection that nothing else closes
    return set(excluded)


def _exclude_list(cov: coverage.Coverage) -> list[str]:
    patterns = cov.get_option('report:exclude_also')
    assert isinstance(patterns, list)
    return [str(pattern) for pattern in patterns]


def _line_of(snippet: str, module: Path = PROCESS_TREE) -> int:
    source = module.read_text(encoding='utf-8')
    assert snippet in source
    return source[: source.index(snippet)].count('\n') + 1


def _lines_carrying_the_posix_pragma(module: Path = PROCESS_TREE) -> set[int]:
    source = module.read_text(encoding='utf-8')
    return {number for number, text in enumerate(source.splitlines(), start=1) if POSIX_PRAGMA in text}


@pytest.mark.medium
class DescribePosixCoverPragma:
    @pytest.mark.parametrize(
        'windows_statement',
        [
            # _register and _unregister call _tell_watchdog on every platform; Windows runs its guard and returns.
            "if sys.platform == 'win32':\n        return\n    died_pid",
            'return\n    died_pid, start_error',
            # sigterm_cleanup: Windows evaluates the guard and returns before the handler is installed.
            "sys.platform == 'win32'\n        or threading",
            'yield\n        return\n    replaced',
            # _terminate_tree: Windows evaluates the guard, skips its body and runs the finally.
            "if sys.platform != 'win32':\n            _signal_group(process, signal.SIGTERM)",
            # _abandon_pipes: Windows evaluates the guard, then waits for the process.
            "if sys.platform != 'win32':\n        for pipe in",
            # _kill_tree: Windows runs the guard and ends the tree with taskkill.
            "if sys.platform == 'win32':\n        _taskkill_tree(process)",
            '_taskkill_tree(process)\n    else:',
            # _stop_watchdog: Windows has no watchdog, so it returns at the guard.
            'if current is None or current.owner != os.getpid():\n        return',
            'return\n    with contextlib.suppress(OSError, ValueError):  # pragma: posix cover\n        if current',
        ],
    )
    def it_leaves_statements_windows_executes_measured_on_windows(
        self, monkeypatch: pytest.MonkeyPatch, windows_statement: str
    ) -> None:
        excluded = _excluded_lines(_load_config(monkeypatch, 'posix'))

        assert _line_of(windows_statement) not in excluded

    @pytest.mark.parametrize(
        'posix_only_statement',
        [
            # The pragma on `try:` does not reach the finally clause, which Windows never gets to.
            'finally:  # pragma: posix cover\n        signal.signal(signal.SIGTERM, replaced',
            'signal.signal(signal.SIGTERM, replaced if replaced is not None',
            # Only fork_server's templates, which Windows never starts, register as helpers.
            '"""Have a long-lived helper process ended like a live test command',
            '"""Stop ending ``process`` with the live test commands',
        ],
    )
    def it_excludes_statements_windows_never_runs_on_windows(
        self, monkeypatch: pytest.MonkeyPatch, posix_only_statement: str
    ) -> None:
        excluded = _excluded_lines(_load_config(monkeypatch, 'posix'))

        assert _line_of(posix_only_statement) in excluded

    def it_leaves_no_database_connection_open_after_the_analysis(self, monkeypatch: pytest.MonkeyPatch) -> None:
        cov = _load_config(monkeypatch, 'posix')

        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always')
            _excluded_lines(cov)
            del cov
            gc.collect()

        assert [str(warning.message) for warning in caught if 'unclosed database' in str(warning.message)] == []

    def it_adds_the_posix_pragma_to_the_exclude_list_when_measuring_on_windows(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cov = _load_config(monkeypatch, 'posix')

        assert POSIX_PRAGMA in _exclude_list(cov)

    def it_excludes_nothing_marked_posix_when_the_platform_variable_is_unset(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        excluded = _excluded_lines(_load_config(monkeypatch, None))

        assert excluded & _lines_carrying_the_posix_pragma() == set()

    def it_leaves_the_posix_pragma_out_of_the_exclude_list_when_the_platform_variable_is_unset(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        cov = _load_config(monkeypatch, None)

        assert POSIX_PRAGMA not in _exclude_list(cov)


@pytest.mark.medium
class DescribePosixCoverPragmaInTheForkServer:
    @pytest.mark.parametrize(
        'windows_statement',
        [
            # Windows has no os.fork, so _template_for returns at its guard and run_bounded raises.
            "return os.environ.get(FORK_SERVER_ENV_VAR) != '0' and hasattr(os, 'fork')",
            'if _disabled or not _fork_is_possible() or not _is_bootstrap_command(command):\n        return None',
            'return None\n    key = _template_key',
            'template = _template_for(command, cwd, env, on_template_starting',
            'if template is None:\n        raise ForkUnavailableError',
            'raise ForkUnavailableError\n    with process_tree._interrupts_deferred()',
            "super().__init__('the gremlin runs in a fresh process'",
            "if hasattr(os, 'register_at_fork'):",
        ],
    )
    def it_leaves_statements_windows_executes_measured_on_windows(
        self, monkeypatch: pytest.MonkeyPatch, windows_statement: str
    ) -> None:
        excluded = _excluded_lines(_load_config(monkeypatch, 'posix'), FORK_SERVER)

        assert _line_of(windows_statement, FORK_SERVER) not in excluded

    @pytest.mark.parametrize(
        'posix_only_statement',
        [
            'self.process = subprocess.Popen(',
            'status = self._template.read_int(block=block)',
            'key = _template_key(command, cwd, env)',
            'template = Template(key, command[:2], cwd, template_env)',
            'process = template.start(command, cwd, env)',
            'if completed.returncode < 0:',
            '_disabled = True',
            'os.register_at_fork(after_in_child=_forget_template_in_forked_child)',
        ],
    )
    def it_excludes_statements_windows_never_runs_on_windows(
        self, monkeypatch: pytest.MonkeyPatch, posix_only_statement: str
    ) -> None:
        excluded = _excluded_lines(_load_config(monkeypatch, 'posix'), FORK_SERVER)

        assert _line_of(posix_only_statement, FORK_SERVER) in excluded

    def it_excludes_nothing_marked_posix_when_the_platform_variable_is_unset(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        excluded = _excluded_lines(_load_config(monkeypatch, None), FORK_SERVER)

        assert excluded & _lines_carrying_the_posix_pragma(FORK_SERVER) == set()
