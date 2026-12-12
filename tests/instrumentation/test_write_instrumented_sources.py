"""Tests for _write_instrumented_sources future-import ordering fix."""

from __future__ import annotations

import ast
import base64
import importlib.machinery
import json
import os
from pathlib import Path
import pickle
import traceback
import types
from typing import cast

import pytest

from pytest_gremlins.instrumentation.origin_finder import (
    GremlinLoader,
    InstrumentedEntry,
    InstrumentedSources,
    file_identity,
    normalize_origin,
)
from pytest_gremlins.instrumentation.spawn_hook import SPAWN_HOOK_DIRNAME
from pytest_gremlins.plugin import (
    _add_source_file,
    _inject_gremlin_active,
    _write_instrumented_sources,
)

from .recursion_error import _raise_recursion_error


def _injected_body(source: str) -> list[ast.stmt]:
    """Parse ``source``, inject the activation variable, and return the body of the resulting module."""
    return _inject_gremlin_active(ast.parse(source)).body


def _sources_json(result_dir: Path) -> InstrumentedSources:
    # cast: json.loads returns Any; _write_instrumented_sources writes exactly this shape
    return cast('InstrumentedSources', json.loads((result_dir / 'sources.json').read_text()))


def _shipped_entry(tmp_path: Path, source: str, name: str = 'mymod.py') -> InstrumentedEntry:
    """Instrument ``source`` as ``name`` and return the ``sources.json`` entry the parent ships for it."""
    original_path = str(tmp_path / name)
    result_dir = _write_instrumented_sources({original_path: ast.parse(source)}, tmp_path)
    return _sources_json(result_dir)[normalize_origin(original_path)]


def _import_shipped(entry: InstrumentedEntry, *, source: str = '') -> types.ModuleType:
    """Run ``entry`` through the loader's public ``exec_module`` as a child process imports it."""
    origin = entry['origin']
    tree = entry.get('tree')
    assert tree is not None, 'sources.json shipped no tree, so the loader would compile the fallback source instead'
    loader = GremlinLoader(tree, source=source)
    module = types.ModuleType('mymod')
    module.__spec__ = importlib.machinery.ModuleSpec('mymod', loader, origin=origin)
    loader.exec_module(module)
    return module


def _written_module(tmp_path: Path, source: str, name: str = 'mymod.py') -> types.ModuleType:
    """Instrument ``source`` as ``name`` and return it imported from the shipped tree, as the child does."""
    return _import_shipped(_shipped_entry(tmp_path, source, name))


def _node_names(nodes: list[ast.stmt]) -> list[str]:
    """Return a short label for each top-level statement to make assertions readable."""
    labels = []
    for node in nodes:
        if isinstance(node, ast.ImportFrom) and node.module == '__future__':
            labels.append('future_import')
        elif isinstance(node, ast.Import):
            labels.append('import')
        elif isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            labels.append(f'assign:{node.targets[0].id}')
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            labels.append('docstring')
        elif isinstance(node, ast.Delete):
            labels.append('del')
        else:
            labels.append(type(node).__name__)
    return labels


