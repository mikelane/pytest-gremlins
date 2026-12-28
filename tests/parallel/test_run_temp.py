"""Each gremlin run gets its own pytest temporary folder (#1317).

Parallel gremlin runs that share one ``--basetemp`` delete each other's files, and runs that share the default
``pytest-of-<user>`` folder trip over each other's cleanup. The launcher gives every run a private ``--basetemp`` under
the session's run folder, placed last so it overrides a ``--basetemp`` from addopts or ``PYTEST_ADDOPTS``.
"""

from __future__ import annotations

import ast
from contextlib import ExitStack
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest

from pytest_gremlins.control_run import (
    run_control,
    run_unmutated,
)
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel.persistent_pool import _run_one_gremlin
from pytest_gremlins.parallel.pool import _run_gremlin_test
from pytest_gremlins.parallel.run_scoring import run_and_score
from pytest_gremlins.parallel.run_temp import (
    RUN_TEMP_ROOT_ENV_VAR,
    MissingRunRootError,
    RunRootUnavailableError,
    private_basetemp,
    required_run_root,
    session_run_root,
)
from pytest_gremlins.plugin import GremlinSession
from pytest_gremlins.verdicts import (
    _test_gremlin,
    _unmutated_command_and_env,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    _Worker = Callable[[str, list[str], str, dict[str, str], int], object]


_NEEDS_POSIX_PERMISSIONS = pytest.mark.skipif(
    sys.platform == 'win32' or os.geteuid() == 0, reason='needs POSIX permissions and no root'
)


def _basetemp_of(command: list[str]) -> Path:
    return Path(command[-1].removeprefix('--basetemp='))


def _leave_read_only_folder(parent: Path) -> None:
    """Leave what ``shutil.rmtree`` cannot remove: a file in a read-only folder, itself in a read-only folder."""
    inner = parent / 'outer' / 'inner'
    inner.mkdir(parents=True)
    (inner / 'left.txt').write_text('x')
    inner.chmod(0o500)
    inner.parent.chmod(0o500)


@pytest.mark.medium
class DescribePrivateBasetemp:
    def it_appends_a_basetemp_under_the_run_root_as_the_last_argument(self, tmp_path: Path) -> None:
        with private_basetemp(['pytest', '-q'], {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}) as (command, _env):
            assert command[:2] == ['pytest', '-q']
            assert command[-1].startswith('--basetemp=')
            assert _basetemp_of(command).parent.parent == tmp_path

    def it_gives_runs_that_overlap_different_folders(self, tmp_path: Path) -> None:
        env = {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}
        with private_basetemp(['pytest'], env) as (first, _), private_basetemp(['pytest'], env) as (second, _):
            assert _basetemp_of(first).parent != _basetemp_of(second).parent

    def it_reuses_a_number_once_its_run_has_finished(self, tmp_path: Path) -> None:
        env = {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}
        with private_basetemp(['pytest'], env) as (first, _):
            pass
        with private_basetemp(['pytest'], env) as (second, _):
            assert _basetemp_of(second) == _basetemp_of(first)

    def it_hides_the_run_root_from_the_run_environment(self, tmp_path: Path) -> None:
        with private_basetemp(['pytest'], {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path), 'KEEP': '1'}) as (_, env):
            names = sorted(env)

        assert names == ['KEEP']

    def it_removes_the_run_folder_when_the_run_is_over(self, tmp_path: Path) -> None:
        with private_basetemp(['pytest'], {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}) as (command, _):
            _basetemp_of(command).mkdir()
            (_basetemp_of(command) / 'left.txt').write_text('x')

        assert list(tmp_path.iterdir()) == []

    def it_removes_the_run_folder_when_the_run_raises(self, tmp_path: Path) -> None:
        with (
            pytest.raises(TimeoutError),
            private_basetemp(['pytest'], {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}),
        ):
            raise TimeoutError

        assert list(tmp_path.iterdir()) == []

    @_NEEDS_POSIX_PERMISSIONS
    def it_removes_a_run_folder_in_which_a_test_left_a_read_only_folder(self, tmp_path: Path) -> None:
        with private_basetemp(['pytest'], {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}) as (command, _):
            _leave_read_only_folder(_basetemp_of(command))

        assert list(tmp_path.iterdir()) == []

    def it_keeps_the_folder_another_run_claims_as_soon_as_its_number_is_free(self, tmp_path: Path) -> None:
        env = {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}
        remove = shutil.rmtree
        claimed: list[Path] = []
        lost: list[Path] = []

        with ExitStack() as other_runs:

            def remove_then_let_another_run_claim(folder: Path, *, ignore_errors: bool) -> None:
                remove(folder, ignore_errors=ignore_errors)
                lost.extend(other for other in claimed if not other.is_dir())
                command, _env = other_runs.enter_context(private_basetemp(['pytest'], env))
                claimed.append(_basetemp_of(command).parent)

            with patch('shutil.rmtree', remove_then_let_another_run_claim), private_basetemp(['pytest'], env):
                pass

            assert (lost, tmp_path / '0' in claimed) == ([], True)

    @_NEEDS_POSIX_PERMISSIONS
    def it_leaves_the_permissions_of_a_folder_a_test_linked_to(self, tmp_path: Path) -> None:
        run_root = tmp_path / 'root'
        run_root.mkdir()
        outside = tmp_path / 'outside'
        outside.mkdir(mode=0o500)

        with private_basetemp(['pytest'], {RUN_TEMP_ROOT_ENV_VAR: str(run_root)}) as (command, _):
            _leave_read_only_folder(_basetemp_of(command))
            (_basetemp_of(command) / 'link').symlink_to(outside, target_is_directory=True)

        assert (list(run_root.iterdir()), outside.stat().st_mode & 0o777) == ([], 0o500)

    def it_takes_the_next_number_when_a_deleted_folder_is_still_held_open(self, tmp_path: Path) -> None:
        # Windows refuses to remake a folder another process still has open with PermissionError.
        with (
            patch('pathlib.Path.mkdir', autospec=True, side_effect=[PermissionError('still held open'), None]),
            private_basetemp(['pytest'], {RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}) as (command, _),
        ):
            assert _basetemp_of(command).parent == tmp_path / '1'

    @_NEEDS_POSIX_PERMISSIONS
    def it_reports_a_run_root_it_may_not_write_to(self, tmp_path: Path) -> None:
        run_root = tmp_path / 'read-only'
        run_root.mkdir(mode=0o500)

        with (
            pytest.raises(PermissionError),
            private_basetemp(['pytest'], {RUN_TEMP_ROOT_ENV_VAR: str(run_root)}),
        ):
            pass  # pragma: no cover

    def it_leaves_the_command_alone_without_a_run_root(self) -> None:
        with private_basetemp(['pytest', '-q'], {'KEEP': '1'}) as (command, env):
            names = sorted(env)

        assert (command, names) == (['pytest', '-q'], ['KEEP'])


