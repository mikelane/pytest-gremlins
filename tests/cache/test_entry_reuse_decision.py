"""Entry reuse decisions: an old verdict is reused only when nothing its run entered, and nothing outside, changed."""

from __future__ import annotations

import ast
import json
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.cache.entry_reuse import (
    EntryRecord,
    EntryReuse,
    mutation_identities,
    record_from_recording,
    reused_row,
)
from pytest_gremlins.cache.incremental import stamped_row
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
_ENTERED = EntryRecording({'lib.py': frozenset({'<module>', 'used', 'helper'})}, frozenset(), frozenset())


def _record(
    recording: EntryRecording = _ENTERED,
    sources: dict[str, str] | None = None,
    row: CachedGremlinResult = _ROW,
    own: tuple[str, str] = ('lib.py', 'used'),
) -> EntryRecord | None:
    sources = sources or {'lib.py': _LIB, 'other.py': _OTHER}
    return record_from_recording(row, _TESTS, recording, sources, own, instrumented=frozenset())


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
        record = _record(row=stamped_row(_ROW, 10))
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

    def it_reads_no_record_from_an_older_version_that_kept_no_reads(self) -> None:
        record = _record()
        assert record is not None
        payload = json.loads(record.to_json())
        del payload['reads']

        assert EntryRecord.from_json(json.dumps(payload)) is None

    def it_survives_a_round_trip_through_json_with_its_reads(self) -> None:
        record = _record(_reading('other.py'), row=stamped_row(_ROW, 10))
        assert record is not None

        assert EntryRecord.from_json(record.to_json()) == record


_STAMPED_ROW: dict[str, object] = {
    'status': 'zapped',
    'killing_test': 'test_lib.py::test_used',
    'execution_time_ms': 5.0,
    'error_output': '',
    '_mutant_timeout': 10,
}


def _record_text(row: dict[str, object]) -> str:
    """Return a record's JSON text holding ``row`` as its verdict, as the store would read it back."""
    record = _record()
    assert record is not None
    payload = json.loads(record.to_json())
    payload['row'] = row
    return json.dumps(payload)


def _row_with(**changes: object) -> dict[str, object]:
    return {**_STAMPED_ROW, **changes}


def _row_without(field: str) -> dict[str, object]:
    return {key: value for key, value in _STAMPED_ROW.items() if key != field}


@pytest.mark.small
class DescribeARecordedVerdict:
    """A record read back hands on its verdict only when every field has the type this version writes.

    The verdict carries the ``_mutant_timeout`` stamp the timeout rule reads, so it must come back unchanged. A record
    with a mistyped, missing or unknown field is refused: the gremlin then re-runs, the safe direction.
    """

    @pytest.mark.parametrize(
        'row',
        [
            pytest.param(_STAMPED_ROW, id='as written'),
            pytest.param(_row_with(status='survived', killing_test=None), id='a survivor with no killing test'),
            pytest.param(_row_with(execution_time_ms=None), id='no elapsed time'),
            pytest.param(_row_with(execution_time_ms=5), id='an integer elapsed time'),
            pytest.param(_row_with(_mutant_timeout=None), id='no timeout'),
            pytest.param(_row_with(failure_phase='call'), id='a failure phase'),
            pytest.param(_row_without('error_output'), id='no error output'),
        ],
    )
    def it_hands_on_a_well_formed_verdict_unchanged_with_its_timeout_stamp(self, row: dict[str, object]) -> None:
        record = EntryRecord.from_json(_record_text(row))

        assert record is not None
        assert dict(record.row) == row

    @pytest.mark.parametrize(
        'row',
        [
            pytest.param(_row_with(status='timeout'), id='a status that is not reusable'),
            pytest.param(_row_with(status=1), id='a status that is not text'),
            pytest.param(_row_without('status'), id='no status'),
            pytest.param(_row_with(status=['zapped']), id='a status that is a list'),
            pytest.param(_row_with(failure_phase=['call']), id='a failure phase that is a list'),
            pytest.param(_row_with(killing_test=3), id='a killing test that is not text'),
            pytest.param(_row_without('killing_test'), id='no killing test'),
            pytest.param(_row_with(execution_time_ms=True), id='a boolean elapsed time'),
            pytest.param(_row_with(execution_time_ms='5'), id='a text elapsed time'),
            pytest.param(_row_with(execution_time_ms=float('nan')), id='a NaN elapsed time'),
            pytest.param(_row_with(execution_time_ms=float('inf')), id='an infinite elapsed time'),
            pytest.param(_row_without('execution_time_ms'), id='no elapsed time field'),
            pytest.param(_row_with(error_output=None), id='an error output that is not text'),
            pytest.param(_row_with(failure_phase='lunch'), id='an unknown failure phase'),
            pytest.param(_row_with(failure_phase=1), id='a failure phase that is not text'),
            pytest.param(_row_without('_mutant_timeout'), id='no timeout stamp'),
            pytest.param(_row_with(_mutant_timeout='10'), id='a text timeout stamp'),
            pytest.param(_row_with(_mutant_timeout=True), id='a boolean timeout stamp'),
            pytest.param(_row_with(_mutant_timeout=1.5), id='a fractional timeout stamp'),
            pytest.param(_row_with(written_by_a_later_version=1), id='a field this version does not know'),
        ],
    )
    def it_refuses_a_verdict_with_a_field_it_cannot_trust(self, row: dict[str, object]) -> None:
        assert EntryRecord.from_json(_record_text(row)) is None


