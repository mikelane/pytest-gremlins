"""Entry reuse decisions: an old verdict is reused only when nothing its run entered, and nothing outside, changed."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.cache.entry_reuse import (
    EntryRecord,
    EntryReuse,
    mutation_identities,
    record_from_recording,
    reused_row,
)
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel.entry_recording import (
    CHILD_PROCESS,
    EntryRecording,
)

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_gremlins.cache.types import CachedGremlinResult

_LIB = """\
LIMIT = 3


def unused(x):
    return x - LIMIT


def used(x):
    return helper(x) + 1


def helper(x):
    return x * 2


def last_unused(x):
    return x
"""

_OTHER = 'def far():\n    return 1\n'

_ROW: CachedGremlinResult = {'status': 'zapped', 'killing_test': 'test_lib.py::test_used', 'execution_time_ms': 5.0}
_TESTS = ['test_lib.py::test_used']
_ENTERED = EntryRecording({'lib.py': frozenset({'<module>', 'used', 'helper'})}, frozenset())


def _record(
    recording: EntryRecording = _ENTERED,
    sources: dict[str, str] | None = None,
    row: CachedGremlinResult = _ROW,
    own: tuple[str, str] = ('lib.py', 'used'),
) -> EntryRecord | None:
    return record_from_recording(row, _TESTS, recording, sources or {'lib.py': _LIB, 'other.py': _OTHER}, own)


def _reused(old: str, new: str, *, file: str = 'lib.py', tests: list[str] = _TESTS) -> CachedGremlinResult | None:
    record = _record()
    assert record is not None
    sources = {'lib.py': _LIB, 'other.py': _OTHER}
    assert sources[file].count(old) == 1
    sources[file] = sources[file].replace(old, new)
    return reused_row(record, tests, sources)


@pytest.mark.small
class DescribeReusedRow:
    def it_reuses_the_verdict_when_nothing_changed(self) -> None:
        assert _reused('LIMIT = 3', 'LIMIT = 3') == _ROW

    def it_reuses_the_verdict_after_an_edit_to_a_function_the_run_never_entered(self) -> None:
        assert _reused('return x - LIMIT', 'return x + LIMIT') == _ROW

    def it_reuses_the_verdict_after_a_longer_body_in_the_last_function_which_moves_no_other_code(self) -> None:
        assert _reused('    return x\n', '    y = x\n    return y\n') == _ROW

    def it_reuses_the_verdict_after_an_edit_in_another_covered_file_outside_any_entered_function(self) -> None:
        assert _reused('return 1', 'return 2', file='other.py') == _ROW

    @pytest.mark.parametrize(
        ('old', 'new', 'file'),
        [
            pytest.param('return x * 2', 'return x * 3', 'lib.py', id='an entered function'),
            pytest.param('return helper(x) + 1', 'return helper(x) + 2', 'lib.py', id='the gremlin function'),
            pytest.param('LIMIT = 3', 'LIMIT = 4', 'lib.py', id='a module constant'),
            pytest.param('def helper(x):', 'def helper(x=1):', 'lib.py', id='a default value'),
            pytest.param(
                '    return x - LIMIT\n', '    y = x\n    return y - LIMIT\n', 'lib.py', id='a line shift of later code'
            ),
            pytest.param('def far():', 'def far(a=1):', 'other.py', id='outside code in another covered file'),
        ],
    )
    def it_reruns_after_an_edit_the_run_may_depend_on(self, old: str, new: str, file: str) -> None:
        assert _reused(old, new, file=file) is None

    def it_reruns_when_the_selection_changed_order(self) -> None:
        record = _record()
        assert record is not None

        assert reused_row(record, ['test_lib.py::test_b', *_TESTS], {'lib.py': _LIB, 'other.py': _OTHER}) is None

    def it_reruns_when_a_covered_file_was_added(self) -> None:
        record = _record()
        assert record is not None

        assert reused_row(record, _TESTS, {'lib.py': _LIB, 'other.py': _OTHER, 'new.py': ''}) is None

    def it_reruns_when_a_covered_file_was_removed(self) -> None:
        record = _record()
        assert record is not None

        assert reused_row(record, _TESTS, {'lib.py': _LIB}) is None

    def it_reruns_when_a_covered_file_no_longer_parses(self) -> None:
        record = _record()
        assert record is not None

        assert reused_row(record, _TESTS, {'lib.py': 'def broken(:\n', 'other.py': _OTHER}) is None

    def it_survives_a_round_trip_through_json(self) -> None:
        record = _record()
        assert record is not None

        assert EntryRecord.from_json(record.to_json()) == record

    @pytest.mark.parametrize(
        'text',
        [
            pytest.param('not json', id='not json'),
            pytest.param('[]', id='not an object'),
            pytest.param('{}', id='empty'),
        ],
    )
    def it_reads_no_record_from_text_it_cannot_trust(self, text: str) -> None:
        assert EntryRecord.from_json(text) is None


@pytest.mark.small
class DescribeRecordFromRecording:
    @pytest.mark.parametrize(
        'status',
        [pytest.param('timeout', id='timeout'), pytest.param('error', id='error')],
    )
    def it_keeps_no_record_of_a_verdict_other_than_zapped_or_survived(self, status: str) -> None:
        assert _record(row={'status': status, 'killing_test': None, 'execution_time_ms': 1.0}) is None

    def it_keeps_no_record_of_a_run_that_did_something_the_recording_cannot_see(self) -> None:
        assert _record(EntryRecording(_ENTERED.entered, frozenset({CHILD_PROCESS}))) is None

    def it_keeps_no_record_when_the_run_entered_code_the_file_does_not_define(self) -> None:
        assert _record(EntryRecording({'lib.py': frozenset({'exec_made'})}, frozenset())) is None

    def it_ignores_code_entered_in_files_outside_the_covered_set(self) -> None:
        recording = EntryRecording({**_ENTERED.entered, 'test_lib.py': frozenset({'test_used'})}, frozenset())

        assert _record(recording) == _record()

    def it_keeps_a_record_of_a_survivor(self) -> None:
        assert _record(row={'status': 'survived', 'killing_test': None, 'execution_time_ms': 1.0}) is not None


_TWICE = """\
def total(a, b, c):
    return a + b + c
