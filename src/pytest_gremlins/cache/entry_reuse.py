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
from dataclasses import dataclass
import hashlib

from pytest_gremlins._typing_compat import override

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
        outside=_fingerprint(_BodyBlanker().visit(tree)),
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
    """Replace every function body with ``pass``; the function's own positions, and so its length, stay."""

    @override
    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        self.generic_visit(node)
        node.body = [ast.Pass()]
        return node

    @override
    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        self.generic_visit(node)
        node.body = [ast.Pass()]
        return node


def _fingerprint(node: ast.AST) -> str:
    return hashlib.sha256(ast.dump(node, include_attributes=True).encode()).hexdigest()