@pytest.mark.small
class DescribeRecordFromRecording:
    @pytest.mark.parametrize(
        'status',
        [pytest.param('timeout', id='timeout'), pytest.param('error', id='error')],
    )
    def it_keeps_no_record_of_a_verdict_other_than_zapped_or_survived(self, status: str) -> None:
        assert _record(row={'status': status, 'killing_test': None, 'execution_time_ms': 1.0}) is None

    def it_keeps_no_record_of_a_run_that_did_something_the_recording_cannot_see(self) -> None:
        assert _record(EntryRecording(_ENTERED.entered, frozenset({CHILD_PROCESS}), frozenset())) is None

    def it_keeps_no_record_when_the_run_entered_code_the_file_does_not_define(self) -> None:
        assert _record(EntryRecording({'lib.py': frozenset({'exec_made'})}, frozenset(), frozenset())) is None

    def it_ignores_code_entered_in_files_outside_the_covered_set(self) -> None:
        recording = EntryRecording(
            {**_ENTERED.entered, 'test_lib.py': frozenset({'test_used'})}, frozenset(), frozenset()
        )

        assert _record(recording) == _record()

    def it_keeps_a_record_of_a_survivor(self) -> None:
        assert _record(row={'status': 'survived', 'killing_test': None, 'execution_time_ms': 1.0}) is not None


def _reading(*paths: str, unseen: frozenset[str] = frozenset()) -> EntryRecording:
    return EntryRecording(_ENTERED.entered, unseen, frozenset(paths))


def _reused_after_reading(paths: tuple[str, ...], file: str, old: str, new: str) -> CachedGremlinResult | None:
    sources = {'lib.py': _LIB, 'other.py': _OTHER}
    record = record_from_recording(
        _ROW, _TESTS, _reading(*paths), sources, ('lib.py', 'used'), instrumented=frozenset()
    )
    assert record is not None
    assert sources[file].count(old) == 1
    return reused_row(record, _TESTS, {**sources, file: sources[file].replace(old, new)})