"""


def _plus(gremlin_id: str, column: int) -> Gremlin:
    node = ast.parse('a + b', mode='eval').body
    node.col_offset = column
    return Gremlin(gremlin_id, '/p/lib.py', 2, node, node, 'arithmetic', '+ to -')


@pytest.mark.small
class DescribeMutationIdentities:
    def it_keeps_a_gremlin_s_identity_when_an_identical_mutation_before_it_drops_out(self) -> None:
        first, second = _plus('lib_g001', 11), _plus('lib_g002', 15)
        both = mutation_identities([first, second], {'/p/lib.py': _TWICE}, {'/p/lib.py': 'lib.py'})
        alone = mutation_identities([second], {'/p/lib.py': _TWICE}, {'/p/lib.py': 'lib.py'})

        assert (alone['lib_g002'], alone['lib_g002'] == both['lib_g001']) == (both['lib_g002'], False)


@pytest.mark.small
class DescribeShapeReuse:
    def it_parses_each_covered_file_once_however_many_gremlins_use_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sources = {'lib.py': _LIB + '# parsed once\n', 'other.py': _OTHER + '# parsed once\n'}
        parses: list[str] = []
        parse = ast.parse
        monkeypatch.setattr(
            ast, 'parse', lambda source, *rest, **options: parses.append(source) or parse(source, *rest, **options)
        )

        for _ in range(3):
            record = _record(sources=sources)
            assert record is not None
            reused_row(record, _TESTS, sources)

        assert len(parses) == len(sources)


@pytest.mark.small
class DescribeAContentOnlyFile:
    def it_rejects_any_edit_to_it_even_in_a_function_no_run_entered(self) -> None:
        sources = {'lib.py': _LIB, 'other.py': _OTHER}
        record = record_from_recording(
            _ROW, _TESTS, _ENTERED, sources, ('lib.py', 'used'), content_only=frozenset({'other.py'})
        )
        assert record is not None

        edited = {**sources, 'other.py': _OTHER.replace('return 1', 'return 2')}

        assert reused_row(record, _TESTS, edited, content_only=frozenset({'other.py'})) is None

    def it_keeps_a_record_whose_run_entered_code_it_cannot_trace_there(self) -> None:
        recording = EntryRecording({**_ENTERED.entered, 'other.py': frozenset({'not_a_function'})}, frozenset())
        sources = {'lib.py': _LIB, 'other.py': _OTHER}

        record = record_from_recording(
            _ROW, _TESTS, recording, sources, ('lib.py', 'used'), content_only=frozenset({'other.py'})
        )

        assert record is not None
        assert reused_row(record, _TESTS, sources, content_only=frozenset({'other.py'})) == record.row


@pytest.mark.medium
class DescribeASessionsPathResolution:
    def it_resolves_a_covered_path_once_per_session(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        (project / 'one.py').write_text('A = 1\n')
        (project / 'two.py').write_text('A = 2\n')
        link = project / 'lib.py'
        link.symlink_to(project / 'one.py')
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            first = entry_reuse.covered_sources([link])
            link.unlink()
            link.symlink_to(project / 'two.py')

            assert entry_reuse.content_only([link], lambda _path: True) == frozenset(first)
        finally:
            entry_reuse.close()
