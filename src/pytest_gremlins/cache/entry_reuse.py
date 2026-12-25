"""Entry reuse: keep a cached verdict through an edit that changed nothing the gremlin's own run executed.

Today's cache key retires every verdict in a file, and in every file whose import reach holds it, when that file
changes. A gremlin's run records which project functions it entered (:mod:`pytest_gremlins.parallel.entry_recording`);
this module decides, after an edit, whether those functions and everything outside function bodies are unchanged, so
the recorded verdict is still the verdict a fresh run reaches.

A file's *shape* is what that decision compares. Each function has a fingerprint of its body, and the file has one
fingerprint of everything outside function bodies: module and class-body code, decorators, signatures, defaults and
annotations. Both include line and column positions, so a comment-only edit changes nothing, a reformatted line
changes its function, and any edit that adds or removes a line moves later code and so changes the outside
fingerprint. A line shift therefore falls back to today's whole-file rule: code that reads a line number (a
traceback, ``co_firstlineno``, ``inspect``) sees the same numbers whenever reuse is allowed.
"""

from __future__ import annotations

import ast
from collections import Counter
import contextlib
from dataclasses import dataclass
import functools
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from typing import (
    TYPE_CHECKING,
    TypeGuard,
    get_args,
)

from pytest_gremlins._typing_compat import override
from pytest_gremlins.cache.incremental import _STORED_TIMEOUT_FIELD
from pytest_gremlins.parallel.entry_recording import (
    ENTRY_RECORD_DIR_ENV_VAR,
    EntryRecording,
    Recordable,
    read_entry_recording,
    record_file_for,
)
from pytest_gremlins.parallel.first_failure import FailurePhase

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterable,
        Mapping,
        MutableMapping,
        Sequence,
    )

    from pytest_gremlins.cache.types import CachedGremlinResult
    from pytest_gremlins.instrumentation.gremlin import Gremlin

ENTRY_REUSE_ENV_VAR = 'GREMLIN_ENTRY_REUSE'
"""Set to ``0`` to turn entry reuse off; every other value, and no value, leaves it on."""

ENTRY_RECORDS_FILE_NAME = 'entry_records.db'

MODULE_SCOPE = '<module>'
"""The scope of a gremlin outside every function body."""

_REUSABLE_STATUSES = frozenset({'zapped', 'survived'})

_UNREADABLE = '\0unreadable: '
"""How :meth:`EntryReuse.covered_sources` marks a file it could not read; the marker hashes the same every time."""

_FAILURE_PHASES = frozenset(get_args(FailurePhase))

OUTSIDE = '<outside>'
"""What :func:`function_of_code` returns for code outside every function body: module and class-body code."""

_FOLDED_CODE_NAMES = frozenset({'<lambda>', '<genexpr>', '<listcomp>', '<dictcomp>', '<setcomp>', '<locals>'})


@dataclass(frozen=True)
class FunctionSpan:
    """Where one function's body sits in its file.

    Attributes:
        qualname: The function's ``__qualname__``, which is also its code object's ``co_qualname``.
        body_start: The first line of the body.
        end: The last line of the function.
    """

    qualname: str
    body_start: int
    end: int


@dataclass(frozen=True)
class FileShape:
    """The fingerprints an edit is compared by.

    Attributes:
        outside: Fingerprint of everything outside function bodies, positions included.
        functions: Fingerprint of each function's body, positions included, by qualname. Defs that share a
            qualname (a property's getter and setter, a conditional redefinition) share one fingerprint, so an
            edit to any of them changes it.
        classes: The qualname of every class, whose bodies are outside every function body.
        spans: Where each function's body sits, for :meth:`scope_of_line`.
    """

    outside: str
    functions: dict[str, str]
    classes: frozenset[str]
    spans: tuple[FunctionSpan, ...]

    def scope_of_line(self, line: int) -> str | None:
        """Return the innermost function whose body holds ``line``, or ``None`` when it is outside every body."""
        holding = [span for span in self.spans if span.body_start <= line <= span.end]
        return max(holding, key=lambda span: span.body_start).qualname if holding else None


