# Extensibility Guide

This guide explains how to extend pytest-gremlins with custom mutation operators for domain-specific testing needs.

## Why Create Custom Operators?

The built-in operators cover common mutation patterns, but your domain may have specific patterns worth testing:

- **Django ORM**: Mutate `filter()` to `exclude()`, swap `select_related()` with `prefetch_related()`
- **Financial calculations**: Flip rounding modes, swap floor/ceil operations
- **API clients**: Swap HTTP methods, alter timeout values
- **Data validation**: Remove required field checks, alter regex patterns

Custom operators let you catch bugs specific to your codebase that generic operators miss.
A custom operator can mutate seven kinds of node (comparisons, binary and boolean operations,
unary operations, literals, calls and `return` statements). See
[Which Nodes an Operator Is Offered](#which-nodes-an-operator-is-offered).

## Prerequisites

This guide assumes familiarity with:

- Python's `ast` module (Abstract Syntax Trees)
- Basic understanding of how pytest-gremlins works (see [Getting Started](getting-started.md))

If you're new to Python's AST, the [official ast module documentation](https://docs.python.org/3/library/ast.html)
and the [Green Tree Snakes tutorial](https://greentreesnakes.readthedocs.io/) are excellent resources.

## The GremlinOperator Protocol

All operators must implement the `GremlinOperator` protocol:

```python
from typing import Protocol
import ast

class GremlinOperator(Protocol):
    """Protocol for all mutation operators."""

    @property
    def name(self) -> str:
        """Unique identifier for this operator (e.g., 'comparison')."""
        ...

    @property
    def description(self) -> str:
        """Human-readable description for reports."""
        ...

    def can_mutate(self, node: ast.AST) -> bool:
        """Return True if this operator can mutate the given AST node."""
        ...

    def mutate(self, node: ast.AST) -> list[ast.AST]:
        """Return all mutated variants of this node."""
        ...
```

### Method Details

| Method         | Purpose                                                                         |
| -------------- | ------------------------------------------------------------------------------- |
| `name`         | Unique string identifier used in configuration and reports                      |
| `description`  | Report text for each gremlin when `get_description()` gives none (see the `get_description` row). Not read by `--help` |
| `can_mutate()` | Fast check - called for every node of an offered type (see below), return `True` only for nodes you handle |
| `mutate()`     | Generate mutation variants - called only when `can_mutate()` returns `True`     |
| `get_description(original, mutated)` | Optional - returns the text shown for each gremlin in reports. Without it, or if it raises, or if reading it raises, or returns `None` or an empty or whitespace-only string, a custom gremlin reads the operator's `description` instead. If `description` is also missing, not a string, empty or whitespace-only, or reading it raises, the gremlin reads `<name> mutation` |

### Which Nodes an Operator Is Offered

pytest-gremlins doesn't pass every AST node to your operator. The instrumentation step calls
`can_mutate()` only for these seven node types:

| Node type | Python code it covers |
|-----------|-----------------------|
| `ast.Compare` | Comparisons: `a < b`, `x == y`, `k in d` |
| `ast.BinOp` | Binary operations: `a + b`, `a * b` |
| `ast.BoolOp` | `and` / `or` |
| `ast.UnaryOp` | `not x`, `-x` |
| `ast.Constant` | Literals: `'text'`, `42`, `True` |
| `ast.Call` | Function and method calls: `f(x)`, `qs.filter(a=1)` |
| `ast.Return` | `return` statements |

A call is offered as one `ast.Call` node, so an operator that targets `qs.filter(a=1)` matches the
`ast.Call`, then reads `node.func` for the method name. An operator that matches any other node type,
such as `ast.Attribute` or `ast.Subscript`, never produces a gremlin. Its `can_mutate()` is never
called for those nodes, and a run reports no gremlins for it.

For the six expression types, `mutate()` must return expression nodes. For `ast.Return`, it
must return `ast.Return` statements.

Keep `mutate()` free of side effects such as counters or logging. It is called once for an expression node, but
twice for an `ast.Return` node: once on the statement to build the gremlins, and once on an unmodified copy of it to
build the report descriptions. If the second call raises or returns a different number of nodes, the descriptions
come from the first call's nodes instead.

## Creating Your First Operator

Let's create a simple operator that flips string literals to empty strings - useful for catching untested display logic.

### Step 1: Create the Operator Class

```python
"""String empty mutation operator."""

from __future__ import annotations

import ast
import copy


class StringEmptyOperator:
    """Mutate non-empty string literals to empty strings.

    This operator targets string literals and replaces them with empty
    strings to verify that string values are actually being tested.

    Mutations:
        - "hello" -> ""
        - 'world' -> ''
    """

    @property
    def name(self) -> str:
        """Return unique identifier for this operator."""
        return 'string-empty'

    @property
    def description(self) -> str:
        """Return human-readable description for reports."""
        return 'Replace non-empty string literals with empty strings'

    def get_description(self, original: ast.AST, mutated: ast.AST) -> str:
        """Return the text reports show for each gremlin this operator creates."""
        return f'{original.value!r} to {mutated.value!r}'

    def can_mutate(self, node: ast.AST) -> bool:
        """Return True if this is a non-empty string constant.

        Args:
            node: The AST node to check.

        Returns:
            True if this is a Constant node with a non-empty string value.
        """
        if not isinstance(node, ast.Constant):
            return False

        # Only mutate non-empty strings
        return isinstance(node.value, str) and len(node.value) > 0

    def mutate(self, node: ast.AST) -> list[ast.AST]:
        """Return a mutation that replaces the string with an empty string.

        Args:
            node: The AST node to mutate.

        Returns:
            List containing one mutated AST node with an empty string.
        """
        if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
            return []

        # Create a deep copy and replace the value
        mutated = copy.deepcopy(node)
        mutated.value = ''
        return [mutated]
```

### Step 2: Understand the AST

To write effective operators, you need to understand how Python code maps to AST nodes. Use `ast.dump()` to explore:

```python
import ast

code = '"hello world"'
tree = ast.parse(code, mode='eval')
print(ast.dump(tree, indent=2))
```

Output:

```text
Expression(
  body=Constant(value='hello world'))
```

This shows that string literals are `ast.Constant` nodes with a `value` attribute.

### Step 3: Test Your Operator

Always write tests for your operators:

```python
"""Tests for StringEmptyOperator."""

import ast

import pytest

from my_operators import StringEmptyOperator


class TestStringEmptyOperatorCanMutate:
    """Test the can_mutate method."""

    def test_returns_true_for_non_empty_string(self):
        operator = StringEmptyOperator()
        node = ast.parse('"hello"', mode='eval').body

        assert operator.can_mutate(node) is True

    def test_returns_false_for_empty_string(self):
        operator = StringEmptyOperator()
        node = ast.parse('""', mode='eval').body

        assert operator.can_mutate(node) is False

    def test_returns_false_for_integer(self):
        operator = StringEmptyOperator()
        node = ast.parse('42', mode='eval').body

        assert operator.can_mutate(node) is False


class TestStringEmptyOperatorMutate:
    """Test the mutate method."""

    def test_mutates_string_to_empty(self):
        operator = StringEmptyOperator()
        node = ast.parse('"hello"', mode='eval').body

        mutations = operator.mutate(node)

        assert len(mutations) == 1
        assert mutations[0].value == ''

    def test_original_node_is_not_modified(self):
        operator = StringEmptyOperator()
        node = ast.parse('"hello"', mode='eval').body

        operator.mutate(node)

        assert node.value == 'hello'
```

## Registration

Once your operator is implemented and tested, register it so pytest-gremlins can discover it.

`pytest --gremlins` reads its operators from a single registry, the one returned by
`get_default_registry()`, when the plugin starts. Register your operator on that registry, at
import time, in the `conftest.py` at your project root. A registry you create yourself with
`OperatorRegistry()` is a separate object that a run never reads, so registering on it has no
effect.

### Method 1: Direct Registration (Recommended)

```python
# conftest.py (at the project root)
from pytest_gremlins.instrumentation.transformer import get_default_registry

from my_operators import StringEmptyOperator

get_default_registry().register(StringEmptyOperator)
```

Run `pytest --gremlins` as usual. The custom operator runs with the built-in operators, and its
gremlins appear in the reports under its name (`string-empty`). The name also works in the
`operators` list and in `--gremlin-operators`:

```bash
pytest --gremlins --gremlin-operators=string-empty
```

Because `StringEmptyOperator` defines `get_description()`, a surviving gremlin reads like this:

```text
Top surviving gremlins:
  /home/dev/app/src/app/greet.py:2 'Hello, ' to ''      (string-empty)
```

### Method 2: Decorator Registration

The default registry also supports a decorator:

```python
# conftest.py (at the project root)
from pytest_gremlins.instrumentation.transformer import get_default_registry


@get_default_registry().register_decorator('my-operator')
class MyOperator:
    """Custom operator registered via decorator."""

    @property
    def name(self) -> str:
        return 'my-operator'

    # ... rest of implementation
```

### Method 3: Entry Points

A package can ship operators that pytest-gremlins picks up with no `conftest.py` registration. Declare an
entry point in the `pytest_gremlins.operators` group, in the package's `pyproject.toml`:

```toml
[project.entry-points."pytest_gremlins.operators"]
my-package = "my_package.gremlins:register"
```

The entry point loads a function that receives an `OperatorRegistry` and registers each operator it ships:

```python
# my_package/gremlins.py
from pytest_gremlins.operators import OperatorRegistry

from my_package.operators import StringEmptyOperator


def register(registry: OperatorRegistry) -> None:
    registry.register(StringEmptyOperator)
```

Install the package and run `pytest --gremlins`. The operator's name comes from `registry.register`, so
`string-empty` works in the `operators` list and in `--gremlin-operators`. The entry-point name
(`my-package` above) only identifies the entry point in warnings. A callable can register several
operators, or none, for example when an optional dependency isn't installed.

!!! warning "Trust boundary"
    With `--gremlins`, pytest-gremlins imports every installed package that declares the
    `pytest_gremlins.operators` group, and runs its callable. A plain `pytest` run imports none of them.
    `pytest --gremlins --collect-only` does import them. Install only packages you trust.

**Precedence.** Operators resolve in this order: built-in operators, registrations in the root
`conftest.py`, then entry points in the order `importlib.metadata` lists them. An entry point never
replaces an operator that is already registered; the first registration wins and pytest-gremlins emits a
`GremlinEntryPointWarning` naming the operator and the entry point that lost. A `conftest.py` in a
subdirectory loads later, at collection, and overwrites as it always has.

**Failures.** Each entry point is loaded on its own. If the import fails, the callable raises an
`Exception`, or the loaded object isn't callable, pytest-gremlins emits a `GremlinEntryPointWarning`
naming the entry point and its distribution (with the exception message, or "is not callable"), drops
anything that callable registered before it failed, and carries on with the next entry point.

Under xdist, warnings appear once, from the controller. They go through pytest's warning filters, so `-W` and
`filterwarnings` apply. To ignore them, filter the category
`pytest_gremlins.operators.GremlinEntryPointWarning`. With `filterwarnings = error`, a broken entry point
stops the run at startup.

### Operator Constructor Failures

An operator registered with an explicit name can still fail when its constructor runs, for example because
an optional dependency is missing. When selecting operators with `OperatorRegistry.get_all()`,
pytest-gremlins skips constructors that raise `Exception` and emits a `GremlinOperatorWarning` (a `UserWarning`
subclass) naming the registered operator, exception type and message. Pass `on_skipped=<callable>` to
`get_all()` to receive each reason as a string instead; no warning is emitted then. The remaining selected
operators still run. This applies to both entry-point and `conftest.py` registrations; disabled operators are not instantiated.
A warning that your filters turn into an error is not treated as a constructor failure: it stops the run.

During a pytest run the warning is issued once, by the controller, with the category
`pytest_gremlins.operators.GremlinOperatorWarning` (a `UserWarning` subclass), so pytest's own warning
filters apply. Hide it with `-W ignore::pytest_gremlins.operators.GremlinOperatorWarning`, or turn it into a
stop with `-W error::pytest_gremlins.operators.GremlinOperatorWarning` or an ini `filterwarnings` entry:

```toml
[tool.pytest.ini_options]
filterwarnings = ["error::pytest_gremlins.operators.GremlinOperatorWarning"]
```

Warning filters set outside pytest (the interpreter's `-W` option or its warnings environment variable) do not apply
to this warning, because pytest resets the filters while it configures. If every selected operator fails to
instantiate, the run stops with a usage error naming each operator and its exception instead of reporting that no
gremlins were found. Warnings an operator raises while it is constructed, such as a `DeprecationWarning` (or its own
`GremlinOperatorWarning` subclass), are not touched: they keep their category and module and follow the usual filters.
`KeyboardInterrupt` and `SystemExit` are not caught. The registration is kept so a
later call can retry construction. Direct `registry.get(name)` calls still propagate constructor errors, and direct
`registry.get_all()` callers get the same warning category, which is a `UserWarning`.

With incremental caching enabled, non-default active sequences add the operators' module, qualified class
name and operator name to the cache key, in order (including duplicates). The built-in operators in their
default registry order add no identity part. The first run after upgrading rebuilds the cache once, because
older keys did not record the operator sequence. A run that skips a failed
constructor therefore cannot reuse verdicts from a different active operator sequence, even if the installed
packages have not changed. This identity does not fingerprint arbitrary mutable settings inside a custom
operator, and does not make unowned operators or operators that cannot be imported cacheable.

## AST Manipulation Patterns

### Pattern 1: Simple Value Replacement

Replace a value with a different value (like our string example):

```python
def mutate(self, node: ast.AST) -> list[ast.AST]:
    mutated = copy.deepcopy(node)
    mutated.value = new_value
    return [mutated]
```

### Pattern 2: Operator Swapping

Replace one operator with another (like comparison operators). pytest-gremlins calls `mutate()` only after
`can_mutate()` returns `True`, so `can_mutate()` must reject any node whose operator is not a key of `MUTATIONS`:

```python
MUTATIONS = {
    ast.Lt: [ast.LtE, ast.Gt],
    ast.LtE: [ast.Lt, ast.Gt],
}

def mutate(self, node: ast.AST) -> list[ast.AST]:
    mutations = []
    for replacement_type in self.MUTATIONS[type(node.op)]:
        mutated = copy.deepcopy(node)
        mutated.op = replacement_type()
        mutations.append(mutated)
    return mutations
```

### Pattern 3: Function Call Modification

Swap method names or arguments:

```python
def can_mutate(self, node: ast.AST) -> bool:
    if not isinstance(node, ast.Call):
        return False
    if not isinstance(node.func, ast.Attribute):
        return False
    return node.func.attr == 'filter'

def mutate(self, node: ast.AST) -> list[ast.AST]:
    mutated = copy.deepcopy(node)
    mutated.func.attr = 'exclude'  # Django: filter() -> exclude()
    return [mutated]
```

### Pattern 4: Argument Removal

Remove optional arguments. As in Pattern 2, `mutate()` runs only for nodes that `can_mutate()` accepted, so
`can_mutate()` must check that the node is an `ast.Call`:

```python
def mutate(self, node: ast.AST) -> list[ast.AST]:
    if len(node.args) <= 1:
        return []

    mutated = copy.deepcopy(node)
    mutated.args = mutated.args[:-1]  # Remove last argument
    return [mutated]
```

### Pattern 5: Statement Modification

Modify entire statements:

```python
def can_mutate(self, node: ast.AST) -> bool:
    return isinstance(node, ast.Return)

def mutate(self, node: ast.AST) -> list[ast.AST]:
    mutated = copy.deepcopy(node)
    mutated.value = ast.Constant(value=None)  # return x -> return None
    return [mutated]
```

## Best Practices

### Naming Conventions

- Use lowercase with hyphens: `my-operator`, not `MyOperator` or `my_operator`
- Be descriptive: `django-queryset` not just `django`
- Prefix domain-specific operators: `fastapi-response`, `sqlalchemy-query`

### Keep can_mutate() Fast

`can_mutate()` is called for every offered node (every comparison, operation, call, literal and
`return`) in the code under test. Keep it simple:

```python
# Good: Fast type check first
def can_mutate(self, node: ast.AST) -> bool:
    if not isinstance(node, ast.Constant):
        return False
    # More expensive checks after type check passes
    return self._is_target_function(node)

# Bad: Expensive operation for every node
def can_mutate(self, node: ast.AST) -> bool:
    return self._expensive_analysis(node)  # Called millions of times!
```

### Always Deep Copy

Never modify the original AST node:

```python
# Good
mutated = copy.deepcopy(node)
mutated.value = new_value
return [mutated]

# Bad - modifies the original!
node.value = new_value
return [node]
```

### Generate Meaningful Mutations

Avoid mutations that are obviously equivalent or trivially detected:

```python
# Good: Changes program behavior
"error message" -> ""  # Will be caught if error handling tested

# Less useful: Unlikely to be caught
"error message" -> "error_message"  # Same length, similar content
```

### Consider Scope

Decide whether your operator should target:

- **All occurrences**: Mutate every matching pattern
- **Specific contexts**: Only mutate in certain scopes (function bodies, class methods)

`can_mutate()` receives a single node and no parent information, so an operator cannot work out its scope on its
own. Limiting an operator to certain scopes needs your own pre-pass over the module that records which nodes sit
in those scopes, or a filter on the `paths` and `exclude` settings. Most operators stay simple and mutate every
match.

### Document Your Mutations

Include clear documentation of what mutations your operator generates:

```python
class MyOperator:
    """Mutate XYZ patterns.

    Mutations:
        - pattern_a -> pattern_b
        - pattern_c -> pattern_d

    Why this matters:
        These mutations catch common bugs where developers assume X
        but the code actually does Y.
    """
```

## Complete Example: Django QuerySet Operator

Here's a complete example for Django ORM mutations:

```python
"""Django QuerySet mutation operator.

Mutates Django ORM QuerySet method calls to catch untested query logic.
"""

from __future__ import annotations

import ast
import copy
from typing import ClassVar


class DjangoQuerySetOperator:
    """Mutate Django QuerySet method calls.

    This operator targets common Django ORM patterns and generates
    mutations that test whether your query logic is actually verified.

    Mutations:
        - filter() -> exclude()
        - exclude() -> filter()
        - first() -> last()
        - last() -> first()
        - select_related() -> prefetch_related()
        - prefetch_related() -> select_related()
    """

    METHOD_SWAPS: ClassVar[dict[str, str]] = {
        'filter': 'exclude',
        'exclude': 'filter',
        'first': 'last',
        'last': 'first',
        'select_related': 'prefetch_related',
        'prefetch_related': 'select_related',
    }

    @property
    def name(self) -> str:
        """Return unique identifier for this operator."""
        return 'django-queryset'

    @property
    def description(self) -> str:
        """Return human-readable description for reports."""
        return 'Swap Django QuerySet methods (filter/exclude, first/last, etc.)'

    def can_mutate(self, node: ast.AST) -> bool:
        """Return True if this is a swappable QuerySet method call.

        Args:
            node: The AST node to check.

        Returns:
            True if this is a Call node with a swappable method name.
        """
        if not isinstance(node, ast.Call):
            return False

        if not isinstance(node.func, ast.Attribute):
            return False

        return node.func.attr in self.METHOD_SWAPS

    def mutate(self, node: ast.AST) -> list[ast.AST]:
        """Return mutation that swaps the method name.

        Args:
            node: The AST node to mutate.

        Returns:
            List containing one mutated AST node with swapped method.
        """
        if not isinstance(node, ast.Call):
            return []

        if not isinstance(node.func, ast.Attribute):
            return []

        method_name = node.func.attr
        if method_name not in self.METHOD_SWAPS:
            return []

        mutated = copy.deepcopy(node)
        mutated.func.attr = self.METHOD_SWAPS[method_name]
        return [mutated]
```

### Registration for the Django Example

Register your custom operator on the default registry, at import time, in the `conftest.py` at
your project root (see [Registration](#registration)):

```python
# conftest.py (at the project root)
from pytest_gremlins.instrumentation.transformer import get_default_registry

from my_django_operators.queryset import DjangoQuerySetOperator

get_default_registry().register(DjangoQuerySetOperator)
```

### Using the Django Operator

Once registered, enable via configuration:

```toml
# pyproject.toml
[tool.pytest-gremlins]
operators = [
    "comparison",
    "boolean",
    "django-queryset",  # Your custom operator
]
```

Or via command line:

```bash
pytest --gremlins --gremlin-operators=django-queryset
```

## Testing Your Operators

### Unit Tests

Test each method independently:

```python
class TestMyOperatorCanMutate:
    """Test can_mutate returns correct values."""

    @pytest.mark.parametrize('code', ['target_pattern', 'another_target'])
    def test_returns_true_for_target_patterns(self, code):
        operator = MyOperator()
        node = ast.parse(code, mode='eval').body
        assert operator.can_mutate(node) is True

    @pytest.mark.parametrize('code', ['non_target', 'other_code'])
    def test_returns_false_for_non_targets(self, code):
        operator = MyOperator()
        node = ast.parse(code, mode='eval').body
        assert operator.can_mutate(node) is False


class TestMyOperatorMutate:
    """Test mutate generates correct mutations."""

    def test_generates_expected_mutation(self):
        operator = MyOperator()
        node = ast.parse('original_code', mode='eval').body

        mutations = operator.mutate(node)

        assert len(mutations) == 1
        # Verify the mutation is correct
        assert mutations[0].some_attribute == expected_value

    def test_does_not_modify_original(self):
        operator = MyOperator()
        node = ast.parse('original_code', mode='eval').body
        original_value = node.some_attribute

        operator.mutate(node)

        assert node.some_attribute == original_value
```

### Integration Tests

Test that mutations actually affect program behavior:

```python
def test_mutation_changes_behavior():
    """Verify the mutation produces different runtime behavior."""
    original_code = '''
def get_users():
    return User.objects.filter(active=True)
'''
    # Parse and apply mutation
    tree = ast.parse(original_code)
    operator = DjangoQuerySetOperator()

    # Find and mutate the call node
    for node in ast.walk(tree):
        if operator.can_mutate(node):
            mutations = operator.mutate(node)
            # Verify mutation changed filter to exclude
            assert 'exclude' in ast.unparse(mutations[0])
            break
```

## Troubleshooting

### My Operator Isn't Being Discovered

If `--gremlin-operators=<name>` exits with code 4 and `--gremlin-operators has unknown operator '<name>'`,
the run's registry doesn't have your operator:

1. Register on `get_default_registry()` from `pytest_gremlins.instrumentation.transformer`. An
   operator registered on a registry you made with `OperatorRegistry()` never reaches a run.
2. Register at import time in the `conftest.py` at your project root, not inside a function that
   might run after pytest-gremlins has read the registry. pytest-gremlins checks operator names in
   `pytest_configure`, before collection. A custom operator is known to that check when it is registered in the root
   `conftest.py`, in a `conftest.py` in a directory named on the command line or in `testpaths`, or through an
   [entry point](#registration). An operator registered in a conftest that pytest loads only during collection, such
   as one in a subdirectory of the directory you pass, is not registered yet, so naming it exits with code 4.
3. Add `print(get_default_registry().available())` after the `register()` call to confirm your
   operator's name is listed.

### Mutations Aren't Being Generated

1. Check that your operator matches one of the
   [node types an operator is offered](#which-nodes-an-operator-is-offered). An operator that
   matches any other node type, such as `ast.Attribute`, never produces a gremlin.
2. Add logging to `can_mutate()` to verify it's being called
3. Check that your AST pattern matching is correct with `ast.dump()`
4. Ensure `mutate()` returns a non-empty list

### Original Code Is Being Modified

Always use `copy.deepcopy()` before modifying nodes. AST nodes are mutable and shared.

### Performance Is Slow

1. Optimize `can_mutate()` - it's called for every node of an offered type in the code under test
2. Use `isinstance()` checks before more expensive operations
3. Consider caching expensive computations

## Summary

Creating custom operators involves:

1. **Implement the protocol**: `name`, `description`, `can_mutate()`, `mutate()`
2. **Understand your AST targets**: Use `ast.dump()` to explore patterns
3. **Always deep copy**: Never modify the original AST
4. **Write thorough tests**: Unit test each method
5. **Register properly**: Use `conftest.py` for a project's own operators, entry points for operators you ship as a package

Custom operators let you extend pytest-gremlins to catch domain-specific bugs that generic operators
miss. Start simple, test thoroughly, and iterate based on what bugs you find in your codebase.

## Further Reading

- [Python ast module documentation](https://docs.python.org/3/library/ast.html)
- [Green Tree Snakes AST tutorial](https://greentreesnakes.readthedocs.io/)
- [Operators Design Document](../design/OPERATORS.md) - Internal architecture details
- [Built-in Operators](operators.md) - Reference for existing operators
