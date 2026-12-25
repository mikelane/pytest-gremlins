"""Entry recording: a gremlin's child notes the project code it entered and what a recording cannot see."""

from __future__ import annotations

import json
import sys
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.parallel.entry_recording import (
    CHILD_PROCESS,
    ENTRY_RECORD_DIR_ENV_VAR,
    ENTRY_RECORDER_PLUGIN_MODULE,
    SOURCE_READ,
    EntryRecording,
    Recordable,
    read_entry_recording,
    record_file_for,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures('utf8_child_output')

needs_monitoring = pytest.mark.skipif(sys.version_info < (3, 12), reason='sys.monitoring arrived in Python 3.12')

_SAMPLE = """
def used(x):
    return helper(x) + 1


def helper(x):
    return (lambda y: y * 2)(x)


def unused(x):
    return x
"""


def _record(pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, tests: str, *args: str) -> EntryRecording:
    pytester.makepyfile(sample=_SAMPLE, test_sample=tests)
    record_dir = pytester.path / 'records'
    record_dir.mkdir()
    monkeypatch.setenv(ENTRY_RECORD_DIR_ENV_VAR, str(record_dir))
    monkeypatch.setenv('ACTIVE_GREMLIN', 'sample_g001')
    monkeypatch.setenv('GREMLIN_ROOTDIR', str(pytester.path))
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
    pytester.runpytest_subprocess('-p', ENTRY_RECORDER_PLUGIN_MODULE, '-p', 'no:cacheprovider', *args)
    recording = read_entry_recording(record_file_for(record_dir, 'sample_g001'))
    assert recording is not None
    return recording


def _entered_in(recording: EntryRecording, path: Path) -> frozenset[str]:
    return recording.entered.get(str(path), frozenset())


@pytest.mark.medium
@needs_monitoring
class DescribeEntryRecording:
    def it_records_the_project_code_a_run_entered(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recording = _record(
            pytester, monkeypatch, 'import sample\n\ndef test_used():\n    assert sample.used(1) == 3\n'
        )

        assert _entered_in(recording, pytester.path / 'sample.py') == {
            '<module>',
            'used',
            'helper',
            'helper.<locals>.<lambda>',
        }

    def it_records_code_a_thread_entered(self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
        tests = (
            'import threading\nimport sample\n\n'
            'def test_thread():\n'
            '    worker = threading.Thread(target=sample.unused, args=(1,))\n'
            '    worker.start()\n'
            '    worker.join()\n'
        )

        recording = _record(pytester, monkeypatch, tests)

        assert 'unused' in _entered_in(recording, pytester.path / 'sample.py')

    def it_sees_nothing_it_cannot_record_in_a_plain_run(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recording = _record(
            pytester, monkeypatch, 'import sample\n\ndef test_used():\n    assert sample.used(1) == 3\n'
        )

        assert recording.unseen == frozenset()

    def it_does_not_count_pytest_formatting_a_failure_as_a_source_read(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recording = _record(
            pytester, monkeypatch, 'import sample\n\ndef test_used():\n    assert sample.used(1) == 4\n', '--tb=long'
        )

        assert recording.unseen == frozenset()

    def it_notes_a_child_process(self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
        tests = 'import subprocess\nimport sys\n\ndef test_child():\n    subprocess.run([sys.executable, "-c", "1"])\n'

        recording = _record(pytester, monkeypatch, tests)

        assert recording.unseen == {CHILD_PROCESS}

    @pytest.mark.parametrize('method', ['spawn', 'forkserver'])
    def it_notes_a_multiprocessing_child(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, method: str
    ) -> None:
        tests = (
            'import multiprocessing\nimport sample\n\n'
            'def test_child():\n'
            f'    child = multiprocessing.get_context({method!r}).Process(target=sample.unused, args=(1,))\n'
            '    child.start()\n'
            '    child.join()\n'
        )

        recording = _record(pytester, monkeypatch, tests)

        assert recording.unseen == {CHILD_PROCESS}

    def it_notes_a_subinterpreter(self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
        tests = (
            'try:\n    import _interpreters as interpreters\n'
            'except ImportError:\n    import _xxsubinterpreters as interpreters\n\n'
            'def test_interpreter():\n'
            '    interpreters.destroy(interpreters.create())\n'
        )

        recording = _record(pytester, monkeypatch, tests)

        assert recording.unseen == {CHILD_PROCESS}

    @pytest.mark.parametrize(
        'read',
        [
            pytest.param('inspect.getsource(sample.unused)', id='inspect.getsource'),
            pytest.param('open(sample.__file__).read()', id='open'),
            pytest.param('linecache.getline(sample.__file__, 2)', id='linecache'),
        ],
    )
    def it_names_the_project_source_file_test_code_reads(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, read: str
    ) -> None:
        tests = f'import inspect\nimport linecache\nimport sample\n\ndef test_read():\n    {read}\n'

        recording = _record(pytester, monkeypatch, tests)

        assert (recording.unseen, recording.read) == (frozenset(), {str(pytester.path / 'sample.py')})

    def it_names_every_project_source_file_a_run_reads(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytester.makepyfile(other='VALUE = 1\n')
        tests = (
            'import other\nimport sample\n\ndef test_read():\n'
            '    open(sample.__file__).close()\n    open(other.__file__).close()\n'
        )

        recording = _record(pytester, monkeypatch, tests)

        assert recording.read == {str(pytester.path / 'sample.py'), str(pytester.path / 'other.py')}

    def it_notes_a_child_process_beside_a_named_read(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tests = (
            'import subprocess\nimport sys\nimport sample\n\ndef test_read():\n'
            '    open(sample.__file__).close()\n    subprocess.run([sys.executable, "-c", "1"])\n'
        )

        recording = _record(pytester, monkeypatch, tests)

        assert (recording.unseen, recording.read) == ({CHILD_PROCESS}, {str(pytester.path / 'sample.py')})

    def it_names_no_file_for_a_read_of_a_file_that_is_not_python_source(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytester.makefile('.txt', data='x')
        tests = 'import sample\n\ndef test_read():\n    open("data.txt").close()\n'

        recording = _record(pytester, monkeypatch, tests)

        assert (recording.unseen, recording.read) == (frozenset(), frozenset())

    def it_notes_an_unplaceable_read_when_a_path_is_opened_relative_to_a_directory_descriptor(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        tests = (
            'import os\nimport pathlib\n\ndef test_read():\n'
            "    pathlib.Path('data.txt').write_text('x')\n    root = os.open('.', os.O_RDONLY)\n"
            "    os.close(os.open('data.txt', os.O_RDONLY, dir_fd=root))\n"
        )

        recording = _record(pytester, monkeypatch, tests)

        assert recording.unseen == {SOURCE_READ}

    @pytest.mark.parametrize(
        'read',
        [
            pytest.param('os.close(os.open(sample.__file__, os.O_RDONLY))', id='os.open'),
            pytest.param('io.open_code(sample.__file__).close()', id='io.open_code'),
            pytest.param('pathlib.Path(sample.__file__).read_text()', id='Path.read_text'),
            pytest.param('tokenize.open(sample.__file__).close()', id='tokenize.open'),
            pytest.param("pkgutil.get_data('sample', 'sample.py')", id='pkgutil.get_data'),
            pytest.param('sample.__loader__.get_data(sample.__file__)', id='loader.get_data'),
            pytest.param("sample.__loader__.get_source('sample')", id='loader.get_source'),
            pytest.param('_io.open(sample.__file__).close()', id='_io.open'),
            pytest.param('_io.open_code(sample.__file__).close()', id='_io.open_code'),
            pytest.param('os.close(posix.open(sample.__file__, os.O_RDONLY))', id='posix.open'),
            pytest.param('early_open(sample.__file__).close()', id='from io import open'),
            pytest.param(
                'fd = os.open(sample.__file__, os.O_RDONLY)\n    mmap.mmap(fd, 0, access=mmap.ACCESS_READ).close()',
                id='mmap',
            ),
        ],
    )
    def it_names_a_file_read_through_any_opening_entry_point(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, read: str
    ) -> None:
        tests = (
            'import _io\nimport io\nimport mmap\nimport os\nimport pathlib\n'
            'import pkgutil\nimport posix\nimport tokenize\n'
            f'from io import open as early_open\nimport sample\n\ndef test_read():\n    {read}\n'
        )

        recording = _record(pytester, monkeypatch, tests)

        assert (recording.unseen, recording.read) == (frozenset(), {str(pytester.path / 'sample.py')})

    @pytest.mark.parametrize(
        'launch',
        [
            pytest.param('os.system("true")', id='os.system'),
            pytest.param('os.waitpid(os.posix_spawnp("true", ["true"], dict(os.environ)), 0)', id='os.posix_spawnp'),
            pytest.param('os.popen("true").read()', id='os.popen'),
            pytest.param('pid = os.fork()\n    pid or os._exit(0)\n    os.waitpid(pid, 0)', id='os.fork'),
            pytest.param('pid, _fd = pty.fork()\n    pid or os._exit(0)\n    os.waitpid(pid, 0)', id='pty.fork'),
        ],
    )
    def it_notes_a_child_started_through_any_launcher(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, launch: str
    ) -> None:
        tests = f'import os\nimport pty\n\ndef test_launch():\n    {launch}\n'

        recording = _record(pytester, monkeypatch, tests)

        assert recording.unseen == {CHILD_PROCESS}

    def it_does_not_hook_audit_events(self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch) -> None:
        tests = 'import sys\nimport sample\n\ndef test_audit():\n    sys.audit("open", sample.__file__, "r", 0)\n'

        recording = _record(pytester, monkeypatch, tests)

        assert recording.unseen == frozenset()

    def it_records_nothing_when_open_would_warn_about_a_default_encoding(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytester.makepyfile(sample=_SAMPLE, test_sample='import sample\n\ndef test_used():\n    sample.used(1)\n')
        record_dir = pytester.path / 'records'
        record_dir.mkdir()
        monkeypatch.setenv(ENTRY_RECORD_DIR_ENV_VAR, str(record_dir))
        monkeypatch.setenv('ACTIVE_GREMLIN', 'sample_g001')
        monkeypatch.setenv('GREMLIN_ROOTDIR', str(pytester.path))
        monkeypatch.setenv('PYTHONWARNDEFAULTENCODING', '1')

        pytester.runpytest_subprocess('-p', ENTRY_RECORDER_PLUGIN_MODULE, '-p', 'no:cacheprovider')

        assert list(record_dir.iterdir()) == []

    def it_writes_nothing_for_a_run_with_no_active_gremlin(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytester.makepyfile(sample=_SAMPLE, test_sample='import sample\n\ndef test_used():\n    sample.used(1)\n')
        record_dir = pytester.path / 'records'
        record_dir.mkdir()
        monkeypatch.setenv(ENTRY_RECORD_DIR_ENV_VAR, str(record_dir))
        monkeypatch.delenv('ACTIVE_GREMLIN', raising=False)
        monkeypatch.setenv('GREMLIN_ROOTDIR', str(pytester.path))

        pytester.runpytest_subprocess('-p', ENTRY_RECORDER_PLUGIN_MODULE)

        assert list(record_dir.iterdir()) == []


@pytest.mark.medium
class DescribeReadEntryRecording:
    @pytest.mark.parametrize(
        'payload',
        [
            pytest.param({'entered': {}, 'unseen': []}, id='not marked complete'),
            pytest.param({'complete': True, 'entered': [], 'unseen': []}, id='entered is not a mapping'),
            pytest.param({'complete': True, 'entered': {'a.py': 'f'}, 'unseen': []}, id='names are not a list'),
            pytest.param({'complete': True, 'entered': {}, 'unseen': [1], 'read': []}, id='a reason is not a string'),
            pytest.param({'complete': True, 'entered': {}, 'unseen': []}, id='an older recording that names no reads'),
            pytest.param({'complete': True, 'entered': {}, 'unseen': [], 'read': 'a.py'}, id='reads are not a list'),
            pytest.param({'complete': True, 'entered': {}, 'unseen': [], 'read': [1]}, id='a read is not a string'),
            pytest.param([], id='not an object'),
        ],
    )
    def it_returns_none_for_a_recording_it_cannot_trust(self, tmp_path: Path, payload: object) -> None:
        record_file = tmp_path / 'g001.json'
        record_file.write_text(json.dumps(payload))

        assert read_entry_recording(record_file) is None

    def it_reads_a_complete_recording(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'g001.json'
        record_file.write_text(
            json.dumps({'complete': True, 'entered': {'/p/a.py': ['f', 'g']}, 'unseen': [], 'read': ['/p/b.py']})
        )

        assert read_entry_recording(record_file) == EntryRecording(
            {'/p/a.py': frozenset({'f', 'g'})}, frozenset(), frozenset({'/p/b.py'})
        )


@pytest.mark.medium
class DescribeRecordable:
    def it_attributes_a_file_under_rootdir(self, tmp_path: Path) -> None:
        assert Recordable(str(tmp_path))(str(tmp_path / 'pkg' / 'mod.py'))

    def it_attributes_a_file_spelled_through_rootdir_s_resolved_path(self, tmp_path: Path) -> None:
        (tmp_path / 'real').mkdir()
        (tmp_path / 'link').symlink_to(tmp_path / 'real')

        assert Recordable(str(tmp_path / 'link'))(str(tmp_path / 'real' / 'mod.py'))

    @pytest.mark.parametrize(
        'name',
        [
            pytest.param('outside/mod.py', id='outside rootdir'),
            pytest.param('root/.venv/lib/site-packages/pkg/mod.py', id='site-packages under rootdir'),
            pytest.param('<string>', id='no file'),
        ],
    )
    def it_does_not_attribute(self, tmp_path: Path, name: str) -> None:
        filename = name if name.startswith('<') else str(tmp_path / name)

        assert not Recordable(str(tmp_path / 'root'))(filename)


_TRANSPARENCY_TESTS = """\
import _io
import builtins
import inspect
import io
import os
import pickle
import posix
import warnings

import pytest


def test_open_is_one_object():
    assert builtins.open is io.open is _io.open


def test_openers_pickle_to_themselves():
    for opener in (open, io.open_code, os.open, os.system):
        assert pickle.loads(pickle.dumps(opener)) is opener


def test_open_keeps_its_signature():
    assert str(inspect.signature(open)).startswith("(file, mode='r', buffering=-1")


def test_open_raises_what_it_raised():
    with pytest.raises(FileNotFoundError) as error:
        open('missing.txt')
    assert error.value.filename == 'missing.txt'


def test_open_reports_bad_arguments_itself():
    with pytest.raises(TypeError, match='open'):
        open()


def test_a_binary_line_buffering_warning_points_at_the_caller():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        open(__file__, 'rb', buffering=1).close()
        open(__file__, 'rb', 1).close()
    assert [(w.category, w.filename) for w in caught] == [(RuntimeWarning, __file__)] * 2


def test_a_module_scoped_error_filter_still_catches_that_warning():
    with warnings.catch_warnings():
        warnings.filterwarnings('error', category=RuntimeWarning, module='test_transparency')
        with pytest.raises(RuntimeWarning):
            open(__file__, 'rb', buffering=1)
"""


@pytest.mark.medium
@needs_monitoring
class DescribeTheRecorderSeenFromTheRun:
    def it_leaves_the_entry_points_behaving_as_they_did(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytester.makepyfile(sample=_SAMPLE, test_transparency=_TRANSPARENCY_TESTS)
        record_dir = pytester.path / 'records'
        record_dir.mkdir()
        monkeypatch.setenv(ENTRY_RECORD_DIR_ENV_VAR, str(record_dir))
        monkeypatch.setenv('ACTIVE_GREMLIN', 'sample_g001')
        monkeypatch.setenv('GREMLIN_ROOTDIR', str(pytester.path))

        result = pytester.runpytest_subprocess('-p', ENTRY_RECORDER_PLUGIN_MODULE, '-p', 'no:cacheprovider')

        result.assert_outcomes(passed=7)

    def it_keeps_its_frames_out_of_a_failing_conftest_s_traceback(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        pytester.makeconftest("open('missing.txt')\n")
        pytester.makepyfile(test_nothing='def test_nothing():\n    pass\n')
        record_dir = pytester.path / 'records'
        record_dir.mkdir()
        monkeypatch.setenv(ENTRY_RECORD_DIR_ENV_VAR, str(record_dir))
        monkeypatch.setenv('ACTIVE_GREMLIN', 'sample_g001')
        monkeypatch.setenv('GREMLIN_ROOTDIR', str(pytester.path))

        result = pytester.runpytest_subprocess('-p', ENTRY_RECORDER_PLUGIN_MODULE, '-p', 'no:cacheprovider')

        assert 'entry_recording' not in result.stdout.str() + result.stderr.str()