def shape_of(source: str) -> FileShape | None:
    r"""Return the shape of a Python source file, or ``None`` when it does not parse.

    Examples:
        >>> shape = shape_of('def f():\n    return 1\n')
        >>> sorted(shape.functions)
        ['f']
        >>> shape.scope_of_line(2)
        'f'
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    bodies: dict[str, list[ast.stmt]] = {}
    classes: set[str] = set()
    spans: list[FunctionSpan] = []
    for qualname, node in _scopes_by_qualname(tree, ''):
        if isinstance(node, ast.ClassDef):
            classes.add(qualname)
            continue
        bodies.setdefault(qualname, []).extend(node.body)
        spans.append(FunctionSpan(qualname, node.body[0].lineno, node.end_lineno or node.lineno))
    functions = {qualname: _fingerprint(ast.Module(body=body, type_ignores=[])) for qualname, body in bodies.items()}
    return FileShape(
        outside=_fingerprint(_without_end_positions(_BodyBlanker().visit(tree))),
        functions=functions,
        classes=frozenset(classes),
        spans=tuple(spans),
    )


def function_of_code(code_qualname: str, shape: FileShape) -> str | None:
    r"""Return the function whose body holds code named ``code_qualname``, :data:`OUTSIDE`, or ``None``.

    A lambda, generator expression or comprehension runs inside the function that defines it, so it folds into that
    function, and so does a class body inside a function. Module code, other class bodies and anything defined
    directly in them are :data:`OUTSIDE` every function body. ``None`` means the file defines no such code, so
    what the code depends on is unknown.

    Examples:
        >>> shape = shape_of('def f():\n    return lambda: 1\n')
        >>> function_of_code('f.<locals>.<lambda>', shape)
        'f'
        >>> function_of_code('<module>', shape)
        '<outside>'
        >>> function_of_code('g', shape) is None
        True
    """
    parts = code_qualname.split('.')
    while parts and parts[-1] in _FOLDED_CODE_NAMES:
        parts.pop()
    candidate = '.'.join(parts)
    if candidate in shape.functions:
        return candidate
    if candidate in shape.classes and '<locals>' in parts:
        enclosing = '.'.join(parts[: len(parts) - 1 - parts[::-1].index('<locals>')])
        return enclosing if enclosing in shape.functions else None
    if not candidate or candidate == '<module>' or candidate in shape.classes:
        return OUTSIDE
    return None


_Scope = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef


def _scopes_by_qualname(node: ast.AST, prefix: str) -> list[tuple[str, _Scope]]:
    found: list[tuple[str, _Scope]] = []
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            qualname = prefix + child.name
            found.append((qualname, child))
            found.extend(_scopes_by_qualname(child, qualname + '.<locals>.'))
        elif isinstance(child, ast.ClassDef):
            qualname = prefix + child.name
            found.append((qualname, child))
            found.extend(_scopes_by_qualname(child, qualname + '.'))
        else:
            found.extend(_scopes_by_qualname(child, prefix))
    return found


class _BodyBlanker(ast.NodeTransformer):
    """Replace every function body with what the function shows without being entered.

    That is its docstring, which ``__doc__`` and doctests read, and whether it is a generator, which a call that is
    never iterated shows without starting the body. The function's own positions, and so its length, stay.
    """

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        node.body = _visible_without_entering(node)
        return node

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        node.body = _visible_without_entering(node)
        return node


def _visible_without_entering(function: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.stmt]:
    docstring = ast.get_docstring(function, clean=False)
    visible: list[ast.stmt] = [] if docstring is None else [ast.Expr(ast.Constant(docstring))]
    visible.append(ast.Expr(ast.Yield()) if _is_generator(function) else ast.Pass())
    return visible


def _is_generator(function: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """Return whether ``yield`` in the function's own scope, not a nested one, makes it a generator."""
    pending: list[ast.AST] = list(function.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.Yield, ast.YieldFrom)):
            return True
        if not isinstance(node, _NESTED_SCOPES):
            pending.extend(ast.iter_child_nodes(node))
    return False


_NESTED_SCOPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)


_SHAPES_KEPT = 1024
"""How many file shapes stay parsed: every gremlin of a run checks the same covered files, so each parses once."""

_UNWATCHED_READER = 'FileIO'
"""``io.FileIO`` opens a file without the wrapped entry points; a covered file naming it may read source unseen."""

_memoized_shape_of = functools.lru_cache(maxsize=_SHAPES_KEPT)(shape_of)


