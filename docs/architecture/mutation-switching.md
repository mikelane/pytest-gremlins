# Mutation Switching

Mutation switching is the foundation of pytest-gremlins' speed architecture. It embeds every
mutation for a source file in one instrumented version of that file, then selects a mutant at
runtime instead of writing a separate source file for each one.

## The Problem with Traditional Mutation Testing

Traditional mutation testing tools follow this pattern:

```mermaid
sequenceDiagram
    participant Tool
    participant Disk
    participant Python
    participant Tests

    loop For each mutation
        Tool->>Disk: Write modified source file
        Disk-->>Tool: File written
        Tool->>Python: Import module
        Python->>Disk: Read source file
        Python-->>Tool: Module loaded (+ all dependencies)
        Tool->>Tests: Run test suite
        Tests-->>Tool: Results
        Tool->>Disk: Restore original file
        Disk-->>Tool: File restored
    end
```

For a project with 1,000 mutations, this means:

- 1,000 file writes
- 1,000 file restores
- 1,000 module imports (including transitive dependencies)

In Python, imports are expensive. Loading numpy takes hundreds of milliseconds. Loading a
Django application can take seconds. Multiply that by 1,000 mutations and you understand
why traditional mutation testing takes hours.

## How Mutation Switching Works

Mutation switching takes a fundamentally different approach: instrument the code once with
**all mutations embedded**, then use an environment variable to select which mutation
is active.

### Instrumentation Example

Consider this simple function:

```python
# Original code
def is_adult(age):
    return age >= 18
```

pytest-gremlins instruments it to:

```python
# Instrumented code (shape produced by the transformer, comments added)
import os as _gremlin_os
__gremlin_active__ = _gremlin_os.environ.get('ACTIVE_GREMLIN')
del _gremlin_os

def is_adult(age):
    if __gremlin_active__ == 'calculator_93c8_g005':
        return                                     # Mutation: return value to None
    else:
        return (age > 18 if __gremlin_active__ == 'calculator_93c8_g001'    # >= to >
            else age < 18 if __gremlin_active__ == 'calculator_93c8_g002'   # >= to <
            else age >= 17 if __gremlin_active__ == 'calculator_93c8_g003'  # boundary shift -1
            else age >= 19 if __gremlin_active__ == 'calculator_93c8_g004'  # boundary shift +1
            else age >= 18)                                                 # Original behavior
```

The module reads `ACTIVE_GREMLIN` once, when it is imported, and stores it in `__gremlin_active__`.
Each mutated expression becomes a chain of conditional expressions (ternaries) on that variable, and a
`return` statement gets an `if`/`else` around it. The original expression is always the last
`else`. The exact set of gremlins for a line depends on the enabled operators.

### Activating Mutations

To test a gremlin, pytest-gremlins starts a pytest subprocess for the gremlin's selected tests
with `ACTIVE_GREMLIN=<gremlin id>` in its environment. In that subprocess an import hook serves
the instrumented code, which checks the variable and executes the mutated path. No file is
modified on disk.

Setting `ACTIVE_GREMLIN` yourself on a plain `pytest` run does nothing: without `--gremlins`,
no instrumented code is loaded.

### The Flow

```mermaid
sequenceDiagram
    participant Tool
    participant Subprocess as Bootstrap subprocess
    participant Tests

    Note over Tool: Instrument each target file once for the analysis

    loop For each mutation
        Tool->>Subprocess: Spawn with ACTIVE_GREMLIN=calculator_93c8_g001
        Subprocess->>Subprocess: Import hook serves the instrumented module
        Subprocess->>Tests: Run targeted tests
        Tests-->>Tool: Exit code
    end
```

Each target file is instrumented once for the analysis. Each mutation is then tested by starting
a subprocess with a different `ACTIVE_GREMLIN` value, so the source file on disk is never
rewritten and the mutation set does not have to be rebuilt. The full per-gremlin sequence,
including test selection and the cache, is in
[The Gremlin Execution Loop](gremlin-execution-loop.md).

## Why This Is Faster

The saving comes from doing the mutation analysis once per file and choosing a smaller set of
tests for each gremlin. It does not come from eliminating file I/O or process startup.

### Instrument Each Target File Once per Run

Pytest-gremlins parses each target file and embeds every mutation for that file in one
instrumented AST. It writes the instrumented tree or source to `sources.json` in a temporary
directory, next to the `gremlin_bootstrap.py` script. This normally happens after test
collection; under pytest-xdist it happens at the end of the run, once the controller has the
worker item ids. Either way, each target file is processed once for the analysis, and a later
gremlin for the same file reuses that instrumented representation instead of rewriting the file
or rebuilding the file's mutation set.

