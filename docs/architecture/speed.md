# The Four Pillars of Speed

pytest-gremlins achieves its performance through four complementary architectural decisions.
Each pillar addresses a different bottleneck in traditional mutation testing. Together, they
make mutation testing practical for everyday development.

## Understanding the Baseline Problem

Traditional mutation testing works like this:

```mermaid
flowchart LR
    subgraph "For Each Mutation"
        MODIFY["Modify source file"]
        RELOAD["Reload module"]
        RUN["Run all tests"]
        RESTORE["Restore original"]
    end

    MODIFY --> RELOAD --> RUN --> RESTORE
    RESTORE -.->|Repeat 1000x| MODIFY
```

For a project with 1,000 mutation points and 500 tests:

- 1,000 file modifications
- 1,000 module reloads (including transitive imports)
- 500,000 test executions
- 1,000 file restorations

No wonder it takes hours.

## Pillar 1: Mutation Switching

**Problem solved:** Rewriting a source file and rebuilding the mutation set for every mutant is slow.

**Solution:** Instrument the code once with all mutations embedded. An environment variable
selects which mutation is active at runtime.

```python
# Original code
def is_adult(age):
    return age >= 18

# Instrumented code (shape produced by the transformer, trimmed)
import os as _gremlin_os
__gremlin_active__ = _gremlin_os.environ.get('ACTIVE_GREMLIN')
del _gremlin_os

def is_adult(age):
    if __gremlin_active__ == 'calculator_93c8_g005':
        return                                      # return value to None
    else:
        return (age > 18 if __gremlin_active__ == 'calculator_93c8_g001'   # >= to >
            else age < 18 if __gremlin_active__ == 'calculator_93c8_g002'  # >= to <
            else age >= 18)                                                # original
```

**Why it is faster:**

- Zero source-file rewrites on disk
- Single AST parse per file
- Every gremlin uses the same instrumented code, so workers need no file locks or copies

Each gremlin's tests still run in a fresh pytest subprocess (since v1.10.1), which starts pytest and imports your
code again. The test process is not reused between gremlins, so mutation switching saves the rewrite and the
analysis, not the process start-up.