def _without_end_positions(tree: ast.AST) -> ast.AST:
    """Drop where nodes end, which a longer last body line moves; where every node starts still shows a line shift."""
    for node in ast.walk(tree):
        if hasattr(node, 'end_lineno'):
            vars(node).update(end_lineno=None, end_col_offset=None)
    return tree


def _fingerprint(node: ast.AST) -> str:
    return hashlib.sha256(ast.dump(node, include_attributes=True).encode()).hexdigest()


@dataclass(frozen=True)
class EntryRecord:
    """What a verdict was reached against: the run's tests and the fingerprints of what it could depend on.

    Attributes:
        row: The cached verdict.
        selected_tests: The tests the run selected, in order.
        covered: The outside fingerprint of every project file the cache key covered, by path relative to rootdir.
        functions: The body fingerprint of every function the run entered, and of the gremlin's own function, by
            file and qualname.
        reads: The whole-content hash of every project source file the run read as data, by path relative to rootdir.
    """

    row: CachedGremlinResult
    selected_tests: tuple[str, ...]
    covered: dict[str, str]
    functions: dict[str, dict[str, str]]
    reads: dict[str, str]

    def to_json(self) -> str:
        """Return the record as JSON text."""
        return json.dumps(
            {
                'row': self.row,
                'selected_tests': list(self.selected_tests),
                'covered': self.covered,
                'functions': self.functions,
                'reads': self.reads,
            }
        )

    @classmethod
    def from_json(cls, text: str) -> EntryRecord | None:
        """Return the record ``text`` holds, or ``None`` when it holds none to trust.

        A record from a version that kept no reads is not trusted: it would otherwise read as a run that read nothing.
        """
        try:
            payload = json.loads(text)
        except ValueError:
            return None
        if not isinstance(payload, dict):
            return None
        row, tests, covered, functions, reads = (
            payload.get(key) for key in ('row', 'selected_tests', 'covered', 'functions', 'reads')
        )
        if not (isinstance(row, dict) and isinstance(tests, list) and _is_text_map(covered) and _is_text_map(reads)):
            return None
        if not (isinstance(functions, dict) and all(_is_text_map(names) for names in functions.values())):
            return None
        if not _is_trusted_verdict(row) or not all(isinstance(test, str) for test in tests):
            return None
        return cls(row, tuple(tests), covered, functions, reads)


def _is_text_map(value: object) -> bool:
    return isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())


def _is_reusable_status(value: object) -> bool:
    return isinstance(value, str) and value in _REUSABLE_STATUSES


def _is_optional_text(value: object) -> bool:
    return value is None or isinstance(value, str)


def _is_optional_elapsed_ms(value: object) -> bool:
    """Whether ``value`` is an elapsed time as the cache writes it: ``None`` or a finite number that is not a bool."""
    return value is None or (isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value))


def _is_optional_timeout(value: object) -> bool:
    return value is None or (isinstance(value, int) and not isinstance(value, bool))


def _is_text(value: object) -> bool:
    return isinstance(value, str)


def _is_failure_phase(value: object) -> bool:
    return isinstance(value, str) and value in _FAILURE_PHASES


_REQUIRED_VERDICT_FIELDS: dict[str, Callable[[object], bool]] = {
    'status': _is_reusable_status,
    'killing_test': _is_optional_text,
    'execution_time_ms': _is_optional_elapsed_ms,
    _STORED_TIMEOUT_FIELD: _is_optional_timeout,
}
_OPTIONAL_VERDICT_FIELDS: dict[str, Callable[[object], bool]] = {
    'error_output': _is_text,
    'failure_phase': _is_failure_phase,
}
_VERDICT_FIELDS = {**_REQUIRED_VERDICT_FIELDS, **_OPTIONAL_VERDICT_FIELDS}


def _is_trusted_verdict(row: dict[str, object]) -> TypeGuard[CachedGremlinResult]:
    """Whether ``row`` has exactly the fields this version writes for a reusable verdict, each of its written type.

    The row is handed on as it is, with the ``_mutant_timeout`` stamp the timeout rule reads when the verdict is reused,
    so that stamp is required too. A field this version does not know is refused, not dropped: it may carry a meaning
    this version cannot honour. A refused record makes its gremlin run again.
    """
    if not _REQUIRED_VERDICT_FIELDS.keys() <= row.keys() <= _VERDICT_FIELDS.keys():
        return False
    return all(_VERDICT_FIELDS[field](value) for field, value in row.items())