@pytest.mark.medium
class DescribeInjectGremlinActive:
    """The activation assignment goes after the module docstring and every future import, before user code."""

    def it_injects_gremlin_active_assignment_before_regular_code(self) -> None:
        body = _injected_body('import os\nx = 1\n')
        labels = _node_names(body)

        # injection (assign:__gremlin_active__) must appear before user code (assign:x)
        assert 'assign:__gremlin_active__' in labels
        assert labels.index('assign:__gremlin_active__') < labels.index('assign:x')

    def it_places_injection_after_future_import(self) -> None:
        body = _injected_body('from __future__ import annotations\nimport os\nx = 1\n')
        labels = _node_names(body)

        assert 'future_import' in labels
        assert 'assign:__gremlin_active__' in labels
        # future import must come before the injection
        assert labels.index('future_import') < labels.index('assign:__gremlin_active__')

    def it_places_module_docstring_before_future_import_and_injection(self) -> None:
        body = _injected_body(
            '"""Module docstring."""\nfrom __future__ import annotations\nimport os\n',
        )
        labels = _node_names(body)

        assert labels[0] == 'docstring', f'Expected docstring first, got: {labels}'
        assert labels[1] == 'future_import', f'Expected future_import second, got: {labels}'
        assert 'assign:__gremlin_active__' in labels
        assert labels.index('future_import') < labels.index('assign:__gremlin_active__')

    def it_places_docstring_first_when_there_is_no_future_import(self) -> None:
        body = _injected_body('"""Just a docstring."""\nx = 1\n')
        labels = _node_names(body)

        assert labels[0] == 'docstring', f'Expected docstring first, got: {labels}'
        assert 'assign:__gremlin_active__' in labels
        assert labels.index('docstring') < labels.index('assign:__gremlin_active__')

    def it_puts_the_injection_first_when_the_source_has_no_docstring_or_future_import(self) -> None:
        body = _injected_body('x = 42\n')
        labels = _node_names(body)

        assert labels == ['import', 'assign:__gremlin_active__', 'del', 'assign:x']

    def it_emits_only_the_injection_for_an_empty_module(self) -> None:
        body = _injected_body('')
        labels = _node_names(body)

        assert labels == ['import', 'assign:__gremlin_active__', 'del']

    def it_places_injection_after_multiple_future_imports(self) -> None:
        source = 'from __future__ import annotations\nfrom __future__ import division\nimport os\n'
        body = _injected_body(source)
        labels = _node_names(body)

        assert labels == ['future_import', 'future_import', 'import', 'assign:__gremlin_active__', 'del', 'import']

    def it_places_injection_after_docstring_and_multiple_future_imports(self) -> None:
        source = '"""Module docstring."""\nfrom __future__ import annotations\nfrom __future__ import division\nx = 1\n'
        body = _injected_body(source)
        labels = _node_names(body)

        assert labels == [
            'docstring',
            'future_import',
            'future_import',
            'import',
            'assign:__gremlin_active__',
            'del',
            'assign:x',
        ]


@pytest.mark.medium
class DescribeWriteInstrumentedSources:
    """_write_instrumented_sources ships a tree that compiles and runs with the activation variable."""

    def it_produces_valid_syntax_when_source_has_future_import(self, tmp_path: Path) -> None:
        # The core regression: prepending before a future import is a SyntaxError, raised when the tree compiles.
        source = 'from __future__ import annotations\n\ndef foo(x: int) -> str:\n    return str(x)\n'

        _written_module(tmp_path, source)

        assert _node_names(_injected_body(source))[0] == 'future_import'

    def it_includes_gremlin_active_variable_in_output(self, tmp_path: Path) -> None:
        module = _written_module(tmp_path, 'from __future__ import annotations\nx = 1\n')

        assert '__gremlin_active__' in vars(module)

    def it_records_the_source_path_without_following_symlinks_as_the_origin(self, tmp_path: Path) -> None:
        real = tmp_path / 'real.py'
        real.write_text('x = 1\n')
        original_path = tmp_path / 'mymod.py'
        original_path.symlink_to(real)
        result_dir = _write_instrumented_sources({str(original_path): ast.parse('x = 1\n')}, tmp_path)
        sources = json.loads((result_dir / 'sources.json').read_text())
        assert sources[normalize_origin(str(real))]['origin'] == str(original_path)


@pytest.mark.medium
class DescribeLightweightRunnerDisabled:
    """The lightweight runner cannot reproduce pytest's environment, so it is not offered (issue #538)."""

    def it_writes_no_lightweight_runner_into_the_instrumented_directory(self, tmp_path: Path) -> None:
        asts = {str(tmp_path / 'mymod.py'): ast.parse('x = 1')}

        instrumented_dir = _write_instrumented_sources(asts, tmp_path)

        assert not (instrumented_dir / 'gremlin_lightweight_runner.py').exists()

    def it_still_writes_the_bootstrap_the_pytest_path_runs_through(self, tmp_path: Path) -> None:
        asts = {str(tmp_path / 'mymod.py'): ast.parse('x = 1')}

        instrumented_dir = _write_instrumented_sources(asts, tmp_path)

        assert (instrumented_dir / 'gremlin_bootstrap.py').exists()


