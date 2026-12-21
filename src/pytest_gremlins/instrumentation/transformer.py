"""AST transformer for mutation switching.

This module provides the AST transformations needed to embed mutations
into Python source code with environment variable-controlled switching.
"""

from __future__ import annotations

import ast
import dataclasses
import hashlib
import logging
from pathlib import Path
from typing import TYPE_CHECKING

from pytest_gremlins._typing_compat import override
from pytest_gremlins.ast_copy import copy_ast

if TYPE_CHECKING:
    from collections.abc import Callable

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.instrumentation.pragma import parse_pardoned_lines
from pytest_gremlins.notices import TERMINAL_NOTICE
from pytest_gremlins.operators import (
    ArithmeticOperator,
    ComparisonOperator,
    GremlinOperator,
    OperatorRegistry,
)
from pytest_gremlins.operators.defaults import DEFAULT_OPERATORS

_comparison_operator = ComparisonOperator()

COMPARISON_MUTATIONS: dict[type[ast.cmpop], list[type[ast.cmpop]]] = ComparisonOperator.MUTATIONS

OP_TO_SYMBOL: dict[type[ast.cmpop], str] = ComparisonOperator.OP_TO_SYMBOL


def _create_default_registry() -> OperatorRegistry:
    """Create and populate the default operator registry with all built-in operators."""
    registry = OperatorRegistry()
    for operator_class, _name in DEFAULT_OPERATORS:
        registry.register(operator_class)
    return registry


_default_registry = _create_default_registry()


def get_default_registry() -> OperatorRegistry:
    """Get the default operator registry with all built-in operators registered.

    Returns:
        OperatorRegistry with comparison, arithmetic, boolean, boundary, and return operators.
    """
    return _default_registry


def create_gremlins_for_compare(
    node: ast.Compare,
    file_path: str,
    id_generator: Callable[[], str],
) -> list[Gremlin]:
    """Create gremlins for a comparison node.

    This is the shared logic for creating gremlins from comparison AST nodes.
    Used by both GremlinCollector and MutationSwitchingTransformer.

    Args:
        node: The comparison AST node.
        file_path: Path to the source file (for gremlin metadata).
        id_generator: Callable that returns the next gremlin ID.

    Returns:
        List of Gremlin objects for each possible mutation.
    """
    gremlins: list[Gremlin] = []
    mutations = generate_comparison_mutations(node)
    for mutated_node in mutations:
        original_op = _comparison_operator.get_symbol(node.ops[0])
        mutated_op = _comparison_operator.get_symbol(mutated_node.ops[0])
        gremlin = Gremlin(
            gremlin_id=id_generator(),
            file_path=file_path,
            line_number=node.lineno,
            original_node=node,
            mutated_node=mutated_node,
            operator_name='comparison',
            description=f'{original_op} to {mutated_op}',
        )
        gremlins.append(gremlin)
    return gremlins


def generate_comparison_mutations(node: ast.Compare) -> list[ast.Compare]:
    """Generate mutated variants of a comparison node.

    This function delegates to the ComparisonOperator for mutation generation.

    Args:
        node: A comparison AST node (e.g., x < 10).

    Returns:
        List of mutated comparison nodes, one for each possible mutation.
    """
    mutations = _comparison_operator.mutate(node)
    return [m for m in mutations if isinstance(m, ast.Compare)]


def create_gremlins_for_node(
    node: ast.expr | ast.stmt,
    operator: GremlinOperator,
    file_path: str,
    id_generator: Callable[[], str],
    description_original: ast.expr | ast.stmt | None = None,
) -> list[Gremlin]:
    """Create gremlins for any AST node using a specific operator.

    Args:
        node: The AST node to mutate.
        operator: The operator to use for mutation.
        file_path: Path to the source file (for gremlin metadata).
        id_generator: Callable that returns the next gremlin ID.
        description_original: The node to describe the mutation against, when it differs from ``node``
            (for example a copy taken before ``node`` was instrumented). Defaults to ``node``.

    Returns:
        List of Gremlin objects for each possible mutation.
    """
    if not operator.can_mutate(node):
        return []

    mutations = list(operator.mutate(node))
    gremlins: list[Gremlin] = []

    describe_against = node if description_original is None else description_original
    described_mutations = _mutations_to_describe(mutations, operator, description_original)

    for mutated_node, described_node in zip(mutations, described_mutations, strict=True):
        if not isinstance(mutated_node, (ast.expr, ast.stmt)):
            continue  # pragma: no cover
        description = _get_mutation_description(
            describe_against,
            described_node if isinstance(described_node, (ast.expr, ast.stmt)) else mutated_node,
            operator,
        )
        gremlin = Gremlin(
            gremlin_id=id_generator(),
            file_path=file_path,
            line_number=getattr(node, 'lineno', 0),
            original_node=node,
            mutated_node=mutated_node,
            operator_name=operator.name,
            description=description,
        )
        gremlins.append(gremlin)

    return gremlins