def record_from_recording(
    row: CachedGremlinResult,
    selected_tests: Sequence[str],
    recording: EntryRecording,
    covered_sources: Mapping[str, str],
    own: tuple[str, str],
    *,
    content_only: frozenset[str] = frozenset(),
    instrumented: frozenset[str],
) -> EntryRecord | None:
    """Return the record to keep for a fresh verdict, or ``None`` when it could not be reused safely later.

    Args:
        row: The verdict the run reached.
        selected_tests: The tests the run selected, in order.
        recording: What the run entered, by path relative to rootdir.
        covered_sources: The text of every project file the cache key covers, by path relative to rootdir.
        own: The gremlin's file and the function holding it, or :data:`MODULE_SCOPE`.
        content_only: Covered files checked by their whole content, whose entered functions are not needed.
        instrumented: Files holding gremlins, by path relative to rootdir; a run that read one keeps no record.

    Returns:
        The record, or ``None`` for a verdict other than zapped or survived, a run that did something the recording
        cannot see, a run that read a project source file outside the covered files, holding gremlins or unreadable,
        or entered code that cannot be traced to a function of its file.
    """
    if row.get('status') not in _REUSABLE_STATUSES or recording.unseen:
        return None
    if not recording.read <= covered_sources.keys() or recording.read & instrumented:
        return None
    if any(covered_sources[path].startswith(_UNREADABLE) for path in recording.read):
        return None
    shapes = _shapes(covered_sources, content_only)
    entered = {path: names for path, names in recording.entered.items() if shapes.get(path) is not None}
    own_file, own_scope = own
    if own_scope != MODULE_SCOPE and own_file not in content_only:
        entered[own_file] = entered.get(own_file, frozenset()) | {own_scope}
    functions: dict[str, dict[str, str]] = {}
    for path, names in entered.items():
        shape = shapes.get(path)
        if shape is None:
            return None
        for name in names:
            function = function_of_code(name, shape)
            if function is None:
                return None
            if function != OUTSIDE:
                functions.setdefault(path, {})[function] = shape.functions[function]
    covered = {path: _outside_fingerprint(shape, covered_sources[path]) for path, shape in shapes.items()}
    reads = {path: _content_hash(covered_sources[path]) for path in sorted(recording.read)}
    return EntryRecord(row, tuple(selected_tests), covered, functions, reads)


def reused_row(
    record: EntryRecord,
    selected_tests: Sequence[str],
    covered_sources: Mapping[str, str],
    *,
    content_only: frozenset[str] = frozenset(),
) -> CachedGremlinResult | None:
    """Return the recorded verdict when it still holds for today's tests and covered files, else ``None``.

    It holds when the selection is the same tests in the same order, the covered files are the same files with the
    same code outside function bodies, every function the run entered has the same body, and every project source
    file the run read as data has the same whole content, comments included. It never holds when a
    covered file names ``FileIO``, which reads a file without passing anything the recorder watches.
    """
    if tuple(selected_tests) != record.selected_tests or set(covered_sources) != set(record.covered):
        return None
    if any(_UNWATCHED_READER in source for source in covered_sources.values()):
        return None
    shapes = _shapes(covered_sources, content_only)
    for path, fingerprint in record.covered.items():
        if _outside_fingerprint(shapes[path], covered_sources[path]) != fingerprint:
            return None
    for path, functions in record.functions.items():
        shape = shapes[path]
        if shape is None or any(shape.functions.get(name) != body for name, body in functions.items()):
            return None
    if any(_content_hash(covered_sources[path]) != content for path, content in record.reads.items()):
        return None
    return record.row


def _shapes(covered_sources: Mapping[str, str], content_only: frozenset[str]) -> dict[str, FileShape | None]:
    """Return each covered file's shape; a content-only file gets none, so its whole text is its fingerprint."""
    return {
        path: None if path in content_only else _memoized_shape_of(source) for path, source in covered_sources.items()
    }


def _outside_fingerprint(shape: FileShape | None, source: str) -> str:
    if shape is None:
        return 'unparsed:' + hashlib.sha256(source.encode('utf-8', 'surrogatepass')).hexdigest()
    return shape.outside


def _content_hash(source: str) -> str:
    return hashlib.sha256(source.encode('utf-8', 'surrogateescape')).hexdigest()


