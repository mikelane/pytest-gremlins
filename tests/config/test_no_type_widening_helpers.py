"""Guard against identity helpers that widen a value to ``object`` so a cast slips past the type checker.

A function such as ``def widen(value: object) -> object: return value`` changes nothing at run time. Its only
effect is to hide a value's real type from ty, so a later ``cast`` to an unrelated type no longer raises
``disjoint-cast``. That diagnostic would otherwise need a ``ty: ignore``, which the suppression scanner counts
(see ``test_typing_suppressions.py``). A widening helper is a suppression the baseline cannot see.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from .test_typing_suppressions import (
    SCANNED_DIRECTORIES,
    scanned_files,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _is_object(annotation: ast.expr | None) -> bool:
    return isinstance(annotation, ast.Name) and annotation.id == 'object'


def _statements_without_docstring(node: ast.FunctionDef) -> list[ast.stmt]:
    return [
        statement
        for statement in node.body
        if not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Constant))
    ]


def _is_static(node: ast.FunctionDef) -> bool:
    return any(isinstance(decorator, ast.Name) and decorator.id == 'staticmethod' for decorator in node.decorator_list)


def _is_widening_identity(node: ast.FunctionDef, *, is_method: bool = False) -> bool:
    parameters = [*node.args.posonlyargs, *node.args.args]
    if is_method and not _is_static(node) and parameters:
        parameters = parameters[1:]
    body = _statements_without_docstring(node)
    return (
        len(parameters) == 1
        and _is_object(parameters[0].annotation)
        and _is_object(node.returns)
        and len(body) == 1
        and isinstance(body[0], ast.Return)
        and isinstance(body[0].value, ast.Name)
        and body[0].value.id == parameters[0].arg
    )


def _widening_helpers(directory: str, root: Path = REPO_ROOT) -> list[str]:
    found: list[str] = []
    for path in scanned_files(directory, root):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        methods = {
            id(member)
            for owner in ast.walk(tree)
            if isinstance(owner, ast.ClassDef)
            for member in owner.body
            if isinstance(member, ast.FunctionDef)
        }
        found.extend(
            f'{path.relative_to(root).as_posix()}:{node.lineno} {node.name}'
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and _is_widening_identity(node, is_method=id(node) in methods)
        )
    return found


@pytest.mark.small
class DescribeWideningIdentityHelpers:
    def it_detects_a_helper_that_returns_its_object_argument_unchanged(self) -> None:
        source = 'def widen(value: object) -> object:\n    """Doc."""\n    return value\n'
        function = ast.parse(source).body[0]
        assert isinstance(function, ast.FunctionDef)

        assert _is_widening_identity(function) is True

    def it_ignores_a_helper_that_checks_its_argument_before_returning_it(self) -> None:
        source = 'def text(value: object) -> str:\n    assert isinstance(value, str)\n    return value\n'
        function = ast.parse(source).body[0]
        assert isinstance(function, ast.FunctionDef)

        assert _is_widening_identity(function) is False

    def it_detects_a_helper_whose_object_parameter_is_positional_only(self) -> None:
        function = ast.parse('def widen(value: object, /) -> object:\n    return value\n').body[0]
        assert isinstance(function, ast.FunctionDef)

        assert _is_widening_identity(function) is True

    @pytest.mark.parametrize('receiver', ['self', 'cls'])
    def it_detects_a_method_that_returns_its_object_argument_unchanged(self, receiver: str) -> None:
        source = f'class Holder:\n    def widen({receiver}, value: object) -> object:\n        return value\n'
        method = ast.parse(source).body[0]
        assert isinstance(method, ast.ClassDef)
        function = method.body[0]
        assert isinstance(function, ast.FunctionDef)

        assert _is_widening_identity(function, is_method=True) is True

    def it_detects_a_static_method_whose_object_parameter_is_named_like_a_receiver(self) -> None:
        source = 'class Holder:\n    @staticmethod\n    def widen(self: object) -> object:\n        return self\n'
        method = ast.parse(source).body[0]
        assert isinstance(method, ast.ClassDef)
        function = method.body[0]
        assert isinstance(function, ast.FunctionDef)

        assert _is_widening_identity(function, is_method=True) is True

    def it_ignores_an_object_returning_helper_that_checks_its_argument_first(self) -> None:
        source = 'def check(value: object) -> object:\n    assert value is not None\n    return value\n'
        function = ast.parse(source).body[0]
        assert isinstance(function, ast.FunctionDef)

        assert _is_widening_identity(function) is False

    @pytest.mark.parametrize('name', ['self', 'cls'])
    def it_detects_a_module_level_helper_whose_object_parameter_is_named_like_a_receiver(self, name: str) -> None:
        function = ast.parse(f'def widen({name}: object) -> object:\n    return {name}\n').body[0]
        assert isinstance(function, ast.FunctionDef)

        assert _is_widening_identity(function) is True


@pytest.mark.medium
class DescribeWideningHelperScanScope:
    WIDENING = 'def widen(value: object) -> object:\n    return value\n'

    def it_finds_a_widening_helper_in_a_top_level_file_under_a_top_level_key(self, tmp_path: Path) -> None:
        (tmp_path / 'pkg').mkdir()
        (tmp_path / 'pkg' / 'mod.py').write_text(self.WIDENING, encoding='utf-8')

        assert _widening_helpers('pkg/*.py', tmp_path) == ['pkg/mod.py:1 widen']

    def it_skips_nested_files_under_a_top_level_key(self, tmp_path: Path) -> None:
        (tmp_path / 'pkg' / 'sub').mkdir(parents=True)
        (tmp_path / 'pkg' / 'sub' / 'mod.py').write_text(self.WIDENING, encoding='utf-8')

        assert _widening_helpers('pkg/*.py', tmp_path) == []


@pytest.mark.medium
class DescribeWideningIdentityHelpersInTheRepository:
    @pytest.mark.parametrize('directory', SCANNED_DIRECTORIES)
    def it_finds_no_widening_identity_helper_in_a_typed_directory(self, directory: str) -> None:
        assert _widening_helpers(directory) == []