**Expected speedup:** a design projection, not a measurement (see the warning under
[Cumulative Speedup Analysis](#cumulative-speedup-analysis))

[Full details: Mutation Switching Deep-Dive](mutation-switching.md)

## Pillar 2: Coverage-Guided Test Selection

**Problem solved:** Most test-mutation combinations are pointless.

**Solution:** Use coverage data to identify which tests can actually detect each mutation. Only run those tests.

```mermaid
graph TB
    subgraph "Traditional Approach"
        M1["Mutation in auth.py:42"]
        ALL["Run all 500 tests"]
    end

    subgraph "Coverage-Guided"
        M2["Mutation in auth.py:42"]
        MAP["Coverage map shows 2 tests touch line 42"]
        TARGETED["Run 2 tests"]
    end

    M1 --> ALL
    M2 --> MAP --> TARGETED
```

**The math:**

- 1,000 mutations x 500 tests = 500,000 test runs (naive)
- With coverage guidance: 1,000 mutations x 5 average tests = 5,000 test runs
- **100x reduction**

**Why it works:**

- A test that never executes line 42 cannot possibly detect a mutation on line 42
- Well-modularized code has focused test coverage
- Integration tests might touch many lines, but unit tests are targeted

**Expected speedup:** 10-100x depending on codebase modularity

[Full details: Coverage Guidance Deep-Dive](coverage-guidance.md)

## Pillar 3: Incremental Analysis

**Problem solved:** Re-analyzing unchanged code is wasteful.

**Solution:** Cache results keyed by content hashes. Only re-run analysis when something
actually changes.

```python
# Sketch only: the real key has more parts (see Incremental Analysis)
cache_key = hash(
    gremlin_id +
    source_file_content +
    covering_test_content
)

if cache_key in history:
    return history[cache_key]  # No subprocess
else:
    result = run_tests()
    history[cache_key] = result
    return result
```

The real key also carries the optimize level, rerun settings, the active operators, a cache version, the Python
interpreter and platform, and a runner fidelity marker.
[Incremental Analysis](incremental-analysis.md#what-the-key-contains) lists them.

**Cache invalidation rules:**

| What Changed | What Gets Re-analyzed |
|--------------|----------------------|
| Source file modified | Mutations in that file, and mutations whose file or tests reach it through imports (a plugin's files are in every key) |
| Test file modified | Mutations covered by those tests |
| New test added | Mutations the new test covers |
| Test deleted | Mutations that test was zapping |
| Operator package (one providing a `pytest_gremlins.operators` entry point, or owning a registered operator's module) installed, removed or changed version, or a pytest-gremlins release that raised the cache version | Every mutation |
| Run under another Python interpreter or platform (implementation or its version, Python version, free-threaded build, pointer width, `sys.platform`, machine architecture) | Every mutation; the other interpreter's entries are kept and hit again when it returns |
| Nothing changed | Cached verdicts are read; no gremlin subprocess starts |

An operator keeps cache hits only when it comes from an installed distribution. That means the operator class is
importable by its qualified name (walking `__qualname__` from its module returns the same class object), and an
installed package owns the module's file, including an editable install marked by a PEP 610 `direct_url.json` with
`dir_info.editable` set to true. Non-editable installs from a local directory, a VCS URL or an archive count. Such an
operator keys on its distribution's version. Every other operator misses the cache on every run: project-local
helper modules, modules loaded by file path, modules that share a name with an installed or standard-library module,
namespace-package modules (unless an installed distribution in that namespace sits at the same top-level name),
classes defined inside functions, and editable installs recorded only through a `.pth` file or a setuptools import
finder. The key carries a fresh random token, so the run is slower but never serves a stale verdict. Operators defined
in a `conftest.py` on the hashed chain are the exception: the source and conftest hashes cover them. Restoring cache
hits for the others is tracked in [#887](https://github.com/mikelane/pytest-gremlins/issues/887).

An installed package owns a module's file only when its install record (`RECORD` or `installed-files.txt`) lists the
file. A source checkout's `SOURCES.txt` does not count, so a leftover `<pkg>.egg-info` beside a checkout on `sys.path`,
an unrecorded file in a shared namespace package, and a helper elsewhere under an editable project directory all miss.
An editable install must also declare the module's top-level name in `top_level.txt`. An editable install without
`top_level.txt` (non-setuptools backends such as hatchling, uv_build, flit and pdm) always misses; setuptools editables
and normal wheels keep stable keys. An empty install record counts as none. A `.egg` install has no
install record, so it misses; zip installs keep their version label. A `conftest.py` above the pytest rootdir misses
too (one in a sibling directory under the rootdir is tracked in
[#899](https://github.com/mikelane/pytest-gremlins/issues/899)).

**Why it works:**

- Most development changes are localized
- Tests change less frequently than implementation
- Content hashing catches actual changes, not just timestamps

**Expected speedup:** 10-1000x on repeat runs

[Full details: Incremental Analysis Deep-Dive](incremental-analysis.md)

## Pillar 4: Parallel Execution

**Problem solved:** Even with optimizations, sequential execution is slow.

**Solution:** Run gremlins on several worker processes. Workers take the next gremlin from a shared queue as they
finish, so no worker waits behind a long list. Mutation switching makes this safe.

```mermaid
graph TB
    MAIN["Main Process<br/>shared gremlin queue"]
    W1["Worker 1"]
    W2["Worker 2"]
    W3["Worker 3"]
    W4["Worker 4"]

    MAIN --> W1
    MAIN --> W2
    MAIN --> W3
    MAIN --> W4

    W1 --> RESULTS["Collect Results"]
    W2 --> RESULTS
    W3 --> RESULTS
    W4 --> RESULTS
```

**Why mutation switching enables this:**

- Traditional approach: Workers compete for file locks
- Mutation switching: All workers read the same instrumented code
- Each worker just sets a different environment variable
- No locks, no coordination, no shared mutable state

**Why it works:**

- Modern machines have many cores
- Mutation testing is embarrassingly parallel
- Each mutation is completely independent

**Expected speedup:** below the core count. Every gremlin starts its own pytest subprocess, and that start-up cost
does not shrink with more workers.

[Full details: Parallel Execution Deep-Dive](parallelization.md)

## How the Pillars Work Together

These are not independent optimizations - they enable and amplify each other:

```mermaid
graph LR
    MS["Mutation<br/>Switching"]
    CG["Coverage<br/>Guidance"]
    IA["Incremental<br/>Analysis"]
    PE["Parallel<br/>Execution"]

    MS -->|"Enables"| PE
    CG -->|"Reduces work for"| PE
    IA -->|"Caches results from"| PE
    MS -->|"Stable keys for"| IA
```

**Mutation Switching enables Parallel Execution:**
Without mutation switching, parallel workers would need file locking or isolated file copies.
With mutation switching, parallelization is trivial.

**Coverage Guidance reduces work for Parallel Execution:**
With fewer test runs per mutation, workers complete faster and the overall throughput
increases.

**Incremental Analysis caches results from Parallel Execution:**
Results from parallel workers are cached together, so the next run benefits regardless of
which worker produced the result.

**Mutation Switching provides stable keys for Incremental Analysis:**
Because mutations are embedded at instrumentation time, they have stable identifiers that
work well as cache keys.

## Cumulative Speedup Analysis

!!! warning "Projections, not measurements"
    The tables in this section are design projections that predate v1.10.1. Since v1.10.1 every
    gremlin runs its selected tests in a fresh pytest subprocess, which adds pytest's startup
    cost (plugin loading, collection, imports of your code) to every gremlin. The projections
    leave that cost out, so real runs are slower than they suggest.

Starting from a baseline of naive mutation testing:

| Optimization | This Pillar | Cumulative |
|--------------|-------------|------------|
| Baseline | 1x | 1x |
| Mutation switching | 2-5x | 2-5x |
| Coverage guidance | 10-100x | 20-500x |
| Incremental (repeat) | 10-1000x | 200-500,000x |
| Parallel (8 cores) | 8x | 1,600-4,000,000x |

**Real-world example:**

A project with:

- 10,000 lines of code
- 1,000 mutation points
- 500 tests
- 8 CPU cores

| Approach | Time |
|----------|------|
| No coverage guidance or caching | ~8 hours |
| Mutation switching only | ~2 hours |
| + Coverage guidance | ~2-10 minutes |
| + Parallel execution | ~15-75 seconds |
| Incremental (repeat run) | ~5 seconds |

## Benchmark Comparisons

The numbers above are projections based on:

- PIT's documented 10-100x speedup from incremental analysis
- Stryker's documented 20-70% speedup from mutation switching
- Standard parallel execution scaling

Measured numbers live in [Performance Analysis](../performance/profiling-report.md), and the repository's
`benchmarks/` directory holds the benchmark suite that the `benchmarks.yml` workflow runs.

## Performance Tuning

Each pillar has configuration options for tuning performance:

### Mutation Switching

No tuning needed. Instrumentation always runs once per file.

### Coverage Guidance

Coverage guidance is on by default. It has these options:

- `--gremlin-no-coverage-filter` turns test selection off, so every gremlin runs the whole suite.
- `--gremlin-coverage-timeout` (`coverage_timeout`) bounds the coverage pre-scan.
- `--gremlin-prescan-workers` shards the pre-scan across worker processes.

See [Coverage-Guided Test Selection](coverage-guidance.md) for what each does.

### Incremental Analysis

```toml
[tool.pytest-gremlins]
# Enable the incremental analysis cache
cache = true
```

Or from the command line:

```bash
# Enable caching
pytest --gremlins --gremlin-cache

# Clear cache for fresh analysis
pytest --gremlins --gremlin-clear-cache
```

### Parallel Execution

```toml
[tool.pytest-gremlins]
# Number of worker processes. Setting this key turns on parallel execution;
# when it is not set (the default), gremlins run one at a time.
workers = 8

# Or use "auto" to match your CPU count
# workers = "auto"
```

Or from the command line:

```bash
pytest --gremlins --gremlin-parallel
pytest --gremlins --gremlin-workers=8
```

## When Speed Still Is Not Enough

Even with all optimizations, some scenarios are challenging:

**Slow tests:** If individual tests take seconds, mutation testing will be slow. Consider
test optimization or running gremlins only against fast tests.

**Massive mutation counts:** Some files generate thousands of mutations. Consider focusing
on critical paths or using mutation sampling.

**Import-heavy codebases:** Heavy imports (numpy, pandas, torch) are paid again for every gremlin, because each
gremlin starts a fresh pytest subprocess that imports your code. Worker pooling does not help with this.

## Summary

Speed is not a feature - it is a requirement. pytest-gremlins achieves practical mutation testing speeds through:

1. **Mutation Switching** - No source-file rewrites; one analysis per file
2. **Coverage Guidance** - 10-100x fewer test runs
3. **Incremental Analysis** - Unchanged gremlins skip their subprocess on repeat runs
4. **Parallel Execution** - Scale with available cores

These pillars work together to transform mutation testing from an overnight CI job into a tool you can use during development.
