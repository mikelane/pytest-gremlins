"""Every typing suppression carries a reason, and the number of them only goes down (#1147).

The grammar, from the typing standards of #1145. ``<reason>`` is at least ``MINIMUM_REASON_LENGTH`` characters:

- ``# ty: ignore[<rule>]  # <reason>`` and ``# type: ignore[<code>]  # <reason>`` on the line they suppress;
- ``# noqa: ANN401  # <reason>``;
- ``cast(...)`` with ``# cast: <reason>`` on its line or the line directly above;
- every line that refers to ``Any``, outside an import, with ``# any: <reason>`` on that line.

The baseline file records how many of each kind exist per top-level directory. The check fails when a count is above
its baseline or below it, so every change to the counts shows in the pull request that makes it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import io
import json
from pathlib import Path
import re
import tokenize

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).with_name('typing_suppressions_baseline.json')
SCANNED_DIRECTORIES = ('src',)
MINIMUM_REASON_LENGTH = 15
KINDS = ('ty_ignore', 'type_ignore', 'noqa_ann401', 'cast', 'any')

TY_IGNORE = re.compile(r'^ty:\s*ignore\b(?P<codes>\[[^\]]*\])?')
TYPE_IGNORE = re.compile(r'^type:\s*ignore\b(?P<codes>\[[^\]]*\])?')
NOQA_ANN401 = re.compile(r'^noqa:[^#]*\bANN401\b')
ANY_MARKER = re.compile(r'^any:\s*(?P<reason>.*)$')
CAST_MARKER = re.compile(r'^cast:\s*(?P<reason>.*)$')
ANY_ITSELF_MARKERS = (TY_IGNORE, TYPE_IGNORE, re.compile(r'^noqa\b'))


@dataclass(frozen=True)
class Finding:
    """A suppression that breaks the grammar."""

    path: str
    line: int
    message: str

    def __str__(self) -> str:
        return f'{self.path}:{self.line}: {self.message}'


@dataclass(frozen=True)
class Scan:
    """What one source text holds: the grammar violations and how many suppressions of each kind."""

    findings: list[Finding]
    counts: Counter[str]


def _segments(comment: str) -> list[str]:
    return [part.strip() for part in comment[1:].split('#')]


def _has_reason(segments: list[str]) -> bool:
    reasons = [segment for segment in segments if not any(marker.match(segment) for marker in ANY_ITSELF_MARKERS)]
    return any(len(reason) >= MINIMUM_REASON_LENGTH for reason in reasons)


def _marked_reason(segments: list[str], marker: re.Pattern[str]) -> str | None:
    for segment in segments:
        match = marker.match(segment)
        if match is not None:
            return match.group('reason').strip()
    return None


@dataclass
class _Tokens:
    comments: dict[int, str]
    any_lines: set[int]
    cast_lines: set[int]


def _read_tokens(source: str) -> _Tokens:
    tokens = _Tokens(comments={}, any_lines=set(), cast_lines=set())
    logical_line: list[tokenize.TokenInfo] = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type == tokenize.COMMENT:
            tokens.comments[token.start[0]] = token.string
        elif token.type in {tokenize.NEWLINE, tokenize.ENDMARKER}:
            _collect_names(logical_line, tokens)
            logical_line = []
        elif token.type not in {tokenize.NL, tokenize.INDENT, tokenize.DEDENT}:
            logical_line.append(token)
    return tokens


def _collect_names(logical_line: list[tokenize.TokenInfo], tokens: _Tokens) -> None:
    is_import = bool(logical_line) and logical_line[0].string in {'from', 'import'}
    for index, token in enumerate(logical_line):
        if token.type != tokenize.NAME:
            continue
        if token.string == 'Any' and not is_import:
            tokens.any_lines.add(token.start[0])
        followed_by_call = index + 1 < len(logical_line) and logical_line[index + 1].string == '('
        if token.string == 'cast' and followed_by_call:
            tokens.cast_lines.add(token.start[0])


def scan_source(source: str, path: str = '<fixture>') -> Scan:
    """Return the grammar violations and the suppression counts of ``source``."""
    tokens = _read_tokens(source)
    findings: list[Finding] = []
    counts: Counter[str] = Counter()
    for line, comment in sorted(tokens.comments.items()):
        segments = _segments(comment)
        for segment in segments:
            _check_ignore_marker(segment, segments, (path, line), findings, counts)
    for line in sorted(tokens.cast_lines):
        counts['cast'] += 1
        reasons = [
            _marked_reason(_segments(tokens.comments[at]), CAST_MARKER)
            for at in (line, line - 1)
            if at in tokens.comments
        ]
        if not any(reason is not None and len(reason) >= MINIMUM_REASON_LENGTH for reason in reasons):
            findings.append(Finding(path, line, 'cast() needs a "# cast: <reason>" of 15+ characters here or above'))
    for line in sorted(tokens.any_lines):
        counts['any'] += 1
        reason = _marked_reason(_segments(tokens.comments.get(line, '#')), ANY_MARKER)
        if reason is None or len(reason) < MINIMUM_REASON_LENGTH:
            findings.append(Finding(path, line, 'a line that refers to Any needs "# any: <reason>" of 15+ characters'))
    return Scan(findings, counts)


def _check_ignore_marker(
    segment: str, segments: list[str], where: tuple[str, int], findings: list[Finding], counts: Counter[str]
) -> None:
    path, line = where
    for kind, pattern, name in (('ty_ignore', TY_IGNORE, 'ty: ignore'), ('type_ignore', TYPE_IGNORE, 'type: ignore')):
        match = pattern.match(segment)
        if match is None:
            continue
        counts[kind] += 1
        codes = match.group('codes')
        if codes is None or not codes.strip('[]').strip():
            findings.append(Finding(path, line, f'"{name}" needs a rule code in brackets'))
        elif not _has_reason(segments):
            findings.append(Finding(path, line, f'"{name}" needs a reason of 15+ characters after it'))
    if NOQA_ANN401.match(segment):
        counts['noqa_ann401'] += 1
        if not _has_reason(segments):
            findings.append(Finding(path, line, '"noqa: ANN401" needs a reason of 15+ characters after it'))


def scan_directory(directory: str, root: Path = REPO_ROOT) -> Scan:
    """Scan every Python file under ``root / directory``."""
    findings: list[Finding] = []
    counts: Counter[str] = Counter()
    for source_file in sorted((root / directory).rglob('*.py')):
        if '__pycache__' in source_file.parts:
            continue
        scan = scan_source(source_file.read_text(encoding='utf-8'), source_file.relative_to(root).as_posix())
        findings.extend(scan.findings)
        counts.update(scan.counts)
    return Scan(findings, counts)


def count_differences(actual: dict[str, dict[str, int]], baseline: dict[str, dict[str, int]]) -> list[str]:
    """Name every directory and kind whose count differs from the baseline, in either direction."""
    differences = []
    for directory in sorted(actual.keys() | baseline.keys()):
        for kind in KINDS:
            now = actual.get(directory, {}).get(kind, 0)
            recorded = baseline.get(directory, {}).get(kind, 0)
            if now != recorded:
                differences.append(f'{directory} {kind}: {now} now, {recorded} in the baseline')
    return differences


def _counts_of(scan: Scan) -> dict[str, int]:
    return {kind: scan.counts[kind] for kind in KINDS}


def _load_baseline() -> dict[str, dict[str, int]]:
    baseline: dict[str, dict[str, int]] = json.loads(BASELINE_PATH.read_text(encoding='utf-8'))
    return baseline


@pytest.mark.small
class DescribeSuppressionGrammar:
    @pytest.mark.parametrize(
        'line',
        [
            'x = f()  # ty: ignore[invalid-assignment]  # stub returns object here',
            'x = f()  # ty: ignore[invalid-assignment, unsound-assignment]  # stub returns object here',
            'x = f()  # type: ignore[attr-defined]  # typed only on Windows (#1150)',
            'x = f()  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]  # typed only on Windows',
            'def h(a: Any) -> None:  # noqa: ANN401  # any: pytest hook signature',
            'y = cast(int, v)  # cast: sqlite returns int for this column',
            'from typing import Any',
            'from typing import (\n    Any,\n    cast,\n)',
            'z: Any = load()  # any: data loaded from json before validation',
            'text = "Any cast(int, v) # type: ignore"',
        ],
    )
    def it_passes_a_line_that_follows_the_grammar(self, line: str) -> None:
        assert scan_source(line).findings == []

    @pytest.mark.parametrize(
        ('line', 'message'),
        [
            ('x = f()  # ty: ignore[invalid-assignment]', 'needs a reason'),
            ('x = f()  # ty: ignore[invalid-assignment]  # needed', 'needs a reason'),
            ('x = f()  # ty: ignore  # stub returns object here', 'needs a rule code'),
            ('x = f()  # type: ignore', 'needs a rule code'),
            ('x = f()  # type: ignore[attr-defined]', 'needs a reason'),
            ('def h(a: Any) -> None:  # noqa: ANN401', 'needs a reason'),
            ('y = cast(int, v)', 'needs a "# cast: <reason>"'),
            ('y = cast(int, v)  # cast: short', 'needs a "# cast: <reason>"'),
            ('z: Any = load()', 'needs "# any: <reason>"'),
            ('z: Any = load()  # any: loaded', 'needs "# any: <reason>"'),
        ],
    )
    def it_fails_a_line_that_breaks_the_grammar_naming_the_line(self, line: str, message: str) -> None:
        findings = scan_source(f'import os\n{line}\n', 'module.py').findings

        assert next(str(finding) for finding in findings if message in finding.message).startswith('module.py:2: ')

    def it_accepts_the_cast_reason_on_the_line_above(self) -> None:
        source = 'import typing\n# cast: sqlite returns int for this column\ny = typing.cast(int, v)\n'

        assert scan_source(source).findings == []

    def it_does_not_accept_a_cast_reason_two_lines_above(self) -> None:
        source = '# cast: sqlite returns int for this column\n\ny = cast(int, v)\n'

        assert len(scan_source(source).findings) == 1

    def it_counts_each_kind_of_suppression(self) -> None:
        source = (
            'a = f()  # ty: ignore[invalid-assignment]  # stub returns object here\n'
            'b = f()  # type: ignore[attr-defined]  # typed only on Windows\n'
            'def h(x: Any) -> None:  # noqa: ANN401  # any: pytest hook signature\n'
            'c = cast(int, v)  # cast: sqlite returns int for this column\n'
        )

        assert dict(scan_source(source).counts) == {
            'ty_ignore': 1,
            'type_ignore': 1,
            'noqa_ann401': 1,
            'cast': 1,
            'any': 1,
        }


@pytest.mark.small
class DescribeBaselineTightness:
    @pytest.mark.parametrize('delta', [1, -1])
    def it_reports_a_count_that_moved_in_either_direction(self, delta: int) -> None:
        baseline = {'src': {'ty_ignore': 4, 'type_ignore': 0, 'noqa_ann401': 0, 'cast': 2, 'any': 7}}
        actual = {'src': {**baseline['src'], 'cast': 2 + delta}}

        assert count_differences(actual, baseline) == [f'src cast: {2 + delta} now, 2 in the baseline']

    def it_reports_nothing_when_the_counts_match(self) -> None:
        counts = {'src': {'ty_ignore': 4, 'type_ignore': 0, 'noqa_ann401': 0, 'cast': 2, 'any': 7}}

        assert count_differences(counts, counts) == []

    def it_reports_a_directory_missing_from_the_baseline(self) -> None:
        actual = {'tests': {'ty_ignore': 1, 'type_ignore': 0, 'noqa_ann401': 0, 'cast': 0, 'any': 0}}

        assert count_differences(actual, {}) == ['tests ty_ignore: 1 now, 0 in the baseline']


@pytest.mark.medium
class DescribeTypingSuppressionsInTheRepository:
    @pytest.mark.parametrize('directory', SCANNED_DIRECTORIES)
    def it_finds_no_suppression_that_breaks_the_grammar(self, directory: str) -> None:
        findings = scan_directory(directory).findings

        assert findings == [], '\n' + '\n'.join(str(finding) for finding in findings)

    def it_matches_the_counts_in_the_baseline_file_in_both_directions(self) -> None:
        actual = {directory: _counts_of(scan_directory(directory)) for directory in SCANNED_DIRECTORIES}

        differences = count_differences(actual, _load_baseline())

        assert differences == [], (
            'Suppression counts changed. Write the counts below to tests/config/typing_suppressions_baseline.json '
            f'(the baseline only ever moves down):\n{json.dumps(actual, indent=2, sort_keys=True)}\n'
            + '\n'.join(differences)
        )

    def it_records_the_baseline_for_exactly_the_scanned_directories(self) -> None:
        assert sorted(_load_baseline()) == sorted(SCANNED_DIRECTORIES)

    def it_scans_a_tree_it_is_given(self, tmp_path: Path) -> None:
        (tmp_path / 'pkg').mkdir()
        (tmp_path / 'pkg' / 'mod.py').write_text('y = cast(int, v)\n', encoding='utf-8')

        scan = scan_directory('pkg', root=tmp_path)

        assert [str(finding) for finding in scan.findings] == [
            'pkg/mod.py:1: cast() needs a "# cast: <reason>" of 15+ characters here or above'
        ]