def _get_comparison_description(original: ast.Compare, mutated: ast.Compare) -> str:
    """Get description for comparison mutation."""
    original_op = _comparison_operator.get_symbol(original.ops[0])
    mutated_op = _comparison_operator.get_symbol(mutated.ops[0])
    return f'{original_op} to {mutated_op}'


def _get_arithmetic_description(original: ast.BinOp, mutated: ast.BinOp) -> str:
    """Get description for arithmetic mutation."""
    arithmetic_op = ArithmeticOperator()
    original_sym = arithmetic_op.get_symbol(original.op)
    mutated_sym = arithmetic_op.get_symbol(mutated.op)
    return f'{original_sym} to {mutated_sym}'


def _get_boolean_description(original: ast.expr | ast.stmt, mutated: ast.expr | ast.stmt) -> str | None:
    """Get description for boolean mutation."""
    if isinstance(original, ast.BoolOp) and isinstance(mutated, ast.BoolOp):
        orig = 'and' if isinstance(original.op, ast.And) else 'or'
        mut = 'and' if isinstance(mutated.op, ast.And) else 'or'
        return f'{orig} to {mut}'
    if isinstance(original, ast.UnaryOp) and isinstance(original.op, ast.Not):
        return 'not x to x'
    if isinstance(original, ast.Constant) and isinstance(mutated, ast.Constant):
        return f'{original.value!r} to {mutated.value!r}'
    return None  # pragma: no cover


def _get_return_description(original: ast.expr | ast.stmt, mutated: ast.expr | ast.stmt) -> str | None:
    """Get description for return mutation."""
    if isinstance(mutated, ast.Return) and mutated.value is None:
        return 'return value to None'
    if (
        isinstance(original, ast.Return)
        and isinstance(mutated, ast.Return)
        and isinstance(original.value, ast.Constant)
        and isinstance(mutated.value, ast.Constant)
    ):
        return f'return {original.value.value!r} to {mutated.value.value!r}'
    return None  # pragma: no cover


def _mutations_to_describe(
    mutations: list[ast.AST],
    operator: GremlinOperator,
    description_original: ast.expr | ast.stmt | None,
) -> list[ast.AST]:
    """Pick the mutated nodes to describe, so a description never shows instrumentation code.

    When ``description_original`` is a pristine copy, the operator mutates it again and the results are paired
    with ``mutations`` by index. A failure or a different count means no safe pairing, so ``mutations`` is used.
    """
    if description_original is None:
        return mutations
    try:
        pristine_mutations = list(operator.mutate(description_original))
    except Exception:
        return mutations
    return pristine_mutations if len(pristine_mutations) == len(mutations) else mutations


def _get_mutation_description(
    original: ast.expr | ast.stmt,
    mutated: ast.expr | ast.stmt,
    operator: GremlinOperator,
) -> str:
    """Generate a human-readable description of a mutation.

    Args:
        original: The original AST node.
        mutated: The mutated AST node.
        operator: The operator that created the mutation.

    Returns:
        A description string for the mutation.
    """
    if operator.name == 'comparison' and isinstance(original, ast.Compare) and isinstance(mutated, ast.Compare):
        return _get_comparison_description(original, mutated)

    if operator.name == 'arithmetic' and isinstance(original, ast.BinOp) and isinstance(mutated, ast.BinOp):
        return _get_arithmetic_description(original, mutated)

    if operator.name == 'boolean':
        desc = _get_boolean_description(original, mutated)
        if desc is not None:  # pragma: no branch
            return desc

    if operator.name == 'boundary' and isinstance(original, ast.Compare) and isinstance(mutated, ast.Compare):
        return 'boundary shift +/-1'

    if operator.name == 'return':
        desc = _get_return_description(original, mutated)
        if desc is not None:
            return desc

    return _get_custom_operator_description(original, mutated, operator)