The switch is part of the generated code. The module reads `ACTIVE_GREMLIN` into
`__gremlin_active__` when it is imported, and each mutation site compares that value with gremlin
ids before falling through to the original expression or statement.

### Start a Fresh pytest Process for Each Gremlin

The default loop runs each gremlin that needs a verdict in a separate `gremlin_bootstrap.py`
subprocess, with `ACTIVE_GREMLIN` and the selected test node ids. Each subprocess reads
`sources.json` and installs the import hook before pytest or the project's test modules are
imported. When the project imports an instrumented file, the hook compiles and executes its
instrumented tree in that process.

Process startup, interpreter and pytest initialization, project and dependency imports, and
code compilation therefore happen again for every gremlin that runs. Module state and
connections belong to that process and do not carry over to the next gremlin.

### Limit Each Run to Covering Tests

The coverage pre-scan runs the test suite with a context per test and builds a map from source
lines to tests. For each gremlin, the plugin selects the tests that executed its line. If no test
covers the line, or a pre-scan problem disables coverage selection, it runs the whole suite.
Selected tests are ordered by specificity, so pytest's exit-first option can stop at the first
failure. Batch mode uses one union of selected tests across all gremlins awaiting a run, and
passes that same test command to every batch.

This can reduce the test work inside each subprocess, but the reduction depends on the project's
test coverage and structure. When enabled, the incremental cache can replace a subprocess with a
stored verdict if the gremlin, source, selected tests, and settings still match. Pardoned
gremlins and selections with no runnable test also skip the subprocess.

### What Still Happens for Every Gremlin That Runs

- A process of its own and a new pytest session are created. In a parallel run on Linux or macOS
  the process is forked from a per-worker template that has already read `sources.json` and
  imported pytest; otherwise a new interpreter starts and the bootstrap reads `sources.json`.
- The import system loads the project modules and dependencies the selected tests need.
- Instrumented modules are compiled and executed in that process.
- The selected tests are collected and run, including their own file and resource I/O.
- Some verdicts need an additional unmutated run to confirm that a collection failure or timeout
  came from the mutation rather than the harness.

The gain is structural: one analysis per file and a focused test selection per gremlin, instead
of rewriting a source file for each mutant and running the whole suite. The size of that gain
depends on the project, so this page makes no claim about a specific speedup.

## Implementation Details

### The Instrumentation Pipeline

```mermaid
flowchart TB
    subgraph "Parse Phase"
        SOURCE["Source Code"]
        PARSE["Parse to AST"]
        AST["Abstract Syntax Tree"]
    end

    subgraph "Analysis Phase"
        WALK["Walk AST"]
        IDENTIFY["Identify Mutation Points"]
        OPERATORS["Apply Operators"]
    end

    subgraph "Transformation Phase"
        INJECT["Inject Gremlin Switches"]
        COMPILE["Compile to Bytecode"]
        CACHE["Cache Instrumented Module"]
    end

    SOURCE --> PARSE --> AST
    AST --> WALK --> IDENTIFY --> OPERATORS
    OPERATORS --> INJECT --> COMPILE --> CACHE
```

### AST Transformation

The transformer walks the AST looking for patterns that operators can mutate. This sketch shows the idea; the real
`visit_Compare` in `instrumentation/transformer.py` does more bookkeeping:

```python
class MutationSwitchingTransformer(ast.NodeTransformer):
    def visit_Compare(self, node):
        # Find all applicable mutations for this comparison
        ...
        # Replace it with a switching expression
        return build_switching_expression(original, gremlins)
```

`build_switching_expression` (in `instrumentation/transformer.py`) builds the nested ternary shown
above, and `build_switching_statement` builds the `if`/`else` used for `return` statements.

### Generated Code Structure

The generated switch follows a consistent pattern. At the top of the module, once:

```python
import os as _gremlin_os
__gremlin_active__ = _gremlin_os.environ.get('ACTIVE_GREMLIN')
del _gremlin_os
```

At each mutation site, a chain of ternaries that ends in the original expression:

```python
<mutation 1> if __gremlin_active__ == '<id 1>' else (
    <mutation 2> if __gremlin_active__ == '<id 2>' else (
        <original expression>
    )
)
```

The original code is always the default path. When no gremlin is active, the code behaves exactly as written.

### Mutation Identifiers

Each gremlin gets a unique identifier:

```text
<file stem>_<4 hex digits of the path hash>_g<NNN>

Example: calculator_93c8_g001
```

This identifier:

- Is deterministic (same file path, same code = same ID)
- Starts with the file stem plus the first four hex digits of an MD5 hash of the file path, so files
  with the same name in different directories do not collide
- Ends with a counter, `g001`, `g002`, and so on, in the order the transformer found the mutations in that file

The identifier does not encode the line, column or operator. Those are stored on the gremlin
itself and appear in the reports.

