"""With the cache on, a source edit keeps the verdicts of gremlins whose own run entered nothing the edit changed.

Each test warms the cache, edits the project, runs again, and compares that run's report with a cold run of the
edited project: reuse may never change a verdict. Reports are compared in id order, because the pool lists cache hits
first. The number of verdicts the edited run reused is read from its
``Cache: N hits`` line.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import sys

import pytest

pytestmark = [
    pytest.mark.usefixtures('utf8_child_output'),
    pytest.mark.skipif(sys.version_info < (3, 12), reason='recording needs sys.monitoring (Python 3.12+)'),
]

_SAMPLE = """\
import functools

LIMIT = 3


def first(a, b):
    return a + b


def second(a, b):
    return a - b


def scaled(a, factor=2):
    return a * factor


def nested(a):
    def inner(b):
        return b + 1

    return (lambda c: inner(c) * 2)(a)


@functools.cache
def limited(a):
    return a + LIMIT
"""

_TESTS = """\
import sample


def test_first():
    assert sample.first(2, 3) == 5


def test_second():
    assert sample.second(5, 3) == 2


def test_scaled():
    assert sample.scaled(3) == 6


def test_nested():
    assert sample.nested(1) == 4


def test_limited():
    assert sample.limited(1) == 4
"""

_ARGS = (
    '--gremlins',
    '--gremlin-targets=sample.py',
    '--gremlin-operators=arithmetic',
    '--gremlin-cache',
    '--gremlin-report=json',
    '-p',
    'no:cacheprovider',
)

_Report = list[tuple[str, int, str, str | None]]


def _write(pytester: pytest.Pytester, sample: str = _SAMPLE, tests: str = _TESTS) -> None:
    pytester.makepyfile(sample=sample, test_sample=tests)


def _run(pytester: pytest.Pytester, *extra: str) -> tuple[_Report, int]:
    result = pytester.runpytest_subprocess(*_ARGS, *extra)
    report = json.loads(Path(pytester.path, 'coverage', 'gremlins', 'gremlins.json').read_text())
    hits = re.search(r'Cache: (\d+) hits', result.stdout.str())
    assert hits is not None, result.stdout.str()
    entries: _Report = sorted(
        (str(entry['gremlin_id']), int(entry['line_number']), str(entry['status']), entry.get('killing_test'))
        for entry in report['results']
    )
    return entries, int(hits.group(1))


def _cold(pytester: pytest.Pytester, *extra: str) -> _Report:
    shutil.rmtree(pytester.path / '.gremlins_cache', ignore_errors=True)
    report, _ = _run(pytester, *extra)
    return report


def _edited_run(
    pytester: pytest.Pytester,
    old: str,
    new: str,
    *extra: str,
    sample: str = _SAMPLE,
    tests: str = _TESTS,
) -> tuple[_Report, int, _Report]:
    """Warm the cache on ``sample``, apply the edit, and return the warm run, its reuse count and a cold run."""
    _write(pytester, sample, tests)
    _run(pytester, *extra)
    assert sample.count(old) == 1
    _write(pytester, sample.replace(old, new), tests)
    warm, hits = _run(pytester, *extra)
    return warm, hits, _cold(pytester, *extra)


def _lines(report: _Report, *lines: int) -> int:
    return sum(1 for _, line, _, _ in report if line in lines)


def _all_but(report: _Report, *lines: int) -> int:
    return len(report) - _lines(report, *lines)


_FIRST, _SECOND, _SCALED, _INNER, _LAMBDA, _LIMITED = 7, 11, 15, 20, 22, 27

_FLIP = """\
def total(a, b):
    return weight(a) + b


def weight(a):
    return a * 1
"""

_FLIP_TESTS = """\
import sample


def test_total():
    assert sample.total(2, 1) >= 0