def _get_custom_operator_description(
    original: ast.expr | ast.stmt,
    mutated: ast.expr | ast.stmt,
    operator: GremlinOperator,
) -> str:
    """Describe a mutation by ``get_description()``, else the operator's ``description``, else its name."""
    return (
        _get_description_text(original, mutated, operator)
        or _read_operator_description(operator)
        or f'{operator.name} mutation'
    )


def _get_description_text(
    original: ast.expr | ast.stmt,
    mutated: ast.expr | ast.stmt,
    operator: GremlinOperator,
) -> str | None:
    """Return the text from the operator's optional ``get_description()``, or None when it yields none."""
    try:
        describe = getattr(operator, 'get_description', None)
        if not callable(describe):
            return None
        return _non_blank_text_or_none(describe(original, mutated))
    except Exception:
        return None


def _read_operator_description(operator: GremlinOperator) -> str | None:
    """Return the operator's ``description`` when reading it works and it is non-blank text."""
    try:
        return _non_blank_str_or_none(operator.description)
    except Exception:
        return None


def _non_blank_str_or_none(candidate: object) -> str | None:
    """Return ``candidate`` when it is a string with visible text, else None."""
    return _non_blank_text_or_none(candidate) if isinstance(candidate, str) else None


def _non_blank_text_or_none(candidate: object) -> str | None:
    """Return ``candidate`` as text, or None when it is falsy or only whitespace."""
    if not candidate:
        return None
    text = str(candidate)
    return text if text.strip() else None


def gremlin_file_prefix(file_path: str) -> str:
    """Return the prefix every gremlin id of ``file_path`` starts with.

    Gremlin ids are ``{prefix}_g<NNN>``; the cache prunes stale rows by this prefix.

    Example:
        >>> gremlin_file_prefix('src/mod.py')[:4]
        'mod_'
    """
    stem = Path(file_path).stem
    path_hash = hashlib.md5(file_path.encode(), usedforsecurity=False).hexdigest()[:4]
    return f'{stem}_{path_hash}'


class GremlinCollector(ast.NodeVisitor):
    """Collects gremlins from comparison nodes in an AST."""

    def __init__(self, file_path: str) -> None:
        self.file_path = file_path
        self.gremlins: list[Gremlin] = []
        self._gremlin_counter = 0
        # Create a short unique prefix from file path to avoid ID collisions
        # when processing multiple files
        self._file_prefix = self._make_file_prefix(file_path)

    @staticmethod
    def _make_file_prefix(file_path: str) -> str:
        """Create a short unique prefix from file path.

        Uses the file stem (name without extension) combined with a short hash
        to ensure uniqueness even for files with the same name in different dirs.
        """
        return gremlin_file_prefix(file_path)

    def _next_gremlin_id(self) -> str:
        self._gremlin_counter += 1
        return f'{self._file_prefix}_g{self._gremlin_counter:03d}'

    @override
    def visit_Compare(self, node: ast.Compare) -> None:
        """Collect gremlins for comparison nodes."""
        gremlins = create_gremlins_for_compare(node, self.file_path, self._next_gremlin_id)
        self.gremlins.extend(gremlins)
        self.generic_visit(node)


def collect_gremlins(source: str, file_path: str) -> tuple[list[Gremlin], ast.Module]:
    """Collect gremlins from source code without modifying it.

    This function parses the source and identifies all potential mutation
    points, returning the gremlins found and the original (unmodified) AST.

    Note: This does NOT instrument the code. For instrumentation with
    mutation switching embedded, use transform_source() instead.

    Args:
        source: The Python source code to analyze.
        file_path: The path to the source file (for gremlin metadata).

    Returns:
        Tuple of (list of gremlins, original unmodified AST).
    """
    tree = ast.parse(source)
    collector = GremlinCollector(file_path)
    collector.visit(tree)
    return collector.gremlins, tree


