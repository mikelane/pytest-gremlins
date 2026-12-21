# Instrumentation Module

The instrumentation module implements **mutation switching**, the key speed optimization in
pytest-gremlins. Instead of modifying source files for each mutation, code is instrumented once
with all mutations embedded, and toggled via an environment variable.

## Overview

Traditional mutation testing rewrites files for each mutant:

```text
For each mutation:
    1. Modify source file
    2. Run tests
    3. Restore original file

# With 100 mutations = 100 file rewrites
```

Mutation switching instruments once:

```text
1. Transform source with ALL mutations embedded
2. For each mutation:
    - Set ACTIVE_GREMLIN=<gremlin id>
    - Run tests (mutation auto-activates)

# With 100 mutations = 1 transformation, 100 test runs
```

## Module Exports

```python
from pytest_gremlins.instrumentation import (
    Gremlin,                  # Mutation dataclass
    transform_source,        # Main transformation function
    ACTIVE_GREMLIN_ENV_VAR,  # Environment variable name
    get_active_gremlin,      # Get current active gremlin ID
)
```

---

## Gremlin

A `Gremlin` represents a single mutation injected into source code.

::: pytest_gremlins.instrumentation.gremlin.Gremlin
    options:
      show_root_heading: true
      show_source: true

### Gremlin Attributes

| Attribute | Type | Description |
|-----------|------|-------------|
| `gremlin_id` | `str` | Unique identifier, `<file stem>_<4 hex chars of the path hash>_g<NNN>` (e.g., `example_3b5e_g001`) |
| `file_path` | `str` | Path to source file containing the mutation |
| `line_number` | `int` | Line number where mutation occurs |
| `original_node` | `ast.expr \| ast.stmt` | Original AST node before mutation |
| `mutated_node` | `ast.expr \| ast.stmt` | Mutated AST node |
| `operator_name` | `str` | Name of operator that created this mutation |
| `description` | `str` | Human-readable description (e.g., '>= to >') |
| `pardoned` | `bool` | True when an inline pardon pragma covers this mutation (default False) |
| `pardon_reason` | `str \| None` | Reason code and justification from the pragma, or `None` when not pardoned (default `None`) |

### Example

```python
from pytest_gremlins.instrumentation import transform_source

source = '''
def is_adult(age):
    return age >= 18
'''

gremlins, tree = transform_source(source, 'example.py')

for g in gremlins:
    print(f'{g.gremlin_id}: {g.description} at line {g.line_number}')

# Output:
# example_3b5e_g001: >= to > at line 3
# example_3b5e_g002: >= to < at line 3
# example_3b5e_g003: boundary shift +/-1 at line 3
# example_3b5e_g004: boundary shift +/-1 at line 3
# example_3b5e_g005: return value to None at line 3
```

The id starts with the file stem and four hex characters of a hash of the file path, so two files with the same
name get different ids. The hash depends on the path you pass, so your ids differ from these.

---

## Transformer

### transform_source

The main entry point for instrumenting Python source code.

::: pytest_gremlins.instrumentation.transformer.transform_source
    options:
      show_root_heading: true
      show_source: true

### Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `source` | `str` | Required | Python source code to transform |
| `file_path` | `str` | Required | Path for gremlin metadata |
| `operators` | `list[GremlinOperator] \| None` | `None` | Operators to use (None = all 5) |

### Returns

| Element | Type | Description |
|---------|------|-------------|
| `[0]` | `list[Gremlin]` | List of generated gremlins |
| `[1]` | `ast.Module` | Transformed AST with embedded switches |

### Example

```python
from pytest_gremlins.instrumentation import transform_source
from pytest_gremlins.operators import ComparisonOperator

source = 'result = x > 0'

# Use all default operators
gremlins, tree = transform_source(source, 'test.py')

# Use specific operators only
gremlins, tree = transform_source(
    source,
    'test.py',
    operators=[ComparisonOperator()]
)
```

---

### MutationSwitchingTransformer

Internal AST transformer that replaces mutation points with switching expressions.

::: pytest_gremlins.instrumentation.transformer.MutationSwitchingTransformer
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - visit_Compare
        - visit_BinOp
        - visit_BoolOp
        - visit_UnaryOp
        - visit_Call
        - visit_Constant
        - visit_Return

### How Switching Works

The transformer replaces each mutation point with a conditional expression that reads the module-level
`__gremlin_active__` variable. A statement mutation, such as a `return`, becomes an `if`/`else` statement.

**Original code:**

```python
def is_adult(age):
    return age >= 18
```

**Transformed code** (captured with `ast.unparse` on the tree `transform_source` returns, and wrapped here for
reading):

```python
def is_adult(age):
    if __gremlin_active__ == 'example_3b5e_g005':
        return
    else:
        return (
            age > 18 if __gremlin_active__ == 'example_3b5e_g001' else
            age < 18 if __gremlin_active__ == 'example_3b5e_g002' else
            age >= 17 if __gremlin_active__ == 'example_3b5e_g003' else
            age >= 19 if __gremlin_active__ == 'example_3b5e_g004' else
            age >= 18
        )
```

When `__gremlin_active__` is:

- `None` - Original code executes
- `'example_3b5e_g001'` - First mutation activates (>= to >)
- `'example_3b5e_g002'` - Second mutation activates (>= to <)
- etc.

---

### build_switching_expression

Builds a nested ternary expression for mutation switching.

::: pytest_gremlins.instrumentation.transformer.build_switching_expression
    options:
      show_root_heading: true
      show_source: true

### build_switching_statement

Builds a nested if statement for statement-level mutations (like return).

::: pytest_gremlins.instrumentation.transformer.build_switching_statement
    options:
      show_root_heading: true
      show_source: true

