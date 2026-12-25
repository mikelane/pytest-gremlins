"""Each gremlin run gets its own pytest temporary folder (#1317).

Parallel gremlin runs that share one ``--basetemp`` delete each other's files, and runs that share the default
``pytest-of-<user>`` folder trip over each other's cleanup. The launcher gives every run a private ``--basetemp`` under
the session's run folder, placed last so it overrides a ``--basetemp`` from addopts or ``PYTEST_ADDOPTS``.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from pytest_gremlins.control_run import (
    run_control,
    run_unmutated,
)
from pytest_gremlins.parallel.run_scoring import run_and_score
from pytest_gremlins.parallel.run_temp import (
    RUN_TEMP_ROOT_ENV_VAR,
    private_basetemp,
    published_run_root,
)


def _basetemp_of(command: list[str]) -> Path:
    return Path(command[-1].removeprefix('--basetemp='))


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

    def it_leaves_the_command_alone_without_a_run_root(self) -> None:
        with private_basetemp(['pytest', '-q'], {'KEEP': '1'}) as (command, env):
            names = sorted(env)

        assert (command, names) == (['pytest', '-q'], ['KEEP'])


@pytest.mark.medium
class DescribePublishedRunRoot:
    def it_makes_the_run_root_under_the_session_basetemp_and_its_missing_parents(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv(RUN_TEMP_ROOT_ENV_VAR, raising=False)
        basetemp = tmp_path / 'missing' / '.tmp'

        with published_run_root(basetemp) as run_root:
            assert run_root.parent == basetemp
            assert run_root.is_dir()

    def it_makes_the_run_root_under_the_debug_temproot_without_a_basetemp(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(tmp_path))

        with published_run_root(None) as run_root:
            assert run_root.parent == tmp_path

    def it_publishes_the_run_root_to_launchers_while_open(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(tmp_path))

        with published_run_root(None) as run_root:
            assert os.environ[RUN_TEMP_ROOT_ENV_VAR] == str(run_root)

    def it_withdraws_the_run_root_and_removes_it_with_leftovers_afterwards(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_DEBUG_TEMPROOT', str(tmp_path))
        monkeypatch.delenv(RUN_TEMP_ROOT_ENV_VAR, raising=False)

        with published_run_root(None) as run_root:
            (run_root / '0' / 'b').mkdir(parents=True)

        published = os.environ.get(RUN_TEMP_ROOT_ENV_VAR)
        assert (published, list(tmp_path.iterdir())) == (None, [])

    def it_keeps_the_session_basetemp_itself(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(RUN_TEMP_ROOT_ENV_VAR, raising=False)
        (tmp_path / 'test_main0').mkdir()

        with published_run_root(tmp_path):
            pass

        assert [path.name for path in tmp_path.iterdir()] == ['test_main0']

    def it_restores_a_run_root_that_was_already_published(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv(RUN_TEMP_ROOT_ENV_VAR, 'outer')

        with published_run_root(tmp_path):
            pass

        assert os.environ[RUN_TEMP_ROOT_ENV_VAR] == 'outer'

    def it_names_the_run_root_shortly_for_socket_paths(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv(RUN_TEMP_ROOT_ENV_VAR, raising=False)

        with published_run_root(tmp_path) as run_root:
            assert len(run_root.name) <= len('pgXXXXXXXX')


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
            run_and_score(
                [sys.executable, '-c', 'import time; time.sleep(30)'], cwd=str(tmp_path), env=env, timeout=0.5
            )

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
