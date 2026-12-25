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
    def it_notes_test_code_reading_a_project_source_file(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, read: str
    ) -> None:
        tests = f'import inspect\nimport linecache\nimport sample\n\ndef test_read():\n    {read}\n'

        recording = _record(pytester, monkeypatch, tests)

        assert recording.unseen == {SOURCE_READ}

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
            pytest.param({'complete': True, 'entered': {}, 'unseen': [1]}, id='a reason is not a string'),
            pytest.param([], id='not an object'),
        ],
    )
    def it_returns_none_for_a_recording_it_cannot_trust(self, tmp_path: Path, payload: object) -> None:
        record_file = tmp_path / 'g001.json'
        record_file.write_text(json.dumps(payload))

        assert read_entry_recording(record_file) is None

    def it_reads_a_complete_recording(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'g001.json'
        record_file.write_text(json.dumps({'complete': True, 'entered': {'/p/a.py': ['f', 'g']}, 'unseen': []}))

        assert read_entry_recording(record_file) == EntryRecording({'/p/a.py': frozenset({'f', 'g'})}, frozenset())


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