def build_switching_expression(original: ast.expr, gremlins: list[Gremlin]) -> ast.IfExp:
    """Build an AST expression that switches between original and mutated code.

    Creates a nested IfExp (ternary expression) that checks __gremlin_active__
    and returns the appropriate expression based on which gremlin is active.

    The generated code is equivalent to:
        mutated1 if __gremlin_active__ == 'example_3b5e_g001' else (
            mutated2 if __gremlin_active__ == 'example_3b5e_g002' else (
                original
            )
        )

    Args:
        original: The original AST expression node.
        gremlins: List of gremlins that apply to this expression.

    Returns:
        An IfExp AST node implementing the switching logic.
    """
    return _wrap_in_switch(copy_ast(original), gremlins)


def _wrap_in_switch(original: ast.expr, gremlins: list[Gremlin]) -> ast.IfExp:
    """Wrap ``original`` itself, uncopied, as the final branch of the switching expression.

    Only safe when no gremlin refers to ``original`` or to a node inside it.
    """
    gremlin_active = ast.Name(id='__gremlin_active__', ctx=ast.Load())

    result: ast.expr = original

    for gremlin in reversed(gremlins):
        condition = ast.Compare(
            left=gremlin_active,
            ops=[ast.Eq()],
            comparators=[ast.Constant(value=gremlin.gremlin_id)],
        )
        mutated_expr = copy_ast(gremlin.mutated_node)
        if not isinstance(mutated_expr, ast.expr):
            msg = f'gremlin {gremlin.gremlin_id} mutates a statement, which an expression switch cannot hold'
            raise TypeError(msg)
        result = ast.IfExp(
            test=condition,
            body=mutated_expr,
            orelse=result,
        )

    if not isinstance(result, ast.IfExp):
        msg = 'a switching expression needs at least one gremlin'
        raise ValueError(msg)  # noqa: TRY004 - an empty list is a bad value, not a bad type
    return result


def build_switching_statement(
    original: ast.stmt,
    gremlins: list[Gremlin],
) -> ast.If:
    """Build an AST statement that switches between original and mutated statements.

    Creates a nested If statement that checks __gremlin_active__
    and executes the appropriate statement based on which gremlin is active.

    Args:
        original: The original AST statement node.
        gremlins: List of gremlins that apply to this statement.

    Returns:
        An If AST node implementing the switching logic.
    """
    gremlin_active = ast.Name(id='__gremlin_active__', ctx=ast.Load())

    result: ast.stmt = copy_ast(original)

    for gremlin in reversed(gremlins):
        condition = ast.Compare(
            left=gremlin_active,
            ops=[ast.Eq()],
            comparators=[ast.Constant(value=gremlin.gremlin_id)],
        )
        mutated_stmt = copy_ast(gremlin.mutated_node)
        if not isinstance(mutated_stmt, ast.stmt):
            msg = f'gremlin {gremlin.gremlin_id} mutates an expression, which a statement switch cannot hold'
            raise TypeError(msg)
        result = ast.If(
            test=condition,
            body=[mutated_stmt],
            orelse=[result],
        )

    if not isinstance(result, ast.If):
        msg = 'a switching statement needs at least one gremlin'
        raise ValueError(msg)  # noqa: TRY004 - an empty list is a bad value, not a bad type
    return result