@dataclass(frozen=True)
class MutationIdentity:
    """A gremlin's identity across edits: its ids renumber, this does not while its own function is unchanged.

    Attributes:
        key: The file, the function holding the mutation, the operator, the description, the mutation's line and
            column, and its ordinal among the file's mutations that share all of those. The position keeps a
            gremlin's identity when an identical mutation elsewhere drops out; reuse already needs it unchanged.
        own: The gremlin's file and the function holding it, or :data:`MODULE_SCOPE`.
    """

    key: str
    own: tuple[str, str]


def mutation_identities(
    gremlins: Iterable[Gremlin], sources: Mapping[str, str], relative: Mapping[str, str]
) -> dict[str, MutationIdentity]:
    """Map each gremlin id to its identity; a gremlin whose file does not parse gets none.

    Args:
        gremlins: The run's gremlins, in id order.
        sources: The original text of each gremlin's file, by the gremlin's ``file_path``.
        relative: Each gremlin ``file_path`` as a path relative to rootdir.
    """
    shapes: dict[str, FileShape | None] = {}
    seen: Counter[str] = Counter()
    identities: dict[str, MutationIdentity] = {}
    for gremlin in gremlins:
        if gremlin.file_path not in shapes:
            source = sources.get(gremlin.file_path)
            shapes[gremlin.file_path] = _memoized_shape_of(source) if source is not None else None
        shape = shapes[gremlin.file_path]
        file = relative.get(gremlin.file_path)
        if shape is None or file is None:
            continue
        scope = shape.scope_of_line(gremlin.line_number) or MODULE_SCOPE
        position = [gremlin.line_number, getattr(gremlin.original_node, 'col_offset', None)]
        base = json.dumps([file, scope, gremlin.operator_name, gremlin.description, *position])
        identities[gremlin.gremlin_id] = MutationIdentity(f'{base}#{seen[base]}', (file, scope))
        seen[base] += 1
    return identities


def entry_reuse_enabled(environ: Mapping[str, str]) -> bool:
    """Whether entry reuse can run: Python 3.12 or later, and not turned off with ``GREMLIN_ENTRY_REUSE=0``.

    Examples:
        >>> entry_reuse_enabled({'GREMLIN_ENTRY_REUSE': '0'})
        False
    """
    return environ.get(ENTRY_REUSE_ENV_VAR, '').strip() != '0' and sys.version_info >= (3, 12)