def _written_entries(tmp_path: Path, relative_paths: list[str]) -> InstrumentedSources:
    """Instrument a trivial module at each relative path and return the sources.json entries by key."""
    asts = {str(tmp_path / relative): ast.parse('x = 1\n') for relative in relative_paths}
    result_dir = _write_instrumented_sources(asts, tmp_path)
    return _sources_json(result_dir)


@pytest.mark.medium
class DescribeWriteInstrumentedSourceDeepTreeFallback:
    """A tree too deep to pickle is shipped as source alone, never dropped and never fatal (#563)."""

    def it_omits_the_tree_when_pickling_hits_the_recursion_limit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pickle, 'dumps', _raise_recursion_error)

        entry = next(iter(_written_entries(tmp_path, ['mymod.py']).values()))

        assert 'tree' not in entry

    def it_keeps_the_source_when_pickling_hits_the_recursion_limit(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(pickle, 'dumps', _raise_recursion_error)

        entry = next(iter(_written_entries(tmp_path, ['mymod.py']).values()))

        assert 'x = 1' in entry['source']

    def it_still_writes_the_deep_file_after_the_fallback(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(pickle, 'dumps', _raise_recursion_error)

        entries = _written_entries(tmp_path, ['deep.py', 'other.py'])

        assert sorted(entry['origin'] for entry in entries.values()) == [
            str(tmp_path / 'deep.py'),
            str(tmp_path / 'other.py'),
        ]


@pytest.mark.medium
class DescribeWriteInstrumentedSourceKeys:
    """Entries are keyed by the file they came from; what the module is called is the import system's business."""

    @pytest.mark.parametrize(
        'relative_path',
        ['mymod.py', 'pkg/core.py', 'pkg/__init__.py', 'src/pkg/sub/__init__.py', '__init__.py'],
    )
    def it_keys_a_source_by_the_normalized_real_path_of_its_file(self, tmp_path: Path, relative_path: str) -> None:
        entries = _written_entries(tmp_path, [relative_path])

        assert list(entries) == [normalize_origin(str(tmp_path / relative_path))]

    def it_always_ships_the_unparsed_instrumented_source(self, tmp_path: Path) -> None:
        entries = _written_entries(tmp_path, ['mymod.py'])

        assert next(iter(entries.values()))['source'] == ast.unparse(_inject_gremlin_active(ast.parse('x = 1\n')))

    def it_records_no_module_name(self, tmp_path: Path) -> None:
        entries = _written_entries(tmp_path, ['pkg/__init__.py'])

        assert sorted(next(iter(entries.values()))) == ['file_names', 'identity', 'origin', 'source', 'tree']

    def it_ships_a_tree_that_compiles_under_the_origin_path(self, tmp_path: Path) -> None:
        module = _written_module(tmp_path, 'def f():\n    return 1\n')

        assert module.f.__code__.co_filename == str(tmp_path / 'mymod.py')

    def it_keeps_the_line_numbers_of_the_original_file(self, tmp_path: Path) -> None:
        padded = '# padding\n' * 30 + 'def f(x):\n    return x > 0\n'
        module = _written_module(tmp_path, padded)

        assert module.f.__code__.co_firstlineno == 31

    def it_records_the_device_and_inode_of_the_file(self, tmp_path: Path) -> None:
        tmp_path.joinpath('real_mod.py').write_text('x = 1\n')
        entries = _written_entries(tmp_path, ['real_mod.py'])

        assert next(iter(entries.values()))['identity'] == file_identity(str(tmp_path / 'real_mod.py'))

    def it_records_no_identity_for_a_file_that_is_not_on_disk(self, tmp_path: Path) -> None:
        entries = _written_entries(tmp_path, ['ghost_mod.py'])

        assert next(iter(entries.values()))['identity'] is None

    def it_lists_the_lowercased_file_name_the_file_may_be_imported_as(self, tmp_path: Path) -> None:
        entries = _written_entries(tmp_path, ['MixedCase.py'])

        assert next(iter(entries.values()))['file_names'] == ['mixedcase.py']

    def it_lists_the_file_names_of_the_dropped_spellings_of_a_file(self, tmp_path: Path) -> None:
        tree = ast.parse('x = 1\n')
        target = str(tmp_path / 'core.py')

        result_dir = _write_instrumented_sources({target: tree}, tmp_path, {target: [str(tmp_path / 'alias.py')]})
        entry = next(iter(json.loads((result_dir / 'sources.json').read_text()).values()))

        assert entry['file_names'] == ['alias.py', 'core.py']

    def it_keeps_every_file_even_when_the_import_system_would_serve_only_one_of_a_shared_name(
        self, tmp_path: Path
    ) -> None:
        entries = _written_entries(tmp_path, ['pkg/__init__.py', 'pkg.py'])

        assert sorted(entry['origin'] for entry in entries.values()) == sorted(
            [str(tmp_path / 'pkg' / '__init__.py'), str(tmp_path / 'pkg.py')]
        )

    def it_resolves_a_relative_path_against_the_rootdir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        elsewhere = tmp_path / 'elsewhere'
        elsewhere.mkdir()
        monkeypatch.chdir(elsewhere)

        result_dir = _write_instrumented_sources({'mymod.py': ast.parse('x = 1\n')}, tmp_path)

        assert list(json.loads((result_dir / 'sources.json').read_text())) == [
            normalize_origin(str(tmp_path / 'mymod.py'))
        ]


@pytest.mark.medium
class DescribeAddSourceFileKeepsParsableFiles:
    """A file that parses is a target, as on main; whether it compiles is the importing subprocess's business."""

    @pytest.mark.parametrize(
        'source',
        ['return 1 > 0\n', 'break\n', 'nonlocal x\n', 'await x\n'],
        ids=['return-outside-function', 'break-outside-loop', 'nonlocal-at-module-level', 'await-outside-async'],
    )
    def it_keeps_a_file_that_parses_but_does_not_compile(self, tmp_path: Path, source: str) -> None:
        path = tmp_path / 'template.py'
        path.write_text(source)
        source_files: dict[str, str] = {}

        _add_source_file(path, source_files)

        assert list(source_files) == [str(path)]


@pytest.mark.medium
class DescribeSpawnHookIsWritten:
    """The instrumented directory carries the sitecustomize hook that spawn children load (#604)."""

    def it_writes_the_hook_in_a_directory_of_its_own(self, tmp_path: Path) -> None:
        result_dir = _write_instrumented_sources({str(tmp_path / 'mymod.py'): ast.parse('x = 1')}, tmp_path)

        assert (result_dir / SPAWN_HOOK_DIRNAME / 'sitecustomize.py').is_file()


@pytest.mark.medium
class DescribeImportingAShippedTree:
    """The loader runs the shipped tree, and the shipped source when the tree is unusable."""

    def it_falls_back_to_the_shipped_source_for_a_corrupt_compressed_payload(self, tmp_path: Path) -> None:
        entry = _shipped_entry(tmp_path, 'x = 1\n')
        entry['tree'] = base64.b64encode(b'\x78\x9cnot a zlib stream').decode('ascii')

        module = _import_shipped(entry, source='y = 2\n')

        assert (vars(module).get('x'), module.y) == (None, 2)


@pytest.mark.small
class DescribeInjectedHeaderLocations:
    """The injected header never carries a line number that a real statement of the file also carries (#614)."""

    SOURCE = '\n\n\nx = 1\n'

    def it_places_every_header_statement_on_the_line_of_the_first_real_statement(self) -> None:
        header = _injected_body(self.SOURCE)[:3]

        assert [statement.lineno for statement in header] == [4, 4, 4]

    def it_places_header_expressions_on_the_line_of_the_first_real_statement(self) -> None:
        header = _injected_body(self.SOURCE)[:3]

        expression_spans = {
            (node.lineno, node.end_lineno)
            for statement in header
            for node in ast.walk(statement)
            if isinstance(node, ast.expr)
        }

        assert expression_spans == {(4, 4)}

    def it_keeps_the_real_statement_on_its_own_line(self) -> None:
        assert _injected_body(self.SOURCE)[3].lineno == 4

    def it_places_the_header_after_the_docstring_on_the_line_of_the_next_statement(self) -> None:
        header = _injected_body('"""Doc."""\n\n\ny = 2\n')[1:4]

        assert [statement.lineno for statement in header] == [4, 4, 4]

    def it_places_the_header_after_the_docstring_when_nothing_follows_it(self) -> None:
        header = _injected_body('"""\nPackage summary.\n"""\n')[1:4]

        assert [statement.lineno for statement in header] == [4, 4, 4]

    def it_places_the_header_after_future_imports_when_nothing_follows_them(self) -> None:
        header = _injected_body('from __future__ import annotations\n\n')[1:4]

        assert [statement.lineno for statement in header] == [2, 2, 2]

    def it_places_the_header_of_an_empty_module_on_line_one(self) -> None:
        tree = _inject_gremlin_active(ast.parse(''))

        assert [statement.lineno for statement in tree.body] == [1, 1, 1]

    def it_gives_every_header_node_empty_column_spans(self) -> None:
        header = _injected_body(self.SOURCE)[:3]

        column_spans = {
            (node.col_offset, node.end_col_offset)
            for statement in header
            for node in ast.walk(statement)
            if isinstance(node, (ast.stmt, ast.expr))
        }

        assert column_spans == {(0, 0)}

    def it_keeps_a_header_only_module_compilable(self) -> None:
        tree = _inject_gremlin_active(ast.parse(''))

        assert isinstance(compile(tree, 'empty.py', 'exec'), types.CodeType)


def _raise_from_environ_get(*_args: object) -> str:
    msg = 'environ.get failed'
    raise RuntimeError(msg)


def _failing_header_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str
) -> traceback.TracebackException:
    """Run ``source`` through the injected header with ``os.environ.get`` raising; return the traceback."""
    target = tmp_path / 'target.py'
    target.write_text(source)
    code = compile(_inject_gremlin_active(ast.parse(source)), str(target), 'exec')
    monkeypatch.setattr(os.environ, 'get', _raise_from_environ_get)
    with pytest.raises(RuntimeError) as raised:
        exec(code, {'__name__': 'target'})  # noqa: S102
    return traceback.TracebackException.from_exception(raised.value)


def _module_frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, source: str) -> traceback.FrameSummary:
    shown = _failing_header_traceback(tmp_path, monkeypatch, source)
    return next(frame for frame in shown.stack if frame.filename == str(tmp_path / 'target.py'))


