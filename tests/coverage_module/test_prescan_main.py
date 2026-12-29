"""The coverage pre-scan launcher runs pytest on the node ids it finds in a file (issue #485)."""

from __future__ import annotations

import os
import subprocess
import sys
import types
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

import pytest

from pytest_gremlins.coverage import prescan_main
from pytest_gremlins.coverage.module_record import (
    MISSING_SOURCE,
    RECORD_DIR_OPTION,
    read_module_records,
)
from pytest_gremlins.node_id_file import (
    NODE_IDS_FILE_OPTION,
    write_node_ids_file,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path

LOCAL_TESTS = """
import localmod


def test_local():
    assert localmod.VALUE == 1


def test_other():
    assert 0
"""


def _end_the_session(plugins: Sequence[prescan_main.SessionEnd], *, cut_short: bool = False) -> None:
    session = MagicMock(spec=pytest.Session)
    session.shouldstop = False
    session.shouldfail = 'stopping after 1 failures' if cut_short else False
    for plugin in plugins:
        plugin.pytest_sessionfinish(session=session)


def _record_pytest_main(monkeypatch: pytest.MonkeyPatch, exit_code: int = 0) -> list[list[str]]:
    received: list[list[str]] = []

    def fake_main(args: list[str], plugins: Sequence[prescan_main.SessionEnd] = ()) -> int:
        received.append(list(args))
        _end_the_session(plugins)
        return exit_code

    monkeypatch.setattr(pytest, 'main', fake_main)
    return received


@pytest.mark.medium
class DescribePrescanMain:
    def it_hands_pytest_the_original_arguments_followed_by_the_ids(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        received = _record_pytest_main(monkeypatch)
        option = f'{NODE_IDS_FILE_OPTION}={write_node_ids_file(["a.py::t1", "b.py::t2"], tmp_path)}'

        prescan_main.main(['-p', 'no:gremlins', '--tb=no', option, '-q'])

        assert received == [['-p', 'no:gremlins', '--tb=no', '-q', 'a.py::t1', 'b.py::t2']]

    def it_keeps_the_record_directory_option_from_pytest(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        received = _record_pytest_main(monkeypatch)

        prescan_main.main(['-q', f'{RECORD_DIR_OPTION}={tmp_path}'])

        assert received == [['-q']]

    def it_records_the_project_modules_loaded_when_the_session_ends(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        loaded = tmp_path / 'scripts' / 'limits.py'

        def load_a_module(_args: list[str], plugins: Sequence[prescan_main.SessionEnd] = ()) -> int:
            module = types.ModuleType('limits_1302')
            module.__file__ = str(loaded)
            monkeypatch.setitem(sys.modules, 'limits_1302', module)
            _end_the_session(plugins)
            return 1

        monkeypatch.setattr(pytest, 'main', load_a_module)

        prescan_main.main(['-q', f'{RECORD_DIR_OPTION}={tmp_path}'])

        records = read_module_records(str(tmp_path), 1)

        assert records is not None
        assert records['limits_1302'] == frozenset({(str(loaded), MISSING_SOURCE)})

    @pytest.mark.parametrize(
        'exit_code',
        [
            pytest.param(pytest.ExitCode.INTERRUPTED, id='interrupted'),
            pytest.param(pytest.ExitCode.INTERNAL_ERROR, id='an internal error'),
            pytest.param(pytest.ExitCode.USAGE_ERROR, id='a usage error'),
            pytest.param(pytest.ExitCode.NO_TESTS_COLLECTED, id='no tests collected'),
            pytest.param(3, id='a code pytest.exit chose'),
        ],
    )
    def it_writes_no_record_when_the_session_did_not_finish(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int
    ) -> None:
        _record_pytest_main(monkeypatch, exit_code=exit_code)

        prescan_main.main(['-q', f'{RECORD_DIR_OPTION}={tmp_path}'])

        assert read_module_records(str(tmp_path), 1) is None

    def it_writes_no_record_when_the_session_was_cut_short(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def stop_after_a_failure(_args: list[str], plugins: Sequence[prescan_main.SessionEnd] = ()) -> int:
            _end_the_session(plugins, cut_short=True)
            return 1

        monkeypatch.setattr(pytest, 'main', stop_after_a_failure)

        prescan_main.main(['-q', f'{RECORD_DIR_OPTION}={tmp_path}'])

        assert read_module_records(str(tmp_path), 1) is None

    def it_returns_the_exit_code_of_pytest(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _record_pytest_main(monkeypatch, exit_code=5)

        assert prescan_main.main(['-q']) == 5

    def it_takes_its_arguments_from_the_command_line_by_default(self, monkeypatch: pytest.MonkeyPatch) -> None:
        received = _record_pytest_main(monkeypatch)
        monkeypatch.setattr(sys, 'argv', ['prescan_main', '-q', 'a.py::t'])

        prescan_main.main()

        assert received == [['-q', 'a.py::t']]


@pytest.mark.medium
class DescribePrescanMainUnderCoverage:
    """``coverage run -m prescan_main`` must behave like ``coverage run -m pytest``."""

    def it_keeps_the_working_directory_importable(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        (project / 'localmod.py').write_text('VALUE = 1\n', encoding='utf-8')
        (project / 'tests').mkdir()
        (project / 'tests' / 'test_local.py').write_text(LOCAL_TESTS, encoding='utf-8')
        rcfile = tmp_path / 'rc'
        rcfile.write_text('[run]\nsource = .\n', encoding='utf-8')
        option = f'{NODE_IDS_FILE_OPTION}={write_node_ids_file(["tests/test_local.py::test_local"], tmp_path)}'
        environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}

        completed = subprocess.run(
            [
                sys.executable,
                '-m',
                'coverage',
                'run',
                f'--rcfile={rcfile}',
                '-m',
                'pytest_gremlins.coverage.prescan_main',
                '-p',
                'no:cacheprovider',
                '-o',
                'addopts=',
                '--tb=short',
                '-q',
                option,
            ],
            cwd=project,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert '1 passed' in completed.stdout


TWO_FAILING_TESTS = """
def test_first():
    assert 0


def test_second():
    assert 0
"""


@pytest.mark.medium
class DescribeAPrescanSessionPytestStopsEarly:
    @pytest.mark.parametrize('stop_option', ['-x', '--maxfail=1'])
    def it_writes_no_record(self, tmp_path: Path, stop_option: str) -> None:
        (tmp_path / 'test_two.py').write_text(TWO_FAILING_TESTS, encoding='utf-8')
        record_dir = tmp_path / 'records'
        record_dir.mkdir()
        environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}

        completed = subprocess.run(
            [
                sys.executable,
                '-m',
                'pytest_gremlins.coverage.prescan_main',
                '-p',
                'no:cacheprovider',
                '-o',
                'addopts=',
                '-q',
                stop_option,
                f'{RECORD_DIR_OPTION}={record_dir}',
                'test_two.py',
            ],
            cwd=tmp_path,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        assert completed.returncode == pytest.ExitCode.TESTS_FAILED, completed.stdout + completed.stderr
        assert read_module_records(str(record_dir), 1) is None

    def it_writes_the_record_of_a_session_that_ran_every_test(self, tmp_path: Path) -> None:
        (tmp_path / 'test_two.py').write_text(TWO_FAILING_TESTS, encoding='utf-8')
        record_dir = tmp_path / 'records'
        record_dir.mkdir()
        environment = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}

        subprocess.run(
            [
                sys.executable,
                '-m',
                'pytest_gremlins.coverage.prescan_main',
                '-p',
                'no:cacheprovider',
                '-o',
                'addopts=',
                '-q',
                f'{RECORD_DIR_OPTION}={record_dir}',
                'test_two.py',
            ],
            cwd=tmp_path,
            env=environment,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        assert read_module_records(str(record_dir), 1) is not None


@pytest.mark.medium
class DescribeTheImportPathAPrescanSessionNotes:
    @pytest.mark.parametrize('entry', ['', '.'])
    def it_holds_every_directory_a_relative_entry_stood_for(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entry: str
    ) -> None:
        hidden = tmp_path / '.ci'
        hidden.mkdir()
        monkeypatch.setattr(sys, 'path', [entry])
        monkeypatch.chdir(tmp_path)
        session_end = prescan_main.SessionEnd()
        session_end.pytest_collection_finish()
        monkeypatch.chdir(hidden)

        session_end.pytest_collection_finish()

        assert {str(tmp_path), str(hidden)} <= session_end.import_path

    def it_leaves_the_session_alone_when_the_working_directory_is_gone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def _refuse() -> str:
            raise FileNotFoundError

        monkeypatch.setattr(sys, 'path', ['/kept', '.'])
        monkeypatch.setattr(os, 'getcwd', _refuse)
        session_end = prescan_main.SessionEnd()

        session_end.pytest_collection_finish()

        assert os.path.abspath('/kept') in session_end.import_path  # noqa: PTH100