## Handling Edge Cases

### Module-Level Code

Code that runs at import time poses a challenge:

```python
# This runs during import, before any test
CONFIG = load_config()  # <- Can we mutate this?
```

pytest-gremlins instruments module-level code like any other code: a class attribute default or a constant gets the
same switch as an expression inside a function. The module reads `ACTIVE_GREMLIN` at the top, before that code
runs, so the mutated value is in place at import. There is no lazy evaluation and no separate "unmutable" report.

Coverage records import-time lines under the empty context, not under any single test. A gremlin on such a line
therefore has no covering test, so it runs against the whole suite (see
[Coverage-Guided Test Selection](coverage-guidance.md)).

### Class and Function Definitions

Definitions themselves are not mutated (that would require reimporting), but code inside them is:

```python
# The class definition is not mutated
class Calculator:
    # But the method body is
    def add(self, a, b):
        return a + b  # <- This can become a - b
```

### Decorators

Decorated functions work correctly because the switch is inside the function body:

```python
@cache
def expensive_calculation(x):
    if __gremlin_active__ == 'calculator_93c8_g002':
        return  # Mutated: return value to None
    else:
        return x - 1 if __gremlin_active__ == 'calculator_93c8_g001' else x + 1
```

The decorator wraps the instrumented function, not the original.

## Debugging Instrumented Code

### Investigating a Specific Mutation

There is no command that runs one gremlin by hand; `ACTIVE_GREMLIN=calculator_93c8_g001 pytest ...` without
`--gremlins` runs the original code. To see which tests a gremlin ran and why, pass its full id
(from the progress lines or the JSON report's `gremlin_id`) to `--gremlin-explain`:

```bash
pytest --gremlins --gremlin-explain=calculator_e336_g001
```

## Comparison with File-Based Mutation

| Aspect | File-Based | Mutation Switching |
|--------|------------|--------------------|
| Source file per mutation | Rewritten, then restored | Left unchanged |
| Mutation setup | Repeated for each source file change | All mutations for a file embedded in one instrumented AST |
| Module loading per gremlin | A fresh process imports the rewritten file | The gremlin's own process imports the instrumented file through the hook |
| Process state | Reset for each mutant | Reset for each gremlin |
| Parallelization | Requires coordination around shared source files | Workers assign gremlin ids and spawn independent processes |
| Debugging | Easy (one mutation at a time) | Slightly harder (all embedded) |
| Code readability | Original preserved | Instrumented harder to read |

## Limitations

### Increased Memory Usage

All mutations for a file are embedded in one instrumented tree, so a file with many mutation points produces a
larger tree. We have not measured the memory cost.

### Slightly Larger Bytecode

Instrumented code is larger than original code, and each gremlin subprocess compiles it again. We have not measured
the effect on run time.

### Compilation Time

Parsing and transforming each target file adds work before the first gremlin. The instrumented
tree is then compiled and executed in each gremlin subprocess that imports the file.

### Interaction with pytest's Assertion Rewriting

The gremlin finder is moved back to the front of `sys.meta_path` after pytest installs its assertion-rewrite
hook but before any `conftest.py` or test module is imported. Modules that hook would rewrite (a `conftest.py`,
a file matching `python_files`, a package passed to `pytest.register_assert_rewrite`) are instrumented and
keep pytest's assertion rewriting, so their assert messages are unchanged. Two exceptions: an assert whose
condition is nested too deeply to split per gremlin is still rewritten, but its failure message shows no
operand values; and a module too deeply nested to parse runs with asserts that pytest did not rewrite. Plugins that
pytest imports earlier, through `-p`, entry points or `PYTEST_PLUGINS`, are already loaded by then and cannot
be instrumented.

## Inspiration and Prior Art

Mutation switching was pioneered by [Stryker](https://stryker-mutator.io/) for JavaScript. Stryker 4.0 reported:

> "Mutation switching can give a performance boost of up to 20-70%"

Mutation switching is a general technique; its effect in a Python project depends on how its
mutation tool implements the switch, how its test suite is structured, and how often a source file
would otherwise be rewritten and reimported.

## Summary

Mutation switching is the foundation that makes everything else possible:

- **Speed:** Each file is instrumented once for the analysis, and coverage guidance narrows each
  gremlin's test run. A gremlin that runs still pays for its own process, the project imports, and I/O.
- **Parallelization:** Workers assign gremlin ids and spawn independent bootstrap processes.
- **Simplicity:** Original source files are never rewritten. The bootstrap and `sources.json`
  live in a temporary directory cleaned up during normal pytest teardown.
- **Stability:** Original files are never modified.

Combined with coverage guidance, incremental analysis, and parallel execution, mutation
switching transforms mutation testing from an overnight CI job into a tool you can use
during development.
