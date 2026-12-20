# Coverage-Guided Test Selection

Coverage-guided test selection is the second pillar of pytest-gremlins' speed architecture.
By running only the tests that can possibly detect a mutation, we cut the number of test executions
(a design target of 10-100x, which depends on how modular your code is).

## The Problem: Too Many Test Runs

Consider a project with:

- 1,000 mutation points
- 500 tests

Naive mutation testing runs every test against every mutation:

```text
1,000 mutations x 500 tests = 500,000 test executions
```

If each test takes 10ms, that is 83 minutes of CPU time - and that is before counting test setup/teardown overhead.

But here is the insight: **most test-mutation combinations are pointless**. A test for the
login module cannot possibly detect a mutation in the shipping calculator. Running it is
pure waste.

## The Solution: Run Only Relevant Tests

Coverage-guided test selection builds a map from code locations to tests, then uses that map
to run only tests that actually execute the mutated code.

```mermaid
graph TB
    subgraph "Build Coverage Map"
        RUN["Run test suite<br/>with coverage"]
        COLLECT["Collect line-by-line<br/>execution data"]
        MAP["Build location-to-test<br/>mapping"]
    end

    subgraph "Use Coverage Map"
        MUTATION["Mutation at<br/>auth.py:42"]
        LOOKUP["Lookup: which tests<br/>execute line 42?"]
        TARGETED["Run only those tests"]
    end

    RUN --> COLLECT --> MAP
    MAP --> LOOKUP
    MUTATION --> LOOKUP
    LOOKUP --> TARGETED
```

## How It Works

### Step 1: Collect Coverage Data

pytest-gremlins collects line-level coverage with coverage.py, using a dynamic context per test. There are two modes
(`CoverageMode` in `plugin.py`):

- **Private (the default).** With no `--cov` in your session, pytest-gremlins runs its own coverage pre-scan: the
  test suite runs once under coverage.py with a context plugin that labels each line with the test that ran it. It
  does not run `pytest --cov`, and it creates no `.coverage` file in your rootdir. `--gremlin-prescan-workers`
  shards this pre-scan across worker processes.
- **Piggyback.** When your session already runs with `--cov`, pytest-gremlins reuses pytest-cov's data and starts
  no separate pre-scan.

The pre-scan runs without xdist: coverage.py does not trace xdist workers, so pytest-gremlins strips the xdist
options from it.

### Step 2: Build the Test-to-Line Map

Because each line was recorded under the context of the test that ran it, the plugin builds a map from
(file, line) to the tests that executed it:

```python
coverage_map = {
    ("src/auth.py", 42): {"test_login_success", "test_login_failure"},
    ("src/auth.py", 43): {"test_login_success", "test_login_failure"},
    ("src/shipping.py", 17): {"test_calculate_shipping"},
    ("src/shipping.py", 18): {"test_calculate_shipping", "test_free_shipping"},
}
```

The real class is `CoverageMap` in `pytest_gremlins.coverage.mapper`, with `add`, `get_tests`, `locations`,
`get_incidentally_tested` and `in` support.

### Step 3: Select Tests for Each Mutation

When we need to test a mutation at `src/auth.py:42`, we look up the map:

```python
# For a gremlin on src/auth.py line 42
tests = coverage_map.get_tests("src/auth.py", 42)
# Returns: {"test_login_success", "test_login_failure"}
```

Instead of running 500 tests, we run 2.

#### Order and early exit

Every test that covers the mutated line is selected. They are passed to pytest in priority
order, with the most specific tests first (tests that cover fewer lines rank higher). Each
gremlin's run uses `-x`, so pytest stops at the first failing test. That failure is the kill.
The selection is not cut down to a single priority test.

A gremlin that survives ran every covering test that has a pytest node id, and none of them
failed. Covering tests without a node id are dropped, with one notice on stderr. The gremlin is
scored ERROR only when all of its covering tests are dropped.

Under `--gremlin-batch`, the order is different. The batch command runs the deduplicated union
of every batched gremlin's covering tests, so one gremlin's tests are mixed in with the others'
and extra tests can run.

