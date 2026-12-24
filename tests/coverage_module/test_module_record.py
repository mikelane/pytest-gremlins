"""The pre-scan's record of the project modules it loaded (#1302)."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import sysconfig
import types

import pytest

from pytest_gremlins.coverage import module_record


def _module(file: str | None) -> types.ModuleType:
    module = types.ModuleType('m')
    module.__file__ = file
    return module


@pytest.mark.small
class DescribeAProjectFile:
    def it_keeps_a_module_outside_any_install(self, tmp_path: Path) -> None:
        file = str(tmp_path / 'scripts' / 'limits.py')

        assert module_record.project_file_of(_module(file)) == file

    def it_keeps_a_module_in_a_directory_whose_name_starts_with_this_plugin_s(self) -> None:
        file = f'{Path(module_record.__file__).parents[1]}_extra{os.sep}limits.py'

        assert module_record.project_file_of(_module(file)) == file

    def it_normalizes_a_path_through_a_parent_directory(self, tmp_path: Path) -> None:
        file = str(tmp_path / 'tests' / '..' / 'libs' / 'limits.py')

        assert module_record.project_file_of(_module(file)) == str(tmp_path / 'libs' / 'limits.py')

    @pytest.mark.parametrize(
        'file',
        [
            pytest.param(str(Path(sysconfig.get_paths()['stdlib']) / 'json' / '__init__.py'), id='the stdlib'),
            pytest.param('/x/lib/site-packages/pkg/a.py', id='site-packages'),
            pytest.param('/x/lib/dist-packages/pkg/a.py', id='dist-packages'),
            pytest.param(module_record.__file__, id='this plugin'),
            pytest.param('/x/ext.so', id='an extension module'),
            pytest.param(None, id='a module with no file'),
        ],
    )
    def it_leaves_out(self, file: str | None) -> None:
        assert module_record.project_file_of(_module(file)) is None


@pytest.mark.small
class DescribeTheRecordDirectoryOption:
    def it_takes_the_option_out_of_pytest_s_arguments(self) -> None:
        arguments = ['-q', f'{module_record.RECORD_DIR_OPTION}=/r', 'tests']

        assert module_record.args_without_record_dir(arguments) == (['-q', 'tests'], '/r')

    def it_returns_no_directory_without_the_option(self) -> None:
        assert module_record.args_without_record_dir(['-q']) == (['-q'], None)


@pytest.mark.medium
class DescribeReadingTheRecords:
    def it_reads_back_each_file_with_the_digest_of_its_content(self, tmp_path: Path) -> None:
        source = tmp_path / 'limits.py'
        source.write_bytes(b'LIMIT = 30\n')
        module_record.write_module_record(str(tmp_path), {'limits': _module(str(source)), 'json': json})

        assert module_record.read_module_records(str(tmp_path), 1) == {
            'limits': frozenset({(str(source), hashlib.sha256(b'LIMIT = 30\n').hexdigest())})
        }

    def it_marks_a_file_that_is_gone_when_the_record_is_written(self, tmp_path: Path) -> None:
        gone = str(tmp_path / 'gone.py')
        module_record.write_module_record(str(tmp_path), {'gone': _module(gone)})

        assert module_record.read_module_records(str(tmp_path), 1) == {
            'gone': frozenset({(gone, module_record.MISSING_SOURCE)})
        }

    def it_keeps_every_file_one_name_was_loaded_from(self, tmp_path: Path) -> None:
        (tmp_path / '1.json').write_text(json.dumps({'modules': [['limits', '/a/limits.py', 'x']]}), encoding='utf-8')
        (tmp_path / '2.json').write_text(json.dumps({'modules': [['limits', '/b/limits.py', 'y']]}), encoding='utf-8')

        assert module_record.read_module_records(str(tmp_path), 2) == {
            'limits': frozenset({('/a/limits.py', 'x'), ('/b/limits.py', 'y')})
        }

    @pytest.mark.parametrize(
        ('record', 'expected_processes'),
        [
            pytest.param('{"modules": []}', 2, id='a process left none'),
            pytest.param('{"modules": []}', 0, id='more records than processes'),
            pytest.param('{"modules": [', 1, id='a truncated record'),
            pytest.param('{"modules": [["limits", "/a/limits.py"]]}', 1, id='an entry without a digest'),
            pytest.param('[]', 1, id='no modules key'),
        ],
    )
    def it_reads_nothing_from(self, tmp_path: Path, record: str, expected_processes: int) -> None:
        (tmp_path / '1.json').write_text(record, encoding='utf-8')

        assert module_record.read_module_records(str(tmp_path), expected_processes) is None

    def it_reads_nothing_when_no_process_wrote_a_record(self, tmp_path: Path) -> None:
        assert module_record.read_module_records(str(tmp_path), 1) is None

    def it_reads_nothing_from_a_missing_directory(self, tmp_path: Path) -> None:
        assert module_record.read_module_records(str(tmp_path / 'gone'), 1) is None