class MutationSwitchingTransformer(ast.NodeTransformer):
    """AST transformer that replaces mutation points with switching expressions.

    This transformer walks the AST and replaces each mutation point (e.g.,
    comparison expression) with a switching expression that selects the
    appropriate mutation based on the __gremlin_active__ variable.
    """

    def __init__(
        self,
        file_path: str,
        operators: list[GremlinOperator] | None = None,
    ) -> None:
        self.file_path = file_path
        self.gremlins: list[Gremlin] = []
        self._gremlin_counter = 0
        self._operators = operators if operators is not None else get_default_registry().get_all()
        # Create a short unique prefix from file path to avoid ID collisions
        # when processing multiple files in parallel
        self._file_prefix = self._make_file_prefix(file_path)

    @staticmethod
    def _make_file_prefix(file_path: str) -> str:
        """Create a short unique prefix from file path.

        Uses the file stem (name without extension) combined with a short hash
        to ensure uniqueness even for files with the same name in different dirs.
        """
        return gremlin_file_prefix(file_path)

    def _next_gremlin_id(self) -> str:
        self._gremlin_counter += 1
        return f'{self._file_prefix}_g{self._gremlin_counter:03d}'

    def _create_gremlins_for_compare(self, node: ast.Compare) -> list[Gremlin]:
        """Create gremlins for a comparison node."""
        return create_gremlins_for_compare(node, self.file_path, self._next_gremlin_id)

    def _get_operators_for_node(self, node: ast.expr | ast.stmt) -> list[GremlinOperator]:
        """Get all operators that can mutate the given node."""
        return [op for op in self._operators if op.can_mutate(node)]

    def _create_gremlins_for_node(
        self,
        node: ast.expr | ast.stmt,
        operators: list[GremlinOperator] | None = None,
        description_original: ast.expr | ast.stmt | None = None,
    ) -> list[Gremlin]:
        """Create gremlins for any node using all applicable operators.

        Pass ``operators`` when the applicable operators are already known, to avoid asking each one again.
        Pass ``description_original`` to describe the mutations against a different node than the one mutated.
        """
        all_gremlins: list[Gremlin] = []
        for operator in self._get_operators_for_node(node) if operators is None else operators:
            gremlins = create_gremlins_for_node(
                node,
                operator,
                self.file_path,
                self._next_gremlin_id,
                description_original,
            )
            all_gremlins.extend(gremlins)
        return all_gremlins

    def _switch_expression_with_pristine_mutations(
        self,
        node: ast.expr,
        operators: list[GremlinOperator] | None = None,
    ) -> ast.expr:
        """Instrument ``node``'s operands, then switch ``node`` itself between its mutations.

        Only one gremlin is active at a time, so while a mutation of ``node`` is active none of the gremlins
        inside its operands are. The mutated variants are therefore built from the operands as they were
        before instrumentation; only the original branch keeps the nested switches. Building the variants
        from the instrumented operands instead would copy the whole subtree into every variant and make the
        tree grow exponentially with the depth of a chain such as ``x + x + x + ...``.
        """
        pristine = copy_ast(node)
        self.generic_visit(node)
        return self._switch_between_mutations_of(node, pristine, operators)

    def _switch_between_mutations_of(
        self,
        node: ast.expr,
        pristine: ast.expr,
        operators: list[GremlinOperator] | None = None,
    ) -> ast.expr:
        """Switch the already-instrumented ``node`` between the mutations of its ``pristine`` copy.

        Args:
            node: The node after its operands were instrumented.
            pristine: A copy of ``node`` taken before its operands were instrumented.
            operators: The operators that apply to ``node``, when already known.

        Returns:
            A switching expression over the mutations, or ``node`` itself when no operator mutates it.
        """
        gremlins = self._create_gremlins_for_node(pristine, operators)
        if not gremlins:
            return node

        self.gremlins.extend(gremlins)
        # Every gremlin was built from ``pristine``, so none refers into ``node`` and it needs no copy.
        # Copying it here would copy the nested switches once per level of a chain and make this cubic.
        return _wrap_in_switch(node, gremlins)

    @override
    def visit_Compare(self, node: ast.Compare) -> ast.expr:
        """Replace comparison nodes with mutation switching expressions."""
        return self._switch_expression_with_pristine_mutations(node)

    @override
    def visit_BinOp(self, node: ast.BinOp) -> ast.expr:
        """Replace binary operation nodes with mutation switching expressions.

        A chain such as ``x + x + ... + x`` nests one ``BinOp`` per term along ``left``. Visiting it recursively
        needs several frames per term and exhausts the recursion limit after a few hundred, so the chain is
        walked bottom-up instead. Pristine copies are taken top-down first, then each level is instrumented
        after the level below it, which keeps the order of the visits, and so the gremlin ids, unchanged.
        """
        chain = [node]
        while isinstance(chain[-1].left, ast.BinOp):
            chain.append(chain[-1].left)
        pristines = [copy_ast(level) for level in chain]

        bottom = chain.pop()
        self.generic_visit(bottom)
        switched = self._switch_between_mutations_of(bottom, pristines.pop())
        for level, pristine in zip(reversed(chain), reversed(pristines), strict=True):
            level.left = switched
            level.right = self.visit(level.right)
            switched = self._switch_between_mutations_of(level, pristine)
        return switched

    @override
    def visit_BoolOp(self, node: ast.BoolOp) -> ast.expr:
        """Replace boolean operation nodes with mutation switching expressions."""
        return self._switch_expression_with_pristine_mutations(node)

    @override
    def visit_UnaryOp(self, node: ast.UnaryOp) -> ast.expr:
        """Replace unary operation nodes (including 'not') with mutation switching."""
        return self._switch_expression_with_pristine_mutations(node)

    @override
    def visit_Call(self, node: ast.Call) -> ast.expr:
        """Offer call nodes to operators; skip the pristine copy when no operator matches."""
        operators = self._get_operators_for_node(node)
        if not operators:
            self.generic_visit(node)
            return node
        return self._switch_expression_with_pristine_mutations(node, operators)

    @override
    def visit_Constant(self, node: ast.Constant) -> ast.expr:
        """Replace boolean constants with mutation switching expressions."""
        gremlins = self._create_gremlins_for_node(node)
        if not gremlins:
            return node

        self.gremlins.extend(gremlins)
        return build_switching_expression(node, gremlins)

    @override
    def visit_Return(self, node: ast.Return) -> ast.stmt:
        """Replace return statements with mutation switching.

        Gremlins are decided from the instrumented statement, exactly as before, so their identity does not
        change; only their original node is swapped for a copy taken before instrumentation, so it shows the
        line as the user wrote it. Descriptions are likewise computed from that copy.
        """
        pristine = copy_ast(node)
        self.generic_visit(node)

        gremlins = [
            dataclasses.replace(gremlin, original_node=pristine)
            for gremlin in self._create_gremlins_for_node(node, description_original=pristine)
        ]
        if not gremlins:
            return node

        self.gremlins.extend(gremlins)
        return build_switching_statement(node, gremlins)


