"""Every typing suppression carries a reason, and the number of them only goes down (#1147).

The grammar, from the typing standards of #1145. ``<reason>`` is at least ``MINIMUM_REASON_LENGTH`` characters:

- ``# ty: ignore[<rule>]  # <reason>`` and ``# type: ignore[<code>]  # <reason>`` on the line they suppress;
- ``# noqa: ANN401  # <reason>``;
- ``cast(...)`` with ``# cast: <reason>`` on its line or the line directly above;
- every line that refers to ``Any``, outside an import, with ``# any: <reason>`` on that line.

The baseline file records how many of each kind exist per scanned directory; a key ending in ``/*.py`` covers only
the files directly in that directory, so ``tests/*.py`` holds the top-level test helpers and ``./*.py`` the Python
files at the repository root. The check fails when a count is above its baseline or below it, so every change to
the counts shows in the pull request that makes it.
"""

from __future__ import annotations

import ast
from collections import Counter
from dataclasses import dataclass
import io
import json
from pathlib import Path
import re
import tokenize
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins._typing_compat import override
from tests.json_documents import json_object_map
from tests.ty_gated_paths import (
    TY_GATED_DIRECTORIES,
    TY_GATED_ROOT_FILES,
)

if TYPE_CHECKING:
    from tests.json_documents import JsonObject

REPO_ROOT = Path(__file__).resolve().parents[2]
BASELINE_PATH = Path(__file__).with_name('typing_suppressions_baseline.json')
SCANNED_DIRECTORIES = (
    './*.py',
    'benchmarks',
    'demo',
    'examples',
    'scripts',
    'src',
    'tests/*.py',
    'tests/api',
    'tests/benchmark',
    'tests/cache',
    'tests/config',
    'tests/coverage_module',
    'tests/docs',
    'tests/fixtures',
    'tests/instrumentation',
    'tests/integration',
    'tests/operators',
    'tests/parallel',
    'tests/plugin',
    'tests/reporting',
    'tests/scripts',
)
MINIMUM_REASON_LENGTH = 15
KINDS = ('ty_ignore', 'type_ignore', 'noqa_ann401', 'cast', 'any')