@pytest.mark.medium
class DescribeSessionRunRoot:
    def it_makes_the_run_root_under_the_session_basetemp_and_its_missing_parents(self, tmp_path: Path) -> None:
        basetemp = tmp_path / 'missing' / '.tmp'

        with session_run_root(basetemp) as run_root:
            assert run_root.parent == basetemp
            assert run_root.is_dir()

    def it_makes_the_run_root_under_the_debug_temproot_without_a_basetemp(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(tmp_path))

        with session_run_root(None) as run_root:
            assert run_root.parent == tmp_path

    def it_leaves_the_run_root_out_of_the_process_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(tmp_path))
        monkeypatch.delenv(RUN_TEMP_ROOT_ENV_VAR, raising=False)

        with session_run_root(None):
            published = os.environ.get(RUN_TEMP_ROOT_ENV_VAR)

        assert published is None

    def it_removes_the_run_root_with_leftovers_afterwards(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(tmp_path))

        with session_run_root(None) as run_root:
            (run_root / '0' / 'b').mkdir(parents=True)

        assert list(tmp_path.iterdir()) == []

    @_NEEDS_POSIX_PERMISSIONS
    def it_removes_the_run_root_when_a_killed_run_left_a_read_only_folder(self, tmp_path: Path) -> None:
        with session_run_root(tmp_path) as run_root:
            _leave_read_only_folder(run_root / '0' / 'b')

        assert list(tmp_path.iterdir()) == []

    def it_keeps_the_session_basetemp_itself(self, tmp_path: Path) -> None:
        (tmp_path / 'test_main0').mkdir()

        with session_run_root(tmp_path):
            pass

        assert [path.name for path in tmp_path.iterdir()] == ['test_main0']

    def it_keeps_the_run_root_name_short_for_socket_paths(self, tmp_path: Path) -> None:
        with session_run_root(tmp_path) as run_root:
            assert len(run_root.name) <= len('pgXXXXXXXX')

    def it_makes_the_run_root_when_the_temproot_folder_does_not_exist_yet(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # A suite with no tmp_path test runs fine with a missing PYTEST_DEBUG_TEMPROOT; the run root must not crash it.
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(tmp_path / 'not' / 'made'))

        with session_run_root(None) as run_root:
            assert run_root.is_dir()

    def it_makes_an_absolute_run_root_for_a_relative_temproot(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # Gremlin runs start in the rootdir, so a relative root would name another folder (mkdtemp keeps it relative
        # before Python 3.12).
        (tmp_path / 'tmproot').mkdir()
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', 'tmproot')

        with session_run_root(None) as run_root:
            assert run_root.parent == Path.cwd() / 'tmproot'

    def it_names_the_temproot_setting_and_path_when_the_temproot_is_a_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        temproot = tmp_path / 'a-file'
        temproot.write_text('')
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(temproot))

        with pytest.raises(RunRootUnavailableError) as raised, session_run_root(None):
            pass  # pragma: no cover

        assert ('PYTEST_DEBUG_TEMPROOT' in str(raised.value), str(temproot) in str(raised.value)) == (True, True)

    def it_names_the_basetemp_setting_and_path_when_a_parent_of_the_basetemp_is_a_file(self, tmp_path: Path) -> None:
        (tmp_path / 'a-file').write_text('')
        basetemp = tmp_path / 'a-file' / '.tmp'

        with pytest.raises(RunRootUnavailableError) as raised, session_run_root(basetemp):
            pass  # pragma: no cover

        assert ('--basetemp' in str(raised.value), str(basetemp) in str(raised.value)) == (True, True)

    @_NEEDS_POSIX_PERMISSIONS
    def it_refuses_a_read_only_temproot_with_a_named_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        temproot = tmp_path / 'read-only'
        temproot.mkdir(mode=0o500)
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(temproot))

        try:
            with pytest.raises(RunRootUnavailableError, match='PYTEST_DEBUG_TEMPROOT'), session_run_root(None):
                pass  # pragma: no cover
        finally:
            temproot.chmod(0o700)