def transform_source(
    source: str,
    file_path: str,
    operators: list[GremlinOperator] | None = None,
) -> tuple[list[Gremlin], ast.Module]:
    """Transform source code by embedding mutation switching.

    This is the main entry point for instrumenting Python source code.
    It parses the source, identifies mutation points, and replaces them
    with switching expressions that can toggle between original and
    mutated behavior based on the ACTIVE_GREMLIN environment variable.

    Args:
        source: The Python source code to transform.
        file_path: The path to the source file (for gremlin metadata).
        operators: Optional list of operators to use. If None, uses all 5 default operators.

    Returns:
        Tuple of (list of gremlins, transformed AST with embedded switches).
    """
    tree = ast.parse(source)
    transformer = MutationSwitchingTransformer(file_path, operators=operators)
    new_tree = transformer.visit(tree)
    if not isinstance(new_tree, ast.Module):  # pragma: no cover
        raise TypeError(f'Expected ast.Module, got {type(new_tree).__name__}')

    pardoned_lines = parse_pardoned_lines(source, file_path=file_path)
    gremlins_by_line: dict[int, list[int]] = {}
    for i, g in enumerate(transformer.gremlins):
        gremlins_by_line.setdefault(g.line_number, []).append(i)

    _logger = logging.getLogger(__name__)
    for line_number in pardoned_lines:
        if line_number not in gremlins_by_line:
            _logger.warning(
                'Dead gremlin pragma at line %d of %s: no gremlins on that line',
                line_number,
                file_path,
                extra=TERMINAL_NOTICE,
            )

    resolved_gremlins: list[Gremlin] = []
    for gremlin in transformer.gremlins:
        if gremlin.line_number in pardoned_lines:
            reason_code, justification = pardoned_lines[gremlin.line_number]
            resolved_gremlins.append(
                dataclasses.replace(
                    gremlin,
                    pardoned=True,
                    pardon_reason=f'{reason_code}: {justification}',
                )
            )
        else:
            resolved_gremlins.append(gremlin)

    return resolved_gremlins, new_tree