TY_IGNORE = re.compile(r'^ty:\s*ignore\b(?P<codes>\[[^\]]*\])?')
TYPE_IGNORE = re.compile(r'^type:\s*ignore\b(?P<codes>\[[^\]]*\])?')
NOQA_ANN401 = re.compile(r'^(?:(?:ruff|flake8):\s*)?noqa:[^#]*\bANN401\b', re.IGNORECASE)
TYPE_COMMENT = re.compile(r'^type:\s*(?!ignore\b)(?P<body>.*)$')
ANY_WORD = re.compile(r'\bAny\b')
ANY_MARKER = re.compile(r'^any:\s*(?P<reason>.*)$')
CAST_MARKER = re.compile(r'^cast:\s*(?P<reason>.*)$')
TOOL_DIRECTIVE = re.compile(
    r'^(?:(?:noqa|nosec|pragma|pyre-ignore|pyre-fixme)\b|(?:type|ty|fmt|pyright|mypy|pylint|isort|ruff|flake8)\s*:)',
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Finding:
    """A suppression that breaks the grammar."""

    path: str
    line: int
    message: str

    @override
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
    reasons = [segment for segment in segments if not TOOL_DIRECTIVE.match(segment)]
    return any(len(reason) >= MINIMUM_REASON_LENGTH for reason in reasons)


def _marked_reason(segments: list[str], marker: re.Pattern[str]) -> str | None:
    for segment in segments:
        match = marker.match(segment)
        if match is not None:
            reason = match.group('reason')
            assert isinstance(reason, str)
            return reason.strip()
    return None


def _read_comments(source: str) -> dict[int, str]:
    return {
        token.start[0]: token.string
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type == tokenize.COMMENT
    }


TYPING_MODULES = frozenset({'typing', 'typing_extensions'})


class _TypingNames(ast.NodeVisitor):
    """Collects the lines that refer to ``typing.Any`` or call ``typing.cast``, under whatever name they are bound."""

    def __init__(self) -> None:
        self.any_lines: set[int] = set()
        self.cast_lines: list[int] = []
        self._modules = set(TYPING_MODULES)
        self._any_names = {'Any'}
        self._cast_names = {'cast'}

    @override
    def visit_Import(self, node: ast.Import) -> None:
        self._modules.update(
            alias.asname for alias in node.names if alias.name in TYPING_MODULES and alias.asname is not None
        )

    @override
    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        if node.module not in TYPING_MODULES:
            return
        for alias in node.names:
            if alias.name == 'Any':
                self._any_names.add(alias.asname or 'Any')
            elif alias.name == 'cast':
                self._cast_names.add(alias.asname or 'cast')

    @override
    def visit_Name(self, node: ast.Name) -> None:
        if node.id in self._any_names:
            self.any_lines.add(node.lineno)

    @override
    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr == 'Any' and self._is_typing_module(node.value):
            self.any_lines.add(node.end_lineno or node.lineno)
        self.generic_visit(node)

    @override
    def visit_Call(self, node: ast.Call) -> None:
        if self._is_cast(node.func):
            self.cast_lines.append(getattr(node.func, 'end_lineno', None) or node.lineno)
            for target in [*node.args[:1], *(keyword.value for keyword in node.keywords if keyword.arg == 'typ')]:
                self._visit_string_annotation(target)
        elif _is_type_variable(node.func):
            for bound in [*node.args[1:], *(keyword.value for keyword in node.keywords)]:
                self._visit_string_annotation(bound)
        self.generic_visit(node)

    @override
    def visit_Assign(self, node: ast.Assign) -> None:
        self.generic_visit(node)
        self._bind_aliases(node.targets, node.value)

    @override
    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._visit_string_annotation(node.annotation)
        if node.value is not None and _is_type_alias(node.annotation):
            self._visit_string_annotation(node.value)
        self.generic_visit(node)
        self._bind_aliases([node.target], node.value)

    @override
    def visit_arg(self, node: ast.arg) -> None:
        if node.annotation is not None:
            self._visit_string_annotation(node.annotation)
        self.generic_visit(node)

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_returns(node)

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_returns(node)

    def _visit_returns(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> None:
        if node.returns is not None:
            self._visit_string_annotation(node.returns)
        self.generic_visit(node)

    def _bind_aliases(self, targets: list[ast.expr], value: ast.expr | None) -> None:
        if value is None:
            return
        names = {target.id for target in targets if isinstance(target, ast.Name)}
        if self._is_any(value):
            self._any_names.update(names)
        elif self._is_cast(value):
            self._cast_names.update(names)

    def _is_any(self, node: ast.expr) -> bool:
        if isinstance(node, ast.Name):
            return node.id in self._any_names
        return isinstance(node, ast.Attribute) and node.attr == 'Any' and self._is_typing_module(node.value)

    def _is_typing_module(self, node: ast.expr) -> bool:
        return isinstance(node, ast.Name) and node.id in self._modules

    def _is_cast(self, func: ast.expr) -> bool:
        if isinstance(func, ast.Name):
            return func.id in self._cast_names
        return isinstance(func, ast.Attribute) and func.attr == 'cast' and self._is_typing_module(func.value)

    def _visit_string_annotation(self, annotation: ast.expr) -> None:
        for node in ast.walk(annotation):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                self._visit_string_expression(node.value, node.lineno)

    def _visit_string_expression(self, text: str, line: int) -> None:
        try:
            parsed = ast.parse(text.strip(), mode='eval')
        except SyntaxError:
            return
        inner = _TypingNames()
        inner.share_imports_with(self)
        inner.visit(parsed)
        inner._visit_string_annotation(parsed.body)
        if inner.any_lines:
            self.any_lines.add(line)

    def share_imports_with(self, other: _TypingNames) -> None:
        self._modules, self._any_names = other._modules, other._any_names


def _is_type_alias(annotation: ast.expr) -> bool:
    return (isinstance(annotation, ast.Name) and annotation.id == 'TypeAlias') or (
        isinstance(annotation, ast.Attribute) and annotation.attr == 'TypeAlias'
    )


def _is_type_variable(func: ast.expr) -> bool:
    return (isinstance(func, ast.Name) and func.id == 'TypeVar') or (
        isinstance(func, ast.Attribute) and func.attr == 'TypeVar'
    )


def _type_comment_any_lines(comments: dict[int, str]) -> set[int]:
    return {line for line, comment in comments.items() if _type_comment_mentions_any(comment)}


def _type_comment_mentions_any(comment: str) -> bool:
    matches = (TYPE_COMMENT.match(segment) for segment in _segments(comment))
    return any(match is not None and ANY_WORD.search(match.group('body')) for match in matches)


def _is_comment_only(source_lines: list[str], line: int) -> bool:
    return 1 <= line <= len(source_lines) and source_lines[line - 1].lstrip().startswith('#')


def _has_cast_reason(line: int, comments: dict[int, str], source_lines: list[str]) -> bool:
    candidates = [line, *([line - 1] if _is_comment_only(source_lines, line - 1) else [])]
    reasons = [_marked_reason(_segments(comments[at]), CAST_MARKER) for at in candidates if at in comments]
    return any(reason is not None and len(reason) >= MINIMUM_REASON_LENGTH for reason in reasons)


def scan_source(source: str, path: str = '<fixture>') -> Scan:
    """Return the grammar violations and the suppression counts of ``source``."""
    comments = _read_comments(source)
    names = _TypingNames()
    names.visit(ast.parse(source))
    findings: list[Finding] = []
    counts: Counter[str] = Counter()
    for line, comment in sorted(comments.items()):
        segments = _segments(comment)
        for segment in segments:
            _check_ignore_marker(segment, segments, (path, line), findings, counts)
    source_lines = source.splitlines()
    for line, casts in sorted(Counter(names.cast_lines).items()):
        counts['cast'] += casts
        if not _has_cast_reason(line, comments, source_lines):
            findings.append(Finding(path, line, 'cast() needs a "# cast: <reason>" of 15+ characters here or above'))
    for line in sorted(names.any_lines | _type_comment_any_lines(comments)):
        counts['any'] += 1
        reason = _marked_reason(_segments(comments.get(line, '#')), ANY_MARKER)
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


TOP_LEVEL_SUFFIX = '/*.py'


def scanned_files(key: str, root: Path = REPO_ROOT) -> list[Path]:
    """Return the Python files a baseline key names: ``<dir>/*.py`` is the top level of ``dir``, else the whole tree."""
    if key.endswith(TOP_LEVEL_SUFFIX):
        return sorted((root / key.removesuffix(TOP_LEVEL_SUFFIX)).glob('*.py'))
    return sorted(path for path in (root / key).rglob('*.py') if '__pycache__' not in path.parts)


def scan_directory(directory: str, root: Path = REPO_ROOT) -> Scan:
    """Scan every Python file that the baseline key ``directory`` names under ``root``."""
    findings: list[Finding] = []
    counts: Counter[str] = Counter()
    for source_file in scanned_files(directory, root):
        scan = scan_source(source_file.read_text(encoding='utf-8'), source_file.relative_to(root).as_posix())
        findings.extend(scan.findings)
        counts.update(scan.counts)
    return Scan(findings, counts)


def describe_baseline_differences(actual: dict[str, dict[str, int]], baseline: dict[str, dict[str, int]]) -> list[str]:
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


def _kind_counts(counts: JsonObject) -> dict[str, int]:
    assert all(isinstance(count, int) for count in counts.values()), f'expected integer counts, got {counts!r}'
    return {kind: count for kind, count in counts.items() if isinstance(count, int)}


def _load_baseline() -> dict[str, dict[str, int]]:
    document = json_object_map(json.loads(BASELINE_PATH.read_text(encoding='utf-8')))
    return {directory: _kind_counts(counts) for directory, counts in document.items()}


@pytest.mark.small
class DescribeSuppressionGrammar:
    @pytest.mark.parametrize(
        'line',
        [
            'x = f()  # ty: ignore[invalid-assignment]  # stub returns object here',
            'x = f()  # ty: ignore[invalid-assignment, unsound-assignment]  # stub returns object here',
            'x = f()  # type: ignore[attr-defined]  # typed only on Windows (#1150)',
            'x = f()  # type: ignore[attr-defined]  # ty: ignore[missing-attribute]  # typed only on Windows',
            'def h(a: Any) -> None: ...  # noqa: ANN401  # any: pytest hook signature',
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
            ('def h(a: Any) -> None: ...  # noqa: ANN401', 'needs a reason'),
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

        assert [finding.line for finding in scan_source(source).findings] == [3]

    def it_counts_each_kind_of_suppression(self) -> None:
        source = (
            'a = f()  # ty: ignore[invalid-assignment]  # stub returns object here\n'
            'b = f()  # type: ignore[attr-defined]  # typed only on Windows\n'
            'def h(x: Any) -> None: ...  # noqa: ANN401  # any: pytest hook signature\n'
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
class DescribeSuppressionCheckEvasion:
    @pytest.mark.parametrize(
        'source',
        [
            'import typing; value: typing.Any = load()\n',
            "value: 'dict[str, Any]' = load()\n",
            "def f(a: 'list[Any]') -> None: ...\n",
            "def f() -> 'Any': ...\n",
            "value = cast('dict[str, Any]', load())  # cast: json was validated by the schema\n",
            'import typing as t\nvalue: t.Any = load()\n',
            'from typing import Any as Anything\nvalue: Anything = load()\n',
            pytest.param('value: "list[\'Any\']" = load()\n', id='nested-quoted-annotation'),
            pytest.param(
                "from typing import TypeAlias\nJson: TypeAlias = 'dict[str, Any]'\n", id='string-typealias-value'
            ),
            pytest.param("from typing import TypeVar\nT = TypeVar('T', bound='Any')\n", id='string-typevar-bound'),
            pytest.param(
                "value = cast(typ='Any', val=load())  # cast: json was validated by the schema\n",
                id='cast-typ-keyword',
            ),
            pytest.param('value = load()  # type: dict[str, Any]\n', id='pep484-type-comment'),
            pytest.param('def f(a):\n    # type: (Any) -> None\n    pass\n', id='pep484-signature-type-comment'),
            pytest.param(
                'import typing\nA = typing.Any  # any: data loaded from json before validation\nvalue: A = load()\n',
                id='assigned-alias-of-any',
            ),
        ],
    )
    def it_flags_any_however_it_is_written(self, source: str) -> None:
        assert any('refers to Any' in finding.message for finding in scan_source(source).findings)

    @pytest.mark.parametrize(
        'source',
        [
            'from typing import cast as narrow\nvalue = narrow(int, load())\n',
            'import typing as t\nvalue = t.cast(int, load())\n',
            'import typing; value = typing.cast(int, load())\n',
            'import typing\nnarrow = typing.cast\nvalue = narrow(int, load())\n',
        ],
    )
    def it_flags_a_cast_under_another_name(self, source: str) -> None:
        assert any('cast()' in finding.message for finding in scan_source(source).findings)

    @pytest.mark.parametrize(
        'source',
        [
            'x = f()  # type: ignore[attr-defined]  # pragma: no branch\n',
            'x = f()  # ty: ignore[missing-attribute]  # noqa: PLR0913 and more words\n',
            'x = f()  # type: ignore[attr-defined]  # fmt: skip and some more words\n',
            'x = f()  # type: ignore[attr-defined]  # NOQA: E501 long enough words\n',
            'x = f()  # type: ignore[attr-defined]  # nosec B101 B102 B103 B104\n',
            # One case per remaining directive, so dropping any of them from TOOL_DIRECTIVE fails a case. A directive
            # for a tool the project no longer runs (mypy) is still not a reason.
            'x = f()  # type: ignore[attr-defined]  # mypy: disable-error-code=attr-defined\n',
            'x = f()  # type: ignore[attr-defined]  # pyre-ignore[16] and more words here\n',
            'x = f()  # type: ignore[attr-defined]  # pyre-fixme[16] and more words here\n',
            'x = f()  # ty: ignore[unresolved-attribute]  # type: int and some more words\n',
            'x = f()  # type: ignore[attr-defined]  # ty: some directive of length\n',
            'x = f()  # type: ignore[attr-defined]  # pyright: basic and more words\n',
            'x = f()  # type: ignore[attr-defined]  # pylint: disable=no-member\n',
            'x = f()  # type: ignore[attr-defined]  # isort: skip and more words\n',
            'x = f()  # type: ignore[attr-defined]  # ruff: noqa: E501 more words\n',
            'x = f()  # type: ignore[attr-defined]  # flake8: noqa and more words\n',
        ],
    )
    def it_does_not_take_a_tool_directive_as_the_reason_for_an_ignore(self, source: str) -> None:
        assert any('needs a reason' in finding.message for finding in scan_source(source).findings)

    def it_does_not_let_one_cast_borrow_the_reason_of_the_cast_above(self) -> None:
        source = 'a = cast(int, x)  # cast: sqlite returns int for this column\nb = cast(str, y)\n'

        assert [finding.line for finding in scan_source(source).findings] == [2]

    def it_counts_every_cast_on_a_line(self) -> None:
        source = 'a, b = cast(int, x), cast(int, y)  # cast: sqlite returns int for this column\n'

        assert scan_source(source).counts['cast'] == 2

    @pytest.mark.parametrize(
        'source',
        [
            pytest.param('def h(a: Any) -> None: ...  # NOQA: ANN401\n', id='upper-case-noqa'),
            pytest.param('# ruff: noqa: ANN401\nx = 1\n', id='file-level-ruff-noqa'),
        ],
    )
    def it_counts_every_ann401_suppression_ruff_honours(self, source: str) -> None:
        assert scan_source(source).counts['noqa_ann401'] == 1

    @pytest.mark.parametrize(
        'source',
        [
            'text = "dict[str, Any]"\n',
            '"""Docs that mention Any and cast(int, v)."""\n',
            'value: "dict[str, int]" = load()\n',
            'class Box:\n    def cast(self) -> int: ...\n',
        ],
    )
    def it_leaves_alone_text_that_is_not_an_annotation_or_a_typing_call(self, source: str) -> None:
        assert scan_source(source).findings == []


@pytest.mark.small
class DescribeBaselineTightness:
    @pytest.mark.parametrize('delta', [1, -1])
    def it_reports_a_count_that_moved_in_either_direction(self, delta: int) -> None:
        baseline = {'src': {'ty_ignore': 4, 'type_ignore': 0, 'noqa_ann401': 0, 'cast': 2, 'any': 7}}
        actual = {'src': {**baseline['src'], 'cast': 2 + delta}}

        assert describe_baseline_differences(actual, baseline) == [f'src cast: {2 + delta} now, 2 in the baseline']

    def it_reports_nothing_when_the_counts_match(self) -> None:
        counts = {'src': {'ty_ignore': 4, 'type_ignore': 0, 'noqa_ann401': 0, 'cast': 2, 'any': 7}}

        assert describe_baseline_differences(counts, counts) == []

    def it_reports_a_directory_missing_from_the_baseline(self) -> None:
        actual = {'tests': {'ty_ignore': 1, 'type_ignore': 0, 'noqa_ann401': 0, 'cast': 0, 'any': 0}}

        assert describe_baseline_differences(actual, {}) == ['tests ty_ignore: 1 now, 0 in the baseline']


@pytest.mark.medium
class DescribeTypingSuppressionsInTheRepository:
    @pytest.mark.parametrize('directory', SCANNED_DIRECTORIES)
    def it_finds_no_suppression_that_breaks_the_grammar(self, directory: str) -> None:
        findings = scan_directory(directory).findings

        assert findings == [], '\n' + '\n'.join(str(finding) for finding in findings)

    def it_matches_the_counts_in_the_baseline_file_in_both_directions(self) -> None:
        actual = {directory: _counts_of(scan_directory(directory)) for directory in SCANNED_DIRECTORIES}

        differences = describe_baseline_differences(actual, _load_baseline())

        assert differences == [], (
            'Suppression counts changed. Write the counts below to tests/config/typing_suppressions_baseline.json '
            f'(the baseline only ever moves down):\n{json.dumps(actual, indent=2, sort_keys=True)}\n'
            + '\n'.join(differences)
        )

    @pytest.mark.parametrize('directory', [d for d in SCANNED_DIRECTORIES if '*' not in d])
    def it_scans_only_directories_that_exist(self, directory: str) -> None:
        assert (REPO_ROOT / directory).is_dir()

    def it_scans_every_tests_subdirectory_that_holds_python_files(self) -> None:
        subdirectories_with_python = {
            f'tests/{child.name}'
            for child in (REPO_ROOT / 'tests').iterdir()
            if child.is_dir() and any(child.rglob('*.py'))
        }

        assert subdirectories_with_python - set(SCANNED_DIRECTORIES) == set()

    @pytest.mark.parametrize('directory', TY_GATED_DIRECTORIES)
    def it_scans_every_directory_ty_gates(self, directory: str) -> None:
        # ``tests`` is scanned as its root files plus one entry per subdirectory, so either form counts.
        assert {directory, f'{directory}/*.py'} & set(SCANNED_DIRECTORIES)

    @pytest.mark.parametrize('filename', TY_GATED_ROOT_FILES)
    def it_scans_every_root_file_ty_gates(self, filename: str) -> None:
        assert './*.py' in SCANNED_DIRECTORIES
        assert (REPO_ROOT / filename).is_file()

    def it_records_the_baseline_for_exactly_the_scanned_directories(self) -> None:
        assert sorted(_load_baseline()) == sorted(SCANNED_DIRECTORIES)

    def it_scans_a_tree_it_is_given(self, tmp_path: Path) -> None:
        (tmp_path / 'pkg').mkdir()
        (tmp_path / 'pkg' / 'mod.py').write_text('y = cast(int, v)\n', encoding='utf-8')

        scan = scan_directory('pkg', root=tmp_path)

        assert [str(finding) for finding in scan.findings] == [
            'pkg/mod.py:1: cast() needs a "# cast: <reason>" of 15+ characters here or above'
        ]

    def it_scans_only_the_top_level_files_for_a_star_key(self, tmp_path: Path) -> None:
        (tmp_path / 'pkg' / 'sub').mkdir(parents=True)
        (tmp_path / 'pkg' / 'top.py').write_text('y = cast(int, v)\n', encoding='utf-8')
        (tmp_path / 'pkg' / 'sub' / 'nested.py').write_text('y = cast(int, v)\n', encoding='utf-8')

        scan = scan_directory('pkg/*.py', root=tmp_path)

        assert [str(finding) for finding in scan.findings] == [
            'pkg/top.py:1: cast() needs a "# cast: <reason>" of 15+ characters here or above'
        ]

    def it_names_root_files_without_a_dot_prefix_for_the_root_key(self, tmp_path: Path) -> None:
        (tmp_path / 'pkg').mkdir()
        (tmp_path / 'top.py').write_text('y = cast(int, v)\n', encoding='utf-8')
        (tmp_path / 'pkg' / 'nested.py').write_text('y = cast(int, v)\n', encoding='utf-8')

        scan = scan_directory('./*.py', root=tmp_path)

        assert [str(finding) for finding in scan.findings] == [
            'top.py:1: cast() needs a "# cast: <reason>" of 15+ characters here or above'
        ]

    @pytest.mark.parametrize('key', ['missing', 'missing/*.py'])
    def it_counts_nothing_for_a_directory_that_holds_no_python_files_yet(self, tmp_path: Path, key: str) -> None:
        scan = scan_directory(key, root=tmp_path)

        assert (scan.findings, _counts_of(scan)) == ([], dict.fromkeys(KINDS, 0))