class EntryReuse:
    """One session's entry reuse: the record store, the directory children record into, and the file reads.

    Every failure to read or write a record behaves as no record, so it can only cost a re-run.
    """

    def __init__(self, cache_dir: Path, rootdir: Path, environ: MutableMapping[str, str]) -> None:
        """Open the record store and point gremlin children at a fresh recording directory.

        Args:
            cache_dir: The incremental cache's directory; the records live next to its results.
            rootdir: The pytest rootdir, which record paths are relative to.
            environ: The environment gremlin subprocesses inherit; :meth:`close` restores it.
        """
        self._rootdir = os.path.realpath(rootdir)
        self._recordable = Recordable(os.fspath(rootdir))
        self._environ = environ
        self._previous_record_dir = environ.get(ENTRY_RECORD_DIR_ENV_VAR)
        self.record_dir = Path(tempfile.mkdtemp(prefix='pytest_gremlins_entries_'))
        environ[ENTRY_RECORD_DIR_ENV_VAR] = str(self.record_dir)
        self._sources: dict[Path, str] = {}
        self._relative: dict[Path, str] = {}
        self._identities: dict[str, MutationIdentity] | None = None
        self._instrumented: frozenset[str] | None = None
        cache_dir.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(cache_dir / ENTRY_RECORDS_FILE_NAME)
        self._conn.execute('CREATE TABLE IF NOT EXISTS records (entry_key TEXT PRIMARY KEY, record_json TEXT NOT NULL)')
        self._conn.commit()

    def identity_of(
        self, gremlin: Gremlin, gremlins: Sequence[Gremlin], sources: Mapping[str, str]
    ) -> MutationIdentity | None:
        """Return the gremlin's identity, computing every gremlin's on first use."""
        if self._identities is None:
            relative = {path: self.relative(Path(path)) for path in sources}
            self._identities = mutation_identities(gremlins, sources, relative)
        return self._identities.get(gremlin.gremlin_id)

    def instrumented(self, files: Iterable[str]) -> frozenset[str]:
        """Return the files holding gremlins, relative to rootdir, worked out on first use and kept for the session."""
        if self._instrumented is None:
            self._instrumented = frozenset(self.relative(Path(path)) for path in files)
        return self._instrumented

    def relative(self, path: Path) -> str:
        """Return ``path`` relative to rootdir, with symlinks resolved once per session, as a POSIX path.

        Every gremlin's record names the same covered files, so a path is resolved on first use and kept, like its
        text in :meth:`covered_sources`.
        """
        known = self._relative.get(path)
        if known is None:
            known = self._relative[path] = Path(os.path.relpath(os.path.realpath(path), self._rootdir)).as_posix()
        return known

    def covered_sources(self, covered: Iterable[Path]) -> dict[str, str]:
        """Return the current text of every covered file by relative path; an unreadable file reads as a marker."""
        texts: dict[str, str] = {}
        for path in covered:
            if path not in self._sources:
                try:
                    self._sources[path] = path.read_text(encoding='utf-8', errors='surrogateescape')
                except OSError as error:
                    self._sources[path] = f'{_UNREADABLE}{type(error).__name__}'
            texts[self.relative(path)] = self._sources[path]
        return texts

    def reads_unchanged(self, covered: Iterable[Path], read: frozenset[str]) -> bool:
        """Whether every covered file in ``read`` still holds, on disk, the text this session first read of it.

        :meth:`covered_sources` keeps a file's text from its first read, which a gremlin's lookup makes before its run.
        A read file that changed since then, is gone, or was never read this session cannot vouch for what the run
        read, so its record is not kept.
        """
        for path in covered:
            if self.relative(path) not in read:
                continue
            first = self._sources.get(path)
            try:
                now = path.read_text(encoding='utf-8', errors='surrogateescape')
            except OSError:
                return False
            if first is None or now != first:
                return False
        return True

    def content_only(self, covered: Iterable[Path], is_test_side: Callable[[Path], bool]) -> frozenset[str]:
        """Return the covered files to check by whole content: test-side files and files no recorder attributes."""
        return frozenset(
            self.relative(path) for path in covered if is_test_side(path) or not self._recordable(os.fspath(path))
        )

    def recording_of(self, gremlin_id: str) -> EntryRecording | None:
        """Return the recording the gremlin's child wrote, with paths relative to rootdir."""
        recording = read_entry_recording(record_file_for(self.record_dir, gremlin_id))
        if recording is None:
            return None
        entered = {self.relative(Path(path)): names for path, names in recording.entered.items()}
        read = frozenset(self.relative(Path(path)) for path in recording.read)
        return EntryRecording(entered, recording.unseen, read)

    def get(self, entry_key: str) -> EntryRecord | None:
        """Return the record stored under ``entry_key``, or ``None``."""
        try:
            row = self._conn.execute('SELECT record_json FROM records WHERE entry_key = ?', (entry_key,)).fetchone()
        except sqlite3.Error:
            return None
        return EntryRecord.from_json(row[0]) if row is not None else None

    def put(self, entry_key: str, record: EntryRecord) -> None:
        """Store ``record`` under ``entry_key``; committed by :meth:`flush` or :meth:`close`."""
        with contextlib.suppress(sqlite3.Error):
            self._conn.execute(
                'INSERT OR REPLACE INTO records (entry_key, record_json) VALUES (?, ?)', (entry_key, record.to_json())
            )

    def clear(self) -> None:
        """Remove every record."""
        with contextlib.suppress(sqlite3.Error):
            self._conn.execute('DELETE FROM records')
            self._conn.commit()

    def flush(self) -> None:
        """Commit the stored records."""
        with contextlib.suppress(sqlite3.Error):
            self._conn.commit()

    def close(self) -> None:
        """Commit and close the store, remove the recording directory and restore the environment."""
        self.flush()
        with contextlib.suppress(sqlite3.Error):
            self._conn.close()
        shutil.rmtree(self.record_dir, ignore_errors=True)
        if self._previous_record_dir is None:
            self._environ.pop(ENTRY_RECORD_DIR_ENV_VAR, None)
        else:
            self._environ[ENTRY_RECORD_DIR_ENV_VAR] = self._previous_record_dir