"""


@pytest.fixture(autouse=True)
def _no_coverage_child(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
    monkeypatch.delenv('GREMLIN_ENTRY_REUSE', raising=False)


@pytest.mark.medium
class DescribeEntryReuse:
    @pytest.mark.parametrize('mode', [pytest.param((), id='serial'), pytest.param(('--gremlin-parallel',), id='pool')])
    def it_reuses_the_gremlins_that_never_entered_the_edited_function(
        self, pytester_with_markers: pytest.Pytester, mode: tuple[str, ...]
    ) -> None:
        warm, hits, cold = _edited_run(pytester_with_markers, 'return a + b', 'return b + a', *mode)

        assert (warm, hits) == (cold, len(cold) - _lines(cold, 7))

    @pytest.mark.parametrize(
        ('old', 'new'),
        [
            pytest.param('return a * 1', 'return a * 0', id='survived to zapped'),
            pytest.param('return a * 0', 'return a * 1', id='zapped to survived'),
        ],
    )
    def it_reruns_a_gremlin_whose_verdict_an_edit_to_an_entered_function_flips(
        self, pytester_with_markers: pytest.Pytester, old: str, new: str
    ) -> None:
        sample = _FLIP if old == 'return a * 1' else _FLIP.replace('return a * 1', 'return a * 0')

        warm, hits, cold = _edited_run(pytester_with_markers, old, new, sample=sample, tests=_FLIP_TESTS)

        assert (warm, hits) == (cold, 0)

    @pytest.mark.parametrize(
        ('old', 'new'),
        [
            pytest.param('LIMIT = 3', 'LIMIT = int(3)', id='module constant'),
            pytest.param('@functools.cache', '@functools.lru_cache(maxsize=None)', id='decorator'),
            pytest.param('factor=2', 'factor=int(2)', id='default value'),
            pytest.param('import functools\n', 'import functools\n\n', id='line shift'),
        ],
    )
    def it_reruns_every_gremlin_after_an_edit_outside_function_bodies(
        self, pytester_with_markers: pytest.Pytester, old: str, new: str
    ) -> None:
        warm, hits, cold = _edited_run(pytester_with_markers, old, new)

        assert (warm, hits) == (cold, 0)

    def it_reuses_every_verdict_after_a_comment_that_moves_no_line(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        warm, hits, cold = _edited_run(pytester_with_markers, 'return a - b', 'return a - b  # difference')

        assert (warm, hits) == (cold, len(cold))

    @pytest.mark.parametrize(
        ('old', 'new'),
        [
            pytest.param('return b + 1', 'return 1 + b', id='nested function'),
            pytest.param('inner(c) * 2', '2 * inner(c)', id='lambda'),
        ],
    )
    def it_reruns_the_enclosing_function_s_gremlins_after_an_edit_to_a_nested_function_or_lambda(
        self, pytester_with_markers: pytest.Pytester, old: str, new: str
    ) -> None:
        warm, hits, cold = _edited_run(pytester_with_markers, old, new)

        assert (warm, hits) == (cold, _all_but(cold, _INNER, _LAMBDA))

    def it_reruns_a_gremlin_whose_test_entered_the_edited_function_in_a_thread(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        tests = _TESTS.replace(
            '    assert sample.first(2, 3) == 5\n',
            '    import threading\n'
            '    worker = threading.Thread(target=sample.scaled, args=(1,))\n'
            '    worker.start()\n'
            '    worker.join()\n'
            '    assert sample.first(2, 3) == 5\n',
        )

        warm, hits, cold = _edited_run(pytester_with_markers, 'a * factor', 'factor * a', tests=tests)

        assert (warm, hits) == (cold, _all_but(cold, _FIRST, _SCALED))

    @pytest.mark.parametrize(
        'unseen',
        [
            pytest.param('    import inspect\n    inspect.getsource(sample.first)\n', id='inspect.getsource'),
            pytest.param('    import subprocess, sys\n    subprocess.run([sys.executable, "-c", "1"])\n', id='child'),
        ],
    )
    def it_reruns_a_gremlin_whose_run_did_something_the_recording_cannot_see(
        self, pytester_with_markers: pytest.Pytester, unseen: str
    ) -> None:
        tests = _TESTS.replace('def test_second():\n', 'def test_second():\n' + unseen)

        warm, hits, cold = _edited_run(pytester_with_markers, 'return a + b', 'return b + a', tests=tests)

        assert (warm, hits) == (cold, _all_but(cold, _FIRST, _SECOND))

    def it_reruns_a_gremlin_whose_test_selection_an_edit_changed(self, pytester_with_markers: pytest.Pytester) -> None:
        warm, hits, cold = _edited_run(pytester_with_markers, 'return a + b', 'return a + b if scaled(1) else 0')

        assert (warm, hits) == (cold, _all_but(cold, _FIRST, _SCALED))

    def it_keeps_reusing_verdicts_through_two_edits_in_a_row(self, pytester_with_markers: pytest.Pytester) -> None:
        once = _SAMPLE.replace('return a + b', 'return b + a')
        _write(pytester_with_markers)
        _run(pytester_with_markers)
        _write(pytester_with_markers, once)
        _run(pytester_with_markers)
        _write(pytester_with_markers, once.replace('a * factor', 'factor * a'))

        warm, hits = _run(pytester_with_markers)

        cold = _cold(pytester_with_markers)
        assert (warm, hits) == (cold, _all_but(cold, _SCALED))

    def it_reuses_nothing_when_turned_off(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('GREMLIN_ENTRY_REUSE', '0')

        warm, hits, cold = _edited_run(pytester_with_markers, 'return a + b', 'return b + a')

        assert (warm, hits) == (cold, 0)


_UTIL = """\
OFFSET = 0