@pytest.mark.small
class DescribeARunThatReadASourceFile:
    def it_reuses_the_verdict_when_nothing_changed(self) -> None:
        assert _reused_after_reading(('other.py',), 'other.py', 'return 1', 'return 1') == _ROW

    def it_rejects_the_record_after_a_comment_only_edit_to_the_file_it_read(self) -> None:
        assert _reused_after_reading(('other.py',), 'other.py', 'return 1\n', 'return 1  # note\n') is None

    def it_keeps_the_record_after_an_edit_to_a_file_it_did_not_read(self) -> None:
        assert _reused_after_reading(('other.py',), 'lib.py', 'return x - LIMIT', 'return x + LIMIT') == _ROW

    @pytest.mark.parametrize(
        ('file', 'old', 'new'),
        [
            pytest.param('lib.py', 'return x\n', 'return x  # note\n', id='the first file'),
            pytest.param('other.py', 'return 1\n', 'return 1  # note\n', id='the second file'),
        ],
    )
    def it_needs_every_file_it_read_unchanged(self, file: str, old: str, new: str) -> None:
        assert _reused_after_reading(('lib.py', 'other.py'), file, old, new) is None

    def it_keeps_no_record_when_the_run_also_started_a_child_process(self) -> None:
        assert _record(_reading('other.py', unseen=frozenset({CHILD_PROCESS}))) is None

    def it_keeps_no_record_when_the_file_it_read_could_not_be_read(self) -> None:
        sources = {'lib.py': _LIB, 'other.py': '\0unreadable: PermissionError'}

        assert _record(_reading('other.py'), sources=sources) is None

    def it_rejects_the_record_when_the_file_it_read_can_no_longer_be_read(self) -> None:
        record = _record(_reading('other.py'))
        assert record is not None

        assert reused_row(record, _TESTS, {'lib.py': _LIB, 'other.py': '\0unreadable: PermissionError'}) is None

    def it_keeps_no_record_when_the_file_it_read_is_outside_the_covered_set(self) -> None:
        assert _record(_reading('data.py')) is None

    def it_keeps_no_record_when_the_file_it_read_is_instrumented(self) -> None:
        sources = {'lib.py': _LIB, 'other.py': _OTHER}

        record = record_from_recording(
            _ROW, _TESTS, _reading('other.py'), sources, ('lib.py', 'used'), instrumented=frozenset({'other.py'})
        )

        assert record is None

    def it_rejects_the_record_when_the_file_it_read_is_no_longer_covered(self) -> None:
        record = _record(_reading('other.py'))
        assert record is not None

        assert reused_row(record, _TESTS, {'lib.py': _LIB}) is None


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
            _ROW,
            _TESTS,
            _ENTERED,
            sources,
            ('lib.py', 'used'),
            content_only=frozenset({'other.py'}),
            instrumented=frozenset(),
        )
        assert record is not None

        edited = {**sources, 'other.py': _OTHER.replace('return 1', 'return 2')}

        assert reused_row(record, _TESTS, edited, content_only=frozenset({'other.py'})) is None

    def it_keeps_a_record_whose_run_entered_code_it_cannot_trace_there(self) -> None:
        recording = EntryRecording(
            {**_ENTERED.entered, 'other.py': frozenset({'not_a_function'})}, frozenset(), frozenset()
        )
        sources = {'lib.py': _LIB, 'other.py': _OTHER}

        record = record_from_recording(
            _ROW,
            _TESTS,
            recording,
            sources,
            ('lib.py', 'used'),
            content_only=frozenset({'other.py'}),
            instrumented=frozenset(),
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


@pytest.mark.medium
class DescribeASessionsReads:
    def it_names_a_read_by_its_path_relative_to_rootdir(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            payload = {'complete': True, 'entered': {}, 'unseen': [], 'read': [str(project / 'tests' / 'a.py')]}
            (entry_reuse.record_dir / 'g001.json').write_text(json.dumps(payload))

            recording = entry_reuse.recording_of('g001')

            assert recording is not None
            assert recording.read == {'tests/a.py'}
        finally:
            entry_reuse.close()

    def it_vouches_for_a_read_file_still_holding_the_text_it_first_read(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        (project / 'data.py').write_text('A = 1\n')
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            entry_reuse.covered_sources([project / 'data.py'])

            assert entry_reuse.reads_unchanged([project / 'data.py'], frozenset({'data.py'})) is True
        finally:
            entry_reuse.close()

    def it_does_not_vouch_for_a_read_file_that_changed_since_it_was_first_read(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        (project / 'data.py').write_text('A = 1\n')
        (project / 'other.py').write_text('B = 1\n')
        covered = [project / 'data.py', project / 'other.py']
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            entry_reuse.covered_sources(covered)
            (project / 'data.py').write_text('A = 1  # edited during the run\n')
            (project / 'other.py').write_text('B = 2\n')

            assert entry_reuse.reads_unchanged(covered, frozenset({'other.py'})) is False
        finally:
            entry_reuse.close()

    def it_does_not_vouch_for_a_read_file_that_is_gone(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        (project / 'data.py').write_text('A = 1\n')
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            entry_reuse.covered_sources([project / 'data.py'])
            (project / 'data.py').unlink()

            assert entry_reuse.reads_unchanged([project / 'data.py'], frozenset({'data.py'})) is False
        finally:
            entry_reuse.close()

    def it_does_not_vouch_for_a_read_file_this_session_never_read_before(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        (project / 'data.py').write_text('A = 1\n')
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            assert entry_reuse.reads_unchanged([project / 'data.py'], frozenset({'data.py'})) is False
        finally:
            entry_reuse.close()

    def it_keeps_the_reads_of_a_recording_it_hands_on_in_the_record_it_makes(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        (project / 'lib.py').write_text(_LIB)
        (project / 'other.py').write_text(_OTHER)
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            payload = {
                'complete': True,
                'entered': {str(project / 'lib.py'): ['<module>', 'used', 'helper']},
                'unseen': [],
                'read': [str(project / 'other.py')],
            }
            (entry_reuse.record_dir / 'g001.json').write_text(json.dumps(payload))
            recording = entry_reuse.recording_of('g001')
            assert recording is not None
            covered = entry_reuse.covered_sources([project / 'lib.py', project / 'other.py'])

            record = record_from_recording(
                _ROW, _TESTS, recording, covered, ('lib.py', 'used'), instrumented=frozenset()
            )

            assert record is not None
            assert record.reads.keys() == {'other.py'}
        finally:
            entry_reuse.close()


@pytest.mark.medium
class DescribeASessionsInstrumentedFiles:
    def it_names_the_files_holding_gremlins_relative_to_rootdir(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            assert entry_reuse.instrumented([str(project / 'src' / 'lib.py')]) == {'src/lib.py'}
        finally:
            entry_reuse.close()

    def it_works_them_out_once_per_session(self, tmp_path: Path) -> None:
        project = tmp_path / 'project'
        project.mkdir()
        entry_reuse = EntryReuse(tmp_path / 'cache', project, {})
        try:
            first = entry_reuse.instrumented([str(project / 'lib.py')])

            assert entry_reuse.instrumented([str(project / 'other.py')]) is first
        finally:
            entry_reuse.close()