_SLEEP = 'import time; time.sleep(30)'
_ECHO_LAST_ARGUMENT = 'import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(sys.argv[-1])'


@pytest.mark.medium
class DescribeLaunchersUsePrivateBasetemps:
    def it_runs_a_scored_gremlin_with_a_basetemp_under_the_run_root(self, tmp_path: Path) -> None:
        run_root = tmp_path / 'root'
        run_root.mkdir()
        echoed = tmp_path / 'argument.txt'
        env = {**os.environ, RUN_TEMP_ROOT_ENV_VAR: str(run_root)}

        run_and_score([sys.executable, '-c', _ECHO_LAST_ARGUMENT, str(echoed)], cwd=str(tmp_path), env=env, timeout=30)

        assert Path(echoed.read_text().removeprefix('--basetemp=')).parent.parent == run_root

    def it_removes_a_scored_gremlin_folder_after_a_timeout(self, tmp_path: Path) -> None:
        env = {**os.environ, RUN_TEMP_ROOT_ENV_VAR: str(tmp_path)}

        with pytest.raises(subprocess.TimeoutExpired):
            run_and_score([sys.executable, '-c', _SLEEP], cwd=str(tmp_path), env=env, timeout=0.5)

        assert list(tmp_path.iterdir()) == []

    def it_runs_the_unmutated_timeout_rerun_with_a_basetemp_under_the_run_root(self, tmp_path: Path) -> None:
        run_root = tmp_path / 'root'
        run_root.mkdir()
        echoed = tmp_path / 'argument.txt'
        env = {**os.environ, RUN_TEMP_ROOT_ENV_VAR: str(run_root)}

        run_unmutated([sys.executable, '-c', _ECHO_LAST_ARGUMENT, str(echoed)], [], tmp_path, env, timeout=30)

        assert Path(echoed.read_text().removeprefix('--basetemp=')).parent.parent == run_root

    def it_runs_the_control_run_with_a_basetemp_under_the_run_root(self, tmp_path: Path) -> None:
        run_root = tmp_path / 'root'
        run_root.mkdir()
        echoed = tmp_path / 'argument.txt'
        env = {**os.environ, RUN_TEMP_ROOT_ENV_VAR: str(run_root)}

        run_control([sys.executable, '-c', _ECHO_LAST_ARGUMENT, str(echoed)], [], tmp_path, env, timeout=30)

        assert Path(echoed.read_text().removeprefix('--basetemp=')).parent.parent == run_root