@pytest.mark.medium
class DescribeInjectedHeaderTraceback:
    """When ``os.environ.get`` raises inside the header, the rendered traceback does not mislead (#614)."""

    ALIAS_SOURCE = 'import collections.abc as an_alias_long_enough_to_reach_the_header_columns\n'

    def it_does_not_underline_part_of_the_first_real_statement(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        frame = _module_frame(tmp_path, monkeypatch, self.ALIAS_SOURCE)

        assert (frame.colno, frame.end_colno) in {(None, None), (0, 0)}

    def it_renders_the_frame_without_caret_markers(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        shown = _failing_header_traceback(tmp_path, monkeypatch, self.ALIAS_SOURCE)

        rendered = ''.join(shown.format())
        module_frame_text = rendered.split(f'File "{tmp_path / "target.py"}"')[1].split('File "')[0]

        assert '^' not in module_frame_text

    def it_does_not_point_the_traceback_into_the_docstring(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        frame = _module_frame(tmp_path, monkeypatch, '"""\nPackage summary.\n"""\n')

        assert frame.line != 'Package summary.'

    def it_does_not_point_the_traceback_at_the_real_leading_lines(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        frame = _module_frame(tmp_path, monkeypatch, 'first = 1\nsecond = 2\nthird = 3\nfourth = 4\n')

        assert frame.lineno == 1