---

### get_default_registry

Returns the default operator registry with all 5 built-in operators.

::: pytest_gremlins.instrumentation.transformer.get_default_registry
    options:
      show_root_heading: true
      show_source: true

### Registered Operators

| Name | Class | Description |
|------|-------|-------------|
| `comparison` | `ComparisonOperator` | <, <=, >, >=, ==, != |
| `arithmetic` | `ArithmeticOperator` | +, -, *, /, //, %, ** |
| `boolean` | `BooleanOperator` | and/or, True/False, not |
| `boundary` | `BoundaryOperator` | Integer constants +/- 1 |
| `return` | `ReturnOperator` | Return value mutations |

---

## Switcher

### ACTIVE_GREMLIN_ENV_VAR

The environment variable that controls which gremlin is active.

```python
from pytest_gremlins.instrumentation import ACTIVE_GREMLIN_ENV_VAR

print(ACTIVE_GREMLIN_ENV_VAR)  # 'ACTIVE_GREMLIN'
```

### get_active_gremlin

Returns the currently active gremlin ID from the environment.

::: pytest_gremlins.instrumentation.switcher.get_active_gremlin
    options:
      show_root_heading: true
      show_source: true

### Example

```python
import os
from pytest_gremlins.instrumentation import get_active_gremlin

# No gremlin active
print(get_active_gremlin())  # None

# Activate a gremlin
os.environ['ACTIVE_GREMLIN'] = 'example_3b5e_g001'
print(get_active_gremlin())  # 'example_3b5e_g001'
```

---

## Origin Finder

The `origin_finder` module intercepts Python imports to inject instrumented code.

<!-- markdownlint-disable MD046 -->
!!! note "What the mutation subprocess runs"
    The subprocess that tests each gremlin runs the finder in
    `pytest_gremlins.instrumentation.origin_finder`, which is copied into the generated bootstrap
    script.

    That finder never decides what a module is called. It asks the rest of `sys.meta_path` which
    file a name resolves to and, when that file was instrumented, swaps in a loader that runs the
    instrumented source. As a result, `sys.path` order, `pythonpath` settings, editable installs
    and the same file imported under two names behave exactly as they do without gremlins.

    The finder recognizes an instrumented file in two ways:

    - **By path.** When the file name matches an instrumented file's name (ignoring case), the
      finder compares the resolved real path (`normalize_origin`).
    - **By file identity.** When the path does not match, for example `Src` for `src` on a
      case-insensitive filesystem, or a symlink or hard link under another name, the finder
      compares the file's device and inode. An inode of 0, which some Windows filesystems
      report, never matches.

    An import of an unrelated file costs a file-name comparison and one `stat` call.

    Targets that are the same file on disk, such as a symlink to another target, generate
    gremlins once: the duplicate is skipped with a warning.

<!-- markdownlint-enable MD046 -->

### GremlinFinder

MetaPathFinder that serves instrumented files, matched by resolved origin.

::: pytest_gremlins.instrumentation.origin_finder.GremlinFinder
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - find_spec

### GremlinLoader

Loader that executes the instrumented source.

::: pytest_gremlins.instrumentation.origin_finder.GremlinLoader
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - exec_module

### install

Installs the finder on `sys.meta_path`.

::: pytest_gremlins.instrumentation.origin_finder.install
    options:
      show_root_heading: true
      show_source: true

### Finder Flow

```text
1. install(instrumented_sources)
2. import mymodule  # Python calls GremlinFinder.find_spec()
3. GremlinFinder asks the rest of sys.meta_path for the file, and matches it by origin
4. A match returns the spec with a GremlinLoader
5. Python calls GremlinLoader.exec_module(), which runs the instrumented source
```

---

## Finder

### MutationPointVisitor

AST visitor that collects nodes that can be mutated.

::: pytest_gremlins.instrumentation.finder.MutationPointVisitor
    options:
      show_root_heading: true
      show_source: true

### find_mutation_points

Finds all mutation points in an AST.

::: pytest_gremlins.instrumentation.finder.find_mutation_points
    options:
      show_root_heading: true
      show_source: true

### Example

```python
import ast
from pytest_gremlins.instrumentation.finder import find_mutation_points

source = '''
def check(x, y):
    if x > y:
        return x - y
    return y - x
'''

tree = ast.parse(source)
points = find_mutation_points(tree)
print(f'Found {len(points)} mutation points')
```

---

## Helper Functions

### create_gremlins_for_node

Creates gremlins for any AST node using a specific operator.

::: pytest_gremlins.instrumentation.transformer.create_gremlins_for_node
    options:
      show_root_heading: true
      show_source: true

### create_gremlins_for_compare

Creates gremlins specifically for comparison nodes.

::: pytest_gremlins.instrumentation.transformer.create_gremlins_for_compare
    options:
      show_root_heading: true
      show_source: true

### collect_gremlins

Collects gremlins from source without instrumenting it.

::: pytest_gremlins.instrumentation.transformer.collect_gremlins
    options:
      show_root_heading: true
      show_source: true

---

## Performance Considerations

### Why Mutation Switching is Fast

| Approach | File I/O per Mutation | Module Reloads |
|----------|----------------------|----------------|
| Traditional | Read + Write + Restore | Yes |
| Switching | None (env var only) | No |

### Memory Trade-off

The transformed AST is larger because it contains all mutations embedded. For a file with N
mutation points generating M mutations total:

- Original AST: ~1x size
- Transformed AST: ~1x + (M * switch_overhead)

This trade-off is worthwhile because:

1. Transformation happens once per file
2. Test execution happens M times per file
3. Memory is cheap; I/O is expensive