def check(value):
    return value + OFFSET


def unused(value):
    return value * 2
"""

_UTIL_TESTS = _TESTS.replace('import sample\n', 'import sample\nimport util\n').replace(
    'assert sample.first(2, 3) == 5', 'assert util.check(sample.first(2, 3)) == 5'
)


def _edited_util_run(pytester: pytest.Pytester, old: str, new: str) -> tuple[_Report, int, _Report]:
    """Warm the cache with ``util.py`` beside the target, edit only ``util.py``, and return warm, hits and cold."""
    pytester.makepyfile(util=_UTIL)
    _write(pytester, tests=_UTIL_TESTS)
    _run(pytester)
    assert _UTIL.count(old) == 1
    pytester.makepyfile(util=_UTIL.replace(old, new))
    warm, hits = _run(pytester)
    return warm, hits, _cold(pytester)


@pytest.mark.medium
class DescribeEntryReuseAcrossFilesOnlyTheTestsReach:
    def it_reuses_every_verdict_after_an_edit_to_a_function_no_run_entered(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        warm, hits, cold = _edited_util_run(pytester_with_markers, 'return value * 2', 'return 2 * value')

        assert (warm, hits) == (cold, len(cold))

    def it_reruns_the_gremlins_whose_run_entered_an_edited_function_only_test_code_calls(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        warm, hits, cold = _edited_util_run(pytester_with_markers, 'return value + OFFSET', 'return OFFSET + value')

        assert (warm, hits) == (cold, _all_but(cold, _FIRST))

    def it_reruns_every_gremlin_after_a_module_level_edit_in_a_file_only_the_tests_reach(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        warm, hits, cold = _edited_util_run(pytester_with_markers, 'OFFSET = 0', 'OFFSET = int(0)')

        assert (warm, hits) == (cold, 0)

    def it_reruns_every_gremlin_after_an_edit_to_a_conftest_function_no_run_entered(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        conftest = 'def never_called():\n    return 1\n'
        pytester_with_markers.makeconftest(conftest)
        _write(pytester_with_markers)
        _run(pytester_with_markers)
        pytester_with_markers.makeconftest(conftest.replace('return 1', 'return 2'))

        warm, hits = _run(pytester_with_markers)

        cold = _cold(pytester_with_markers)
        assert (warm, hits) == (cold, 0)

    @pytest.mark.parametrize(
        ('old', 'new', 'rerun'),
        [
            pytest.param('return value + OFFSET', 'return OFFSET + value', (_FIRST,), id='entered function'),
            pytest.param('return value * 2', 'return 2 * value', (), id='function no run entered'),
            pytest.param('OFFSET = 0', 'OFFSET = int(0)', None, id='module level'),
        ],
    )
    def it_reruns_the_gremlins_an_edit_to_a_helper_imported_through_a_package_init_affects(
        self, pytester_with_markers: pytest.Pytester, old: str, new: str, rerun: tuple[int, ...] | None
    ) -> None:
        package = pytester_with_markers.mkpydir('helpers')
        (package / '__init__.py').write_text('from helpers._impl import check, unused\n')
        (package / '_impl.py').write_text(_UTIL)
        _write(pytester_with_markers, tests=_UTIL_TESTS.replace('import util\n', 'import helpers as util\n'))
        _run(pytester_with_markers)
        (package / '_impl.py').write_text(_UTIL.replace(old, new))

        warm, hits = _run(pytester_with_markers)

        cold = _cold(pytester_with_markers)
        assert (warm, hits) == (cold, 0 if rerun is None else _all_but(cold, *rerun))


_READING_TESTS = _UTIL_TESTS.replace('def test_second():\n', 'def test_second():\n    open(util.__file__).close()\n')


def _edited_reading_run(pytester: pytest.Pytester, file: str, old: str, new: str) -> tuple[_Report, int, _Report]:
    """Warm the cache with a test that reads ``util.py`` as data, edit ``file``, and return warm, hits and cold."""
    sources = {'sample': _SAMPLE, 'util': _UTIL}
    pytester.makepyfile(util=_UTIL)
    _write(pytester, tests=_READING_TESTS)
    _run(pytester)
    assert sources[file].count(old) == 1
    pytester.makepyfile(**{file: sources[file].replace(old, new)})
    warm, hits = _run(pytester)
    return warm, hits, _cold(pytester)


@pytest.mark.medium
class DescribeEntryReuseOfARunThatReadASourceFile:
    def it_reuses_the_reading_gremlins_after_an_edit_to_a_file_they_did_not_read(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        warm, hits, cold = _edited_reading_run(pytester_with_markers, 'sample', 'return a + b', 'return b + a')

        assert (warm, hits) == (cold, _all_but(cold, _FIRST))

    def it_reruns_the_reading_gremlins_after_a_comment_only_edit_to_the_file_they_read(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        warm, hits, cold = _edited_reading_run(
            pytester_with_markers, 'util', 'return value * 2', 'return value * 2  # doubled'
        )

        assert (warm, hits) == (cold, _all_but(cold, _SECOND))

    def it_reruns_the_gremlins_whose_run_read_a_file_that_holds_gremlins(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        tests = _UTIL_TESTS.replace('def test_second():\n', 'def test_second():\n    open(sample.__file__).close()\n')
        pytester_with_markers.makepyfile(util=_UTIL)
        _write(pytester_with_markers, tests=tests)
        _run(pytester_with_markers)
        pytester_with_markers.makepyfile(util=_UTIL.replace('return value * 2', 'return 2 * value'))

        warm, hits = _run(pytester_with_markers)

        assert (warm, hits) == (_cold(pytester_with_markers), _all_but(warm, _SECOND))

    def it_keeps_no_record_for_a_run_whose_read_file_changed_before_the_run_ended(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        """Only a gremlin's own run touches the file, and the file is put back before the next session.

        The record's hash would be of the text the session first read, which matches again after the file is put
        back, though the run itself may have read the touched text.
        """
        touch = (
            '    text = open(util.__file__).read()\n'
            "    if os.environ.get('ACTIVE_GREMLIN'):\n"
            "        open(util.__file__, 'w').write(text + '# touched\\n')\n"
        )
        tests = 'import os\n' + _UTIL_TESTS.replace('def test_second():\n', 'def test_second():\n' + touch)
        pytester_with_markers.makepyfile(util=_UTIL)
        _write(pytester_with_markers, tests=tests)
        _run(pytester_with_markers)
        pytester_with_markers.makepyfile(util=_UTIL)
        _write(pytester_with_markers, _SAMPLE.replace('return a + b', 'return b + a'), tests)

        warm, hits = _run(pytester_with_markers)

        assert hits == _all_but(warm, _FIRST, _SECOND)


@pytest.mark.medium
class DescribeEntryReuseNearARawFileRead:
    @pytest.mark.parametrize(
        'where',
        [
            pytest.param('tests', id='selected test file'),
            pytest.param('conftest', id='conftest'),
            pytest.param('sample', id='covered project file'),
        ],
    )
    def it_reuses_nothing_when_a_checked_file_names_file_io(
        self, pytester_with_markers: pytest.Pytester, where: str
    ) -> None:
        reader = '\n\ndef raw_reader(path):\n    import io\n\n    return io.FileIO(path).read()\n'
        sample = _SAMPLE + reader if where == 'sample' else _SAMPLE
        tests = _TESTS + reader if where == 'tests' else _TESTS
        if where == 'conftest':
            pytester_with_markers.makeconftest(reader)

        warm, hits, cold = _edited_run(
            pytester_with_markers, 'return a - b', 'return a - b  # difference', sample=sample, tests=tests
        )

        assert (warm, hits) == (cold, 0)


_KEEPING_CONFTEST = """\
import pathlib
import sys

_DIR = pathlib.Path(__file__).parent.parent / 'kept_outside_rootdir'
_DIR.mkdir(exist_ok=True)
(_DIR / 'keptmod.py').write_text((pathlib.Path(__file__).parent / 'template.txt').read_text())
sys.path.insert(0, str(_DIR))
"""


@pytest.mark.medium
class DescribeEntryReuseOfAModuleOutsideRootdir:
    def it_reruns_every_gremlin_after_a_kept_module_s_content_changes(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        pytester_with_markers.makeconftest(_KEEPING_CONFTEST)
        (pytester_with_markers.path / 'template.txt').write_text('OFFSET = 0\n')
        sample = _SAMPLE.replace('import functools\n', 'import functools\n\nimport keptmod\n').replace(
            'return a + b', 'return a + b + keptmod.OFFSET'
        )
        _write(pytester_with_markers, sample=sample)
        _run(pytester_with_markers)
        (pytester_with_markers.path / 'template.txt').write_text('OFFSET = 0  # moved\n')

        warm, hits = _run(pytester_with_markers)

        cold = _cold(pytester_with_markers)
        assert (warm, hits) == (cold, 0)