def _echoed_basetemp(echoed: Path) -> Path:
    return Path(echoed.read_text().removeprefix('--basetemp='))


def _gremlin() -> Gremlin:
    return Gremlin(
        gremlin_id='g001',
        file_path='/path/to/source.py',
        line_number=1,
        original_node=ast.parse('x > 0', mode='eval').body,
        mutated_node=ast.parse('x >= 0', mode='eval').body,
        operator_name='comparison',
        description='> to >=',
    )


@pytest.mark.medium
class DescribeLaunchersTakeTheRunRootExplicitly:
    """A forkserver started before the run keeps its old environment, so no launcher may read the root from it."""

    def it_runs_a_serial_gremlin_under_the_run_root_it_is_given(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(RUN_TEMP_ROOT_ENV_VAR, raising=False)
        run_root = tmp_path / 'root'
        run_root.mkdir()
        echoed = tmp_path / 'argument.txt'
        command = [sys.executable, '-c', _ECHO_LAST_ARGUMENT, str(echoed)]

        _test_gremlin(_gremlin(), command, tmp_path, None, timeout=30, run_root=run_root)

        assert _echoed_basetemp(echoed).parent.parent == run_root

    @pytest.mark.parametrize('worker', [_run_gremlin_test, _run_one_gremlin], ids=['parallel', 'batch'])
    def it_runs_a_pooled_gremlin_under_the_payload_root_when_the_worker_environment_lacks_it(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, worker: _Worker
    ) -> None:
        monkeypatch.delenv(RUN_TEMP_ROOT_ENV_VAR, raising=False)
        run_root = tmp_path / 'root'
        run_root.mkdir()
        echoed = tmp_path / 'argument.txt'
        command = [sys.executable, '-c', _ECHO_LAST_ARGUMENT, str(echoed)]

        worker('g001', command, str(tmp_path), {RUN_TEMP_ROOT_ENV_VAR: str(run_root)}, 30)

        assert _echoed_basetemp(echoed).parent.parent == run_root

    @pytest.mark.parametrize('worker', [_run_gremlin_test, _run_one_gremlin], ids=['parallel', 'batch'])
    def it_ignores_a_root_the_worker_inherited_from_its_environment(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, worker: _Worker
    ) -> None:
        stale_root = tmp_path / 'stale'
        stale_root.mkdir()
        monkeypatch.setenv(RUN_TEMP_ROOT_ENV_VAR, str(stale_root))
        echoed = tmp_path / 'argument.txt'
        command = [sys.executable, '-c', _ECHO_LAST_ARGUMENT, str(echoed)]

        worker('g001', command, str(tmp_path), {}, 30)

        assert echoed.read_text() == str(echoed)


@pytest.mark.small
class DescribeRequiredRunRoot:
    def it_returns_the_session_run_root(self) -> None:
        assert required_run_root(Path('/runs/pg1')) == Path('/runs/pg1')

    def it_refuses_a_gremlin_session_with_no_run_root(self) -> None:
        with pytest.raises(MissingRunRootError, match='run root'):
            required_run_root(None)

    def it_refuses_a_control_run_in_a_session_with_no_run_root(self) -> None:
        with pytest.raises(MissingRunRootError):
            _unmutated_command_and_env(GremlinSession(enabled=True), Path('/project'))

    def it_hands_the_session_run_root_to_the_control_run_environment(self) -> None:
        _command, env = _unmutated_command_and_env(GremlinSession(enabled=True, run_root=Path('/runs/pg1')), Path('/p'))

        assert env.get(RUN_TEMP_ROOT_ENV_VAR) == str(Path('/runs/pg1'))

    def it_gives_the_control_run_the_session_root_rather_than_an_outer_one(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(RUN_TEMP_ROOT_ENV_VAR, str(Path('/outer/pg0')))
        session = GremlinSession(enabled=True, run_root=Path('/runs/pg1'))

        _command, env = _unmutated_command_and_env(session, Path('/p'))

        assert env.get(RUN_TEMP_ROOT_ENV_VAR) == str(Path('/runs/pg1'))
