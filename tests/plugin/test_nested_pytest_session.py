"""A test that runs pytest in-process must not end the outer gremlin session."""

from __future__ import annotations

from typing import (
    TYPE_CHECKING,
    cast,
)
from unittest.mock import (
    MagicMock,
    patch,
)

from _pytest.terminal import TerminalReporter
import pytest

from pytest_gremlins._typing_compat import override
from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.plugin import (
    GremlinSession,
    _BaselineRecorder,
    _get_session,
    _own_session_key,
    _set_session,
    pytest_configure,
    pytest_sessionfinish,
    pytest_terminal_summary,
    pytest_unconfigure,
)
from pytest_gremlins.plugin import (
    pytest_xdist_node_collection_finished,  # ty: ignore[possibly-missing-import]  # xdist hooks are defined only when xdist is installed; this suite requires it
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tests.conftest import StandInConfig

pytestmark = pytest.mark.usefixtures('utf8_child_output')


def _unconfigure(config: StandInConfig) -> None:
    # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what pytest_unconfigure reads
    unconfigure = pytest_unconfigure(cast('pytest.Config', config))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads
    next(unconfigure)
    with pytest.raises(StopIteration):
        next(unconfigure)


def _configure(config: StandInConfig) -> None:
    # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the plugin hooks read
    pytest_configure(cast('pytest.Config', config))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads


@pytest.mark.medium
class DescribeConfigureOwnsTheSession:
    """While a Config is configured, the installed session is its own, even when configure exits early."""

    def it_never_leaves_the_outer_session_installed_when_configure_exits(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        outer = GremlinSession(enabled=True)
        _set_session(outer)
        config = make_pytest_config(tmp_path, gremlins=True)
        config.option.gremlin_coverage_timeout = 0

        with pytest.raises(pytest.exit.Exception):
            # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the plugin hooks read
            pytest_configure(cast('pytest.Config', config))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads

        assert _get_session() is config.stash[_own_session_key]

    def it_restores_the_outer_session_when_the_inner_config_unconfigures(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        outer = GremlinSession(enabled=True)
        _set_session(outer)
        config = make_pytest_config(tmp_path, gremlins=False)

        # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the plugin hooks read
        pytest_configure(cast('pytest.Config', config))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads
        _unconfigure(config)

        assert _get_session() is outer

    def it_restores_the_outer_session_when_inner_configs_unconfigure_out_of_order(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        outer = GremlinSession(enabled=True)
        _set_session(outer)
        first = make_pytest_config(tmp_path, gremlins=False)
        second = make_pytest_config(tmp_path, gremlins=False)

        # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the plugin hooks read
        pytest_configure(cast('pytest.Config', first))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads
        # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the plugin hooks read
        pytest_configure(cast('pytest.Config', second))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads
        _unconfigure(first)

        assert _get_session() is second.stash[_own_session_key]

        _unconfigure(second)

        assert _get_session() is outer

    def it_records_reports_only_into_the_session_of_the_config_that_produced_them(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        outer = make_pytest_config(tmp_path, gremlins=False)
        inner = make_pytest_config(tmp_path, gremlins=False)
        outer_session = GremlinSession(enabled=True)
        inner_session = GremlinSession(enabled=True)
        outer.stash[_own_session_key] = outer_session
        inner.stash[_own_session_key] = inner_session
        failed = pytest.TestReport('test_x.py::test_a', ('test_x.py', 0, 'test_a'), {}, 'failed', None, 'call')

        # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the plugin hooks read
        _BaselineRecorder(cast('pytest.Config', outer)).pytest_runtest_logreport(failed)  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads

        assert (outer_session.baseline_failed_test_ids, inner_session.baseline_failed_test_ids) == (
            {'test_x.py::test_a'},
            set(),
        )


@pytest.mark.medium
class DescribeNestedPytestSession:
    """A suite containing a pytester test still gets its mutation report."""

    def it_reports_gremlins_when_a_test_runs_pytest_in_process(self, pytester_with_markers: pytest.Pytester) -> None:
        pytester_with_markers.makepyfile(
            core_module='def sub(a, b):\n    return a - b\n',
        )
        pytester_with_markers.makepyfile(
            test_core=('from core_module import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n'),
            test_nested=(
                'import pytest\n'
                '\n'
                'pytest_plugins = ["pytester"]\n'
                '\n'
                '@pytest.mark.medium\n'
                'def test_an_inner_session_runs(pytester):\n'
                '    pytester.makepyfile(test_inner="def test_inner():\\n    assert True\\n")\n'
                '    pytester.runpytest_inprocess().assert_outcomes(passed=1)\n'
            ),
        )

        result = pytester_with_markers.runpytest_subprocess('--gremlins', '--gremlin-targets=core_module.py')

        result.stdout.fnmatch_lines(['*pytest-gremlins mutation report*', 'Zapped: * gremlins*'])

    @pytest.mark.parametrize(
        ('inner_conftest', 'inner_args'),
        [
            (
                'import pytest\\n'
                '\\n'
                '@pytest.hookimpl(tryfirst=True)\\n'
                'def pytest_configure(config):\\n'
                '    raise RuntimeError(\\"inner configure fails\\")\\n',
                '',
            ),
            ('', '"--gremlins", "--gremlin-coverage-timeout=0"'),
            (
                'import pytest\\n'
                '\\n'
                '@pytest.hookimpl(tryfirst=True)\\n'
                'def pytest_unconfigure(config):\\n'
                '    raise RuntimeError(\\"inner unconfigure fails\\")\\n',
                '',
            ),
        ],
        ids=['before_gremlins_configures', 'inside_gremlins_configure', 'before_gremlins_unconfigures'],
    )
    def it_reports_gremlins_when_an_inner_session_fails(
        self,
        pytester_with_markers: pytest.Pytester,
        inner_conftest: str,
        inner_args: str,
    ) -> None:
        pytester_with_markers.makepyfile(
            core_module='def sub(a, b):\n    return a - b\n',
        )
        pytester_with_markers.makepyfile(
            test_core=('from core_module import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n'),
            test_nested=(
                'import pytest\n'
                '\n'
                'pytest_plugins = ["pytester"]\n'
                '\n'
                '@pytest.mark.medium\n'
                'def test_an_inner_session_fails(pytester):\n'
                f'    pytester.makeconftest("{inner_conftest}")\n'
                '    pytester.makepyfile(test_inner="def test_inner():\\n    assert True\\n")\n'
                f'    pytester.runpytest_inprocess({inner_args})\n'
            ),
        )

        result = pytester_with_markers.runpytest_subprocess(
            '--gremlins', '--gremlin-cache', '--gremlin-targets=core_module.py'
        )

        result.stdout.fnmatch_lines(['*pytest-gremlins mutation report*', 'Zapped: * gremlins*'])
        result.stdout.no_fnmatch_line('Error: *')

    def it_keeps_an_inner_failing_test_out_of_the_outer_baseline(self, pytester_with_markers: pytest.Pytester) -> None:
        pytester_with_markers.makepyfile(
            core_module='def sub(a, b):\n    return a - b\n',
        )
        pytester_with_markers.makepyfile(
            test_core=('from core_module import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n'),
            test_nested=(
                'import pytest\n'
                '\n'
                'pytest_plugins = ["pytester"]\n'
                '\n'
                '@pytest.mark.medium\n'
                'def test_an_inner_test_fails(pytester):\n'
                '    pytester.makepyfile(test_inner="def test_inner():\\n    assert False\\n")\n'
                '    pytester.runpytest_inprocess().assert_outcomes(failed=1)\n'
            ),
        )

        result = pytester_with_markers.runpytest_subprocess('--gremlins', '--gremlin-targets=core_module.py')

        result.stdout.fnmatch_lines(['*pytest-gremlins mutation report*', 'Zapped: * gremlins*'])
        result.stderr.no_fnmatch_line('*skipping mutation testing*')

    def it_counts_an_outer_failure_while_an_inner_config_is_still_configured(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(
            core_module='def sub(a, b):\n    return a - b\n',
        )
        pytester_with_markers.makepyfile(
            test_core=('from core_module import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n'),
            test_nested=(
                'import pytest\n'
                '\n'
                'pytest_plugins = ["pytester"]\n'
                '\n'
                '@pytest.mark.medium\n'
                'def test_fails_with_an_inner_config_open(pytester):\n'
                '    pytester.parseconfigure()\n'
                '    assert False\n'
            ),
        )

        result = pytester_with_markers.runpytest_subprocess('--gremlins', '--gremlin-targets=core_module.py')

        result.stderr.fnmatch_lines(['*skipping mutation testing because 1 baseline test(s) failed*'])

    def it_reports_gremlins_when_inner_configs_unconfigure_out_of_order(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(
            core_module='def sub(a, b):\n    return a - b\n',
        )
        pytester_with_markers.makepyfile(
            test_core=('from core_module import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n'),
            test_nested=(
                'import pytest\n'
                '\n'
                'pytest_plugins = ["pytester"]\n'
                '\n'
                '@pytest.mark.medium\n'
                'def test_two_inner_configs(pytester):\n'
                '    first = pytester.parseconfigure()\n'
                '    pytester.parseconfigure()\n'
                '    first._ensure_unconfigure()\n'
            ),
        )

        result = pytester_with_markers.runpytest_subprocess(
            '--gremlins', '--gremlin-cache', '--gremlin-targets=core_module.py'
        )

        result.stdout.fnmatch_lines(['*pytest-gremlins mutation report*', 'Zapped: * gremlins*'])
        result.stdout.no_fnmatch_line('Error: *')

    def it_reports_gremlins_when_a_test_leaves_an_inner_config_configured(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makepyfile(
            core_module='def sub(a, b):\n    return a - b\n',
        )
        pytester_with_markers.makepyfile(
            test_core=('from core_module import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n'),
            test_leak=(
                'import pytest\n'
                'from _pytest.config import get_config\n'
                '\n'
                '_LEAKED = []\n'
                '\n'
                '@pytest.mark.medium\n'
                'def test_leaves_a_config_configured(tmp_path):\n'
                '    config = get_config([str(tmp_path)])\n'
                '    config.parse([str(tmp_path), "-p", "no:cacheprovider"])\n'
                '    config._do_configure()\n'
                '    _LEAKED.append(config)\n'
            ),
        )

        result = pytester_with_markers.runpytest_subprocess('--gremlins', '--gremlin-targets=core_module.py')

        result.stdout.fnmatch_lines(['*pytest-gremlins mutation report*', 'Zapped: 2 gremlins*'])

    @pytest.mark.parametrize('numprocesses', ['0', '2'])
    def it_reports_gremlins_when_the_controller_leaves_an_inner_config_configured(
        self, pytester_with_markers: pytest.Pytester, numprocesses: str
    ) -> None:
        pytester_with_markers.makepyfile(
            core_module='def sub(a, b):\n    return a - b\n',
        )
        pytester_with_markers.makeconftest(
            'import tempfile\n'
            'from _pytest.config import get_config\n'
            '\n'
            '_LEAKED = []\n'
            '\n'
            'def pytest_sessionstart(session):\n'
            '    if hasattr(session.config, "workerinput"):\n'
            '        return\n'
            '    path = tempfile.mkdtemp()\n'
            '    config = get_config([path])\n'
            '    config.parse([path, "-p", "no:cacheprovider"])\n'
            '    config._do_configure()\n'
            '    _LEAKED.append(config)\n'
        )
        pytester_with_markers.makepyfile(
            test_core=('from core_module import sub\n\ndef test_sub():\n    assert sub(3, 1) == 2\n'),
        )

        result = pytester_with_markers.runpytest_subprocess(
            '--gremlins', '--gremlin-targets=core_module.py', '-n', numprocesses
        )

        result.stdout.fnmatch_lines(['*pytest-gremlins mutation report*', 'Zapped: 2 gremlins*'])


class _FakeWorkerController:
    """The ``WorkerController`` attribute the xdist collection hook reads: the controller Config it reports to."""

    def __init__(self, config: StandInConfig) -> None:
        # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the hook reads
        self.config = cast('pytest.Config', config)  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads


class _RaisingCache:
    def close(self) -> None:
        msg = 'close failed'
        raise RuntimeError(msg)


@pytest.mark.medium
class DescribeReleaseSessionWhenCacheCloseRaises:
    """A failing cache close must not strand the global on the dead owned session."""

    def it_restores_the_displaced_session_and_propagates_the_error(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        outer = GremlinSession(enabled=True)
        _set_session(outer)
        config = make_pytest_config(tmp_path, gremlins=False)

        _configure(config)
        # cast: _RaisingCache has only close(), the one IncrementalCache method the session release calls
        config.stash[_own_session_key].cache = cast('IncrementalCache', _RaisingCache())

        with pytest.raises(RuntimeError, match='close failed'):
            _unconfigure(config)

        assert _get_session() is outer


class _RecordingCache(IncrementalCache):
    """An IncrementalCache that opens no database and only records that it was closed."""

    def __init__(self) -> None:
        self.closed = False

    @override
    def close(self) -> None:
        self.closed = True


class _CacheWhoseCloseRaises(_RecordingCache):
    @override
    def close(self) -> None:
        msg = 'close failed'
        raise RuntimeError(msg)


def _configured_with_a_late_notice(
    tmp_path: Path, make_pytest_config: Callable[..., StandInConfig], cache: _RecordingCache
) -> StandInConfig:
    config = make_pytest_config(tmp_path, gremlins=False)
    _configure(config)
    owned = config.stash[_own_session_key]
    owned.cache = cache
    owned.late_notices.append(lambda: 'late-notice')
    return config


def _raise_permission_error(_instrumented_dir: object) -> None:
    # Path.exists re-raises PermissionError on Python 3.11, so removing the instrumented dir can raise.
    msg = 'instrumented dir is not readable'
    raise PermissionError(msg)


def _raise_broken_pipe(_config: object) -> None:
    msg = 'stderr is closed'
    raise BrokenPipeError(msg)


STEPS_THAT_RAISE = [
    pytest.param(
        ('_cleanup_instrumented_dir', _raise_permission_error, PermissionError), id='removing-instrumented-dir'
    ),
    pytest.param(
        ('_print_exit_messages_deferred_past_the_summary', _raise_broken_pipe, BrokenPipeError),
        id='printing-exit-lines',
    ),
]


@pytest.fixture(params=STEPS_THAT_RAISE)
def raising_step(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> type[Exception]:
    """Make one unconfigure step raise and return the error type it raises."""
    step, raising, error = request.param
    monkeypatch.setattr(f'pytest_gremlins.plugin.{step}', raising)
    assert issubclass(error, Exception)
    return error


@pytest.mark.medium
class DescribeUnconfigureWhenAnEarlierStepRaises:
    """Every cleanup step runs even when an earlier one raises, and the error still reaches the caller."""

    def it_still_closes_the_cache(
        self,
        tmp_path: Path,
        make_pytest_config: Callable[..., StandInConfig],
        raising_step: type[Exception],
    ) -> None:
        cache = _RecordingCache()
        config = _configured_with_a_late_notice(tmp_path, make_pytest_config, cache)

        with pytest.raises(raising_step):
            _unconfigure(config)

        assert cache.closed

    def it_still_prints_the_late_notice(
        self,
        tmp_path: Path,
        make_pytest_config: Callable[..., StandInConfig],
        capsys: pytest.CaptureFixture[str],
        raising_step: type[Exception],
    ) -> None:
        config = _configured_with_a_late_notice(tmp_path, make_pytest_config, _RecordingCache())

        with pytest.raises(raising_step):
            _unconfigure(config)

        assert capsys.readouterr().err.splitlines() == ['late-notice']

    def it_still_restores_the_displaced_session(
        self,
        tmp_path: Path,
        make_pytest_config: Callable[..., StandInConfig],
        raising_step: type[Exception],
    ) -> None:
        outer = GremlinSession(enabled=True)
        _set_session(outer)
        config = _configured_with_a_late_notice(tmp_path, make_pytest_config, _RecordingCache())

        with pytest.raises(raising_step):
            _unconfigure(config)

        assert _get_session() is outer

    def it_keeps_the_earlier_error_beneath_a_cache_close_error(
        self,
        tmp_path: Path,
        make_pytest_config: Callable[..., StandInConfig],
        raising_step: type[Exception],
    ) -> None:
        config = _configured_with_a_late_notice(tmp_path, make_pytest_config, _CacheWhoseCloseRaises())

        with pytest.raises(RuntimeError, match='close failed') as raised:
            _unconfigure(config)

        assert type(raised.value.__context__) is raising_step


@pytest.mark.medium
class DescribeUnconfigureWhenTheCacheCloseRaises:
    def it_still_prints_the_late_notice(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig], capsys: pytest.CaptureFixture[str]
    ) -> None:
        config = _configured_with_a_late_notice(tmp_path, make_pytest_config, _CacheWhoseCloseRaises())

        with pytest.raises(RuntimeError, match='close failed'):
            _unconfigure(config)

        assert capsys.readouterr().err.splitlines() == ['late-notice']


@pytest.mark.medium
class DescribeHooksReadTheSessionTheirConfigOwns:
    """Hooks read the session their own Config owns, even when the global was swapped."""

    def it_reports_the_owned_session_notices_in_the_terminal_summary(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        config = make_pytest_config(tmp_path, gremlins=False)
        owned = GremlinSession(enabled=True)
        owned.terminal_notices.append('owned-notice')
        config.stash[_own_session_key] = owned
        _set_session(GremlinSession(enabled=True))
        reporter = MagicMock(spec=TerminalReporter)

        # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the plugin hooks read
        pytest_terminal_summary(reporter, exitstatus=0, config=cast('pytest.Config', config))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads

        reporter.write_line.assert_any_call('owned-notice')

    def it_does_nothing_in_the_terminal_summary_when_the_config_owns_no_session(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        config = make_pytest_config(tmp_path, gremlins=False)
        stray = GremlinSession(enabled=True)
        stray.terminal_notices.append('stray-notice')
        _set_session(stray)
        reporter = MagicMock(spec=TerminalReporter)

        # cast: pytest.Config is final, so StandInConfig cannot subclass it; it has what the plugin hooks read
        pytest_terminal_summary(reporter, exitstatus=0, config=cast('pytest.Config', config))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads

        reporter.write_line.assert_not_called()

    def it_gates_the_sessionfinish_on_the_owned_sessions_baseline(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        config = make_pytest_config(tmp_path, gremlins=False)
        owned = GremlinSession(enabled=True)
        config.stash[_own_session_key] = owned
        swapped = GremlinSession(enabled=True)
        _set_session(swapped)
        session = MagicMock(spec=pytest.Session)
        session.config = config

        with patch('pytest_gremlins.plugin._skip_mutation_unless_baseline_is_green') as gate:
            gate.return_value = True
            pytest_sessionfinish(session, exitstatus=1)

        assert gate.call_args.args[0] is owned

    def it_stores_xdist_item_ids_in_the_session_the_controller_config_owns(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        config = make_pytest_config(tmp_path, gremlins=False)
        owned = GremlinSession(enabled=True)
        config.stash[_own_session_key] = owned
        _set_session(GremlinSession(enabled=True))

        pytest_xdist_node_collection_finished(node=_FakeWorkerController(config), ids=['test_a.py::test_a'])

        assert owned.xdist_item_ids == ['test_a.py::test_a']

    def it_leaves_the_global_session_alone_when_storing_xdist_item_ids(
        self, tmp_path: Path, make_pytest_config: Callable[..., StandInConfig]
    ) -> None:
        config = make_pytest_config(tmp_path, gremlins=False)
        config.stash[_own_session_key] = GremlinSession(enabled=True)
        swapped = GremlinSession(enabled=True)
        _set_session(swapped)

        pytest_xdist_node_collection_finished(node=_FakeWorkerController(config), ids=['test_b.py::test_b'])

        assert swapped.xdist_item_ids is None
