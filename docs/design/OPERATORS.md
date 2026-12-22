# Gremlin Operators Design Document

> "Each gremlin is a small act of mischief in your code."
>
> **Status note (2026-12-20, v1.17.0).** This is a design record, and it describes more than shipped. Only the five
> operators in `operators/defaults.py` exist: `comparison`, `arithmetic`, `boolean`, `boundary` and `return`.
> The Tier 2 and Tier 3 operators, the ordering strategies and the equivalent-mutant filter below were designed and
> never built; each is marked "Not implemented" where it appears. Passing an unknown name, such as
> `operators = ["string"]`, logs "Unknown operator ... ignoring". For what the operators do today, read the
> [operators guide](../guide/operators.md).

## Overview

Gremlin operators define **what mutations** pytest-gremlins can inject into code. Each operator
identifies specific AST patterns and generates mutated variants.

The architecture prioritizes:

1. **Extensibility** - Trivial to add new operators later
2. **Configurability** - Users enable/disable operators via config
3. **Third-party support** - External packages can register operators

---

## Architecture

### The Operator Protocol

This is a sketch of the interface. The real `GremlinOperator` in `operators/protocol.py` is a
`@runtime_checkable` Protocol with no abstract methods and no default `description`. An operator may also define
an optional `get_description(original, mutated)`. For a custom operator, the report text for each gremlin is that
method's result, else the operator's `description`, else `<name> mutation`
(see [Extensibility](../guide/extensibility.md)).

```python
from abc import abstractmethod
from ast import AST
from typing import Protocol

class GremlinOperator(Protocol):
    """Interface for all mutation operators."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique identifier for this operator (e.g., 'comparison', 'arithmetic')."""
        ...

    @property
    def description(self) -> str:
        """Human-readable description for reports."""
        return self.name

    @abstractmethod
    def can_mutate(self, node: AST) -> bool:
        """Return True if this operator can mutate the given AST node."""
        ...

    @abstractmethod
    def mutate(self, node: AST) -> list[AST]:
        """Return all mutated variants of this node.

        Each returned AST node represents one gremlin.
        """
        ...
```

### The Registry

The registry is an instance. `get_default_registry()` returns the one a run reads. The five built-in operators are
registered from `DEFAULT_OPERATORS` in `operators/defaults.py`; the `@OperatorRegistry.register("name")` lines in the
operator sketches below show the idea and are not the real registration.

```python
class OperatorRegistry:
    """Central registry for gremlin operators."""

    def register(self, operator_class: type[GremlinOperator], name: str | None = None) -> None: ...
    def register_decorator(self, name: str | None = None) -> Callable: ...
    def get(self, name: str) -> GremlinOperator: ...
    def get_class(self, name: str) -> type[GremlinOperator]: ...
    def get_all(self, enabled: list[str] | None = None) -> list[GremlinOperator]: ...
    def available(self) -> list[str]: ...
```

### Entry Points for Third-Party Operators

External packages register operators through the `pytest_gremlins.operators` entry-point group. The entry
point loads a callable that receives an `OperatorRegistry`:

```toml
# In third-party package's pyproject.toml
[project.entry-points."pytest_gremlins.operators"]
django = "pytest_gremlins_django:register"
```

```python
# In pytest_gremlins_django/__init__.py
from pytest_gremlins.operators import OperatorRegistry


def register(registry: OperatorRegistry) -> None:
    """Called by pytest-gremlins to register our operators."""
    from .operators import DjangoModelOperator, DjangoQuerySetOperator

    registry.register(DjangoQuerySetOperator, name="django-queryset")
    registry.register(DjangoModelOperator, name="django-model")
```