To rule out selection as the cause of a survivor, see `--gremlin-no-coverage-filter` and
`--gremlin-explain` under [Debugging Coverage Issues](#debugging-coverage-issues). The same
rules are summarized in the [Configuration guide](../guide/configuration.md#explaining-a-survivor).

### The Math

| Scenario | Test Runs |
|----------|-----------|
| Naive (all tests x all mutations) | 500,000 |
| Coverage-guided (avg 5 tests per mutation) | 5,000 |
| **Reduction** | **100x** |

In practice, the reduction depends on codebase modularity:

- **Highly modular code:** Each mutation might have 1-3 covering tests (100x+ reduction)
- **Tightly coupled code:** Mutations might have 50+ covering tests (10x reduction)
- **Integration-heavy tests:** Tests might cover many lines (smaller reduction)

## Implementation Details

### Coverage Data Format

`CoverageMap` keeps a mapping from (file, line) to the set of test names that executed that line. `get_tests(file,
line)` returns that set, or an empty set when no test ran the line.

### One Line per Gremlin

Selection keys on the single line a gremlin is on. A gremlin does not select tests over a range of lines. Under
`--gremlin-batch`, the plugin takes the union of the selected tests of all gremlins in the batch (see
[Order and early exit](#order-and-early-exit)).

## Configuration

Coverage guidance is on by default whenever `--gremlins` is enabled: pytest-gremlins collects
per-test coverage data in a pre-scan and uses it for test selection. Two options change it:

- `--gremlin-no-coverage-filter` turns it off, so every gremlin runs the whole test suite. This
  is slow, but it rules out test selection as the reason a gremlin survived.
- `--gremlin-coverage-timeout` (or `coverage_timeout` in `[tool.pytest-gremlins]`, default 120
  seconds) limits how long the pre-scan may run. If it runs out, pytest-gremlins prints a notice to stderr and
  every gremlin runs every test.

## Edge Cases

### Mutations in Uncovered Code

Code that no test covers will have no covering tests:

```python
tests = coverage_map.get_tests("src/legacy.py", 100)
# Returns: set()  # Empty - no tests cover this line
```

pytest-gremlins doesn't mark these gremlins as survived. When coverage maps no test to a
gremlin's line, it runs the whole test suite for that gremlin. This also covers module-level
code (class attribute defaults, module constants) that runs at import time, which coverage.py
records outside any test's context. A gremlin in code that no test reaches still survives, but
only after the full suite has run against it.

### Dynamic Code Execution

Some code paths are only executed dynamically:

```python
def handler(event_type):
    handlers = {
        "click": handle_click,
        "hover": handle_hover,
    }
    return handlers[event_type]()  # Which handler runs depends on input
```

pytest-gremlins tracks the actual runtime coverage, so if `test_click` only calls
`handle_click`, mutations in `handle_hover` will not trigger that test.

## Debugging Coverage Issues

To understand why a mutation survived, generate an HTML report which shows
each gremlin's status, the covering tests, and the mutation applied:

```bash
pytest --gremlins --gremlin-report=html
```

The HTML report lists each surviving gremlin with its file, line, operator,
and description, giving you enough context to add the missing test.

To check whether test selection caused a survivor, pass the gremlin's full id to `--gremlin-explain`. It prints the
tests whose coverage includes the gremlin's line, the tests selected for it and any that were dropped, says whether
the covering set and the selected list drift apart, then skips the mutation run. To rule selection out entirely, run
with `--gremlin-no-coverage-filter`, which runs every test for every gremlin. Both options are described in the
[Configuration guide](../guide/configuration.md#explaining-a-survivor).

```bash
pytest --gremlins --gremlin-explain=calculator_e336_g001
```

## Performance Characteristics

### Coverage Collection Overhead

The pre-scan runs the test suite once under coverage.py, so it costs more than a plain run. We have not measured a
general overhead figure. It is a one-time cost per run, not per gremlin, and `--gremlin-prescan-workers` is the main
lever for reducing it (see [Performance Analysis](../performance/profiling-report.md)).

### Memory Usage

The coverage map is stored in memory. Its size grows with the number of covered lines and the tests that cover them.

### Lookup Performance

A lookup is a dictionary access, which is cheap compared to running a test.

## Inspiration and Prior Art

Coverage-guided mutation testing is standard practice in mature tools:

**PIT (Java):**
> "PIT only runs the tests relevant to each mutation. This typically reduces the number of tests run by 90-99%."

**Stryker (JavaScript):**
> "Coverage analysis gives us an additional 40-60% speedup by skipping tests that cannot detect mutations."

pytest-gremlins brings these same benefits to Python.

## Summary

Coverage-guided test selection cuts the test runs per gremlin (a design target of 10-100x) by eliminating pointless runs:

1. **Collect coverage data** showing which tests execute which lines
2. **Build a map** from code locations to covering tests
3. **Run only relevant tests** for each mutation

Combined with mutation switching, incremental analysis, and parallel execution, coverage
guidance makes mutation testing practical for everyday development.