With `--gremlins`, `pytest_configure` calls `load_entry_point_operators` (in
`pytest_gremlins.operators.entry_points`) just before it reads operators from the default registry. Each
callable gets a scratch registry that is merged only if the callable succeeds. A name that is already
registered is never replaced. See the [extensibility guide](../guide/extensibility.md#method-3-entry-points).

---

## Configuration

Users configure operators in `pyproject.toml`:

```toml
[tool.pytest-gremlins]
# Explicit list of operators to use. The order sets the sequence of gremlin ids; it is not a priority.
operators = [
    "comparison",
    "boundary",
    "arithmetic",
    "boolean",
]
```

The same list is available on the command line as `--gremlin-operators`.

Not implemented: `exclude_operators` and per-operator configuration such as
`[tool.pytest-gremlins.operators.comparison] skip_mutations`.

---

## V1 Operators

### Tier 1: High-Value (Ship First)

These five shipped. They catch real bugs with low noise. The class sketches show intent; for exactly what each
operator emits, see the [operators guide](../guide/operators.md):

#### 1. Comparison Operator (`comparison`)

```python
@OperatorRegistry.register("comparison")
class ComparisonOperator(GremlinOperator):
    """Mutate comparison operators."""

    name = "comparison"
    description = "Swap comparison operators (<, <=, >, >=, ==, !=)"

    MUTATIONS = {
        ast.Lt:    [ast.LtE, ast.Gt],      # < → <=, >
        ast.LtE:   [ast.Lt, ast.Gt],       # <= → <, >
        ast.Gt:    [ast.GtE, ast.Lt],      # > → >=, <
        ast.GtE:   [ast.Gt, ast.Lt],       # >= → >, <
        ast.Eq:    [ast.NotEq],            # == → !=
        ast.NotEq: [ast.Eq],               # != → ==
    }
```

**Why high-value:** Boundary bugs are common and dangerous. Off-by-one errors kill.

#### 2. Boundary Operator (`boundary`)

```python
@OperatorRegistry.register("boundary")
class BoundaryOperator(GremlinOperator):
    """Mutate boundary conditions in comparisons."""

    name = "boundary"
    description = "Shift boundary values by ±1"
```

Targets patterns like:

```python
if x >= 18:      # → if x >= 19:, if x >= 17:
if len(s) > 0:   # → if len(s) > 1:, if len(s) > -1:
```

**Why high-value:** Catches the classic "should this be >= or >?" bugs.

#### 3. Boolean Operator (`boolean`)

```python
@OperatorRegistry.register("boolean")
class BooleanOperator(GremlinOperator):
    """Mutate boolean operators and values."""

    name = "boolean"
    description = "Swap and/or, negate conditions, flip True/False"

    # and ↔ or
    # not x → x
    # True ↔ False
    # (No `if cond:` → `if not cond:` negation exists.)
```

**Why high-value:** Logic bugs from wrong boolean operators are common.

#### 4. Arithmetic Operator (`arithmetic`)

```python
@OperatorRegistry.register("arithmetic")
class ArithmeticOperator(GremlinOperator):
    """Mutate arithmetic operators."""

    name = "arithmetic"
    description = "Swap arithmetic operators (+, -, *, /, //, %, **)"

    MUTATIONS = {
        ast.Add:      [ast.Sub],           # + → -
        ast.Sub:      [ast.Add],           # - → +
        ast.Mult:     [ast.Div],           # * → /
        ast.Div:      [ast.Mult],          # / → *
        ast.FloorDiv: [ast.Div],           # // → /
        ast.Mod:      [ast.FloorDiv],      # % → //
        ast.Pow:      [ast.Mult],          # ** → *
    }
```

**Why high-value:** Wrong arithmetic operator = wrong results.

#### 5. Return Value Operator (`return`)

```python
@OperatorRegistry.register("return")
class ReturnOperator(GremlinOperator):
    """Mutate return statements."""

    name = "return"
    description = "Replace return values with None, or flip a boolean constant"

    # return x → return None
    # return True → return False   (and False → True)
    # Not implemented: return [] → return [None], return x → return -x
```

**Why high-value:** Tests should verify return values, not just that code runs.

### Tier 2: Medium-Value (Ship Second)

**Not implemented.** The three operators in this tier were designed and never built.

#### 6. Assignment Operator (`assignment`)

```python
@OperatorRegistry.register("assignment")
class AssignmentOperator(GremlinOperator):
    """Mutate augmented assignment operators."""

    name = "assignment"
    description = "Swap augmented assignments (+=, -=, *=, etc.)"

    # += ↔ -=
    # *= ↔ /=
```

#### 7. Unary Operator (`unary`)

```python
@OperatorRegistry.register("unary")
class UnaryOperator(GremlinOperator):
    """Mutate unary operators."""

    name = "unary"
    description = "Remove or swap unary operators (+x, -x, ~x, not x)"

    # -x → x, +x
    # +x → x, -x
    # ~x → x
```

#### 8. Exception Operator (`exception`)

```python
@OperatorRegistry.register("exception")
class ExceptionOperator(GremlinOperator):
    """Mutate exception handling."""

    name = "exception"
    description = "Modify exception types and handling"

    # except ValueError: → except TypeError:
    # except (A, B): → except A:
    # raise X → raise Y
```

### Tier 3: Lower-Value / Higher-Noise (Optional)

**Not implemented.** The three operators in this tier were designed and never built.

#### 9. Statement Deletion (`statement`)

```python
@OperatorRegistry.register("statement")
class StatementDeletionOperator(GremlinOperator):
    """Delete entire statements."""

    name = "statement"
    description = "Remove statements to test coverage"

    # logging.info(...) → (deleted)
    # x = calculate() → (deleted)
```

**Trade-off:** High noise on logging/debug code, but catches dead code.

#### 10. String Operator (`string`)

```python
@OperatorRegistry.register("string")
class StringOperator(GremlinOperator):
    """Mutate string literals."""

    name = "string"
    description = "Modify string literals"

    # "hello" → ""
    # "hello" → "gremlin"
    # f"Hello {name}" → f"Hello {name}!"
```

**Trade-off:** Often produces equivalent mutants (strings used for display only).

#### 11. Container Operator (`container`)

```python
@OperatorRegistry.register("container")
class ContainerOperator(GremlinOperator):
    """Mutate container literals."""

    name = "container"
    description = "Modify list, dict, set literals"

    # [] → [None]
    # {} → {"gremlin": None}
    # [1, 2, 3] → [1, 2]
```

### Future / Python-Specific (Post-V1)

These require more design work:

- **Match Statement Operator** - Mutate `match`/`case` patterns
- **Comprehension Operator** - Mutate filters and expressions in comprehensions
- **Decorator Operator** - Remove or modify decorators
- **Async Operator** - `await` → remove, `async for` → `for`
- **Type Hint Operator** - For runtime-checked types (Pydantic, etc.)

---

## Operator Priority and Ordering

**Status:** there is no priority system and no ordering strategy.

The default registry holds the five operators in this order: `comparison`, `arithmetic`, `boolean`, `boundary`,
`return` (`operators/defaults.py`). The order only decides how gremlin ids are numbered within a file, and
`--gremlin-operators` or `operators = [...]` can pick a different sequence (the cache key records the sequence).

The original design listed eleven operators by priority and proposed pluggable ordering strategies
(`OrderingStrategy`, `PriorityOrdering`, `CoverageOrdering`, `HistoryOrdering`, `RandomOrdering`). None exists. The only
ordering in the plugin is test selection by specificity (`coverage/prioritized_selector.py`), which puts the tests
that cover fewer lines first.

---

## Equivalent Mutant Detection

**Not implemented.** `EquivalentMutantFilter` and `EQUIVALENT_PATTERNS` were designed and never built. The plugin
does not detect equivalent mutants. The only mechanisms are the ones below, both under your control.

### Compile-Time Detection (planned)

```python
class EquivalentMutantFilter:
    """Filter out obviously equivalent mutants."""

    def is_equivalent(self, original: AST, mutated: AST) -> bool:
        # Compile both, compare bytecode
        original_code = compile(original, "<gremlin>", "exec")
        mutated_code = compile(mutated, "<gremlin>", "exec")
        return original_code.co_code == mutated_code.co_code
```

### Pattern-Based Suppression (planned)

Known equivalent patterns:

```python
EQUIVALENT_PATTERNS = [
    # x + 0 → x - 0 (equivalent)
    # x * 1 → x / 1 (equivalent)
    # not not x → x (equivalent)
]
```

### User Suppression (implemented)

Whole files are excluded with the `exclude` glob list; a single line is pardoned with an inline
pragma:

```toml
[tool.pytest-gremlins]
exclude = [
    "**/migrations/*",     # Don't mutate Django migrations
]
```

```python
logger.info('started')  # gremlin: pardon[out_of_scope] logging only
```

---

## Summary

### V1 Scope

Ship these 5 operators first:

1. `comparison` - Comparison operators
2. `boundary` - Boundary value shifts
3. `boolean` - Boolean logic
4. `arithmetic` - Arithmetic operators
5. `return` - Return values

### Architecture Guarantees

1. **Adding operators is easy** - Implement the protocol and register it with
   `register_decorator`, an entry point or a `conftest.py`
2. **Users control what runs** - Config enables/disables operators
3. **Third parties can extend** - Entry points for external packages
4. **Ordering is configurable** - *Not implemented.* You can choose the operator sequence, but there are no ordering strategies

### Open Questions

1. **Boundary operator scope** - Only numeric literals, or also `len()`, `range()`, etc.?
2. **Statement deletion heuristics** - How to avoid noise on logging/debug?
3. **f-string mutation** - How deep do we go? Just the template, or expressions too?
