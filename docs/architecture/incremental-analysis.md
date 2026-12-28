# Incremental Analysis

Incremental analysis is the third pillar of pytest-gremlins' speed architecture. By caching
results and only re-analyzing what actually changed, repeat runs skip the gremlins whose
inputs did not change.

## The Problem: Slow Feedback Loops

Imagine this workflow:

1. Run mutation testing: **10 minutes**
2. Find a survivor in `auth.py`
3. Add a test to catch it
4. Run mutation testing again: **10 minutes**

Twenty minutes to verify one test improvement. This is not a feedback loop - it is a feedback crawl.

Worse, most of that time is wasted. You only changed one test file, but naive mutation testing re-analyzes everything.

## The Solution: Cache Everything

Incremental analysis caches mutation results and only re-runs analysis when something changes:

```mermaid
flowchart TB
    START["Start Analysis"]
    CHECK["Check cache for<br/>each mutation"]

    subgraph "Cache Hit"
        HIT["Result in cache"]
        RETURN["Return cached result"]
    end

    subgraph "Cache Miss"
        MISS["Not in cache"]
        RUN["Run tests"]
        STORE["Store result"]
    end

    START --> CHECK
    CHECK -->|"Key exists"| HIT --> RETURN
    CHECK -->|"Key missing"| MISS --> RUN --> STORE
```

## How Cache Keys Work

The cache key for a gremlin's result includes everything that could affect the outcome. Each gremlin is looked up
on its own, so one changed file misses only the gremlins it affects.

### What the key contains

The key is one string built from these parts, in this order (`IncrementalCache` in `cache/incremental.py`):

| Part | What it covers |
|------|----------------|
| Gremlin id | Which mutation (for example `auth_1a2b_g034`) |
| Source hash | Content hash of the file being mutated, plus the project files it reaches through imports |
| Test hash | Hash of the covering tests' names and contents, plus the `conftest.py` files above them, the helpers in their test root and the project files all of these reach through imports |
| `opt=` | The interpreter's optimize level (`PYTHONOPTIMIZE`) |
| `reruns=` and `rr=` | The rerun budget and the other resolved rerun settings |
| Operators | The active operator sequence; absent for the five built-in operators in their default order |
| `v=` | Cache version, the interpreter and platform (implementation name and version, full Python version (so a patch release or a release candidate counts), free-threaded build, pointer width (32 or 64 bit), `sys.platform` and machine architecture) and the versions of packages that supply operators |
| Markers | Parts that appear only when the session loads pytester, loads xdist, or forwards a config file |
| Runner marker | `rf23`, raised when a release changes how gremlins run |

If any part changes, the gremlin misses the cache.

The imports are read statically with `ast` and followed transitively through every project file: a `.py` file under
the rootdir outside virtual environments, `site-packages` and `__pycache__`, target or not. The coverage pre-scan
records the modules each of its processes loaded, and the keys follow those files too. Some files widen the keys
instead, so that an edit does not replay a stale verdict: a target that no test reaches through imports, a reached
file that imports a computed module name, a plugin the plugin manager loads, and the files an import could load when a
reached file changes the import path. The rules and the limits (data files, third-party packages, child processes, whole-file
granularity) are in [Imported source files](../api/cache.md#imported-source-files).

## Cache Invalidation Rules

The cache is smart about what needs re-analysis. An operator package is any distribution that provides a
`pytest_gremlins.operators` entry point.

| What Changed | What Gets Invalidated |
|--------------|----------------------|
| Source file modified | All mutations in that file, and those whose file or tests reach it through imports |
| Test file modified | Mutations covered by those tests |
| New test added | Mutations the new test covers |
| Test deleted | Mutations that test was covering |
| pytest-gremlins upgraded | Nothing, unless the release raised the cache version (then everything) |
| Operator package installed, removed or changed version | Everything (old entries stop matching) |
| Run under another interpreter or platform (implementation or its version, Python version, free-threaded build, pointer width, `sys.platform`, machine architecture) | Everything for that run; the other interpreter's entries are kept, and hit again when it returns |
| Active operator identities, order or multiplicity changed | Entries for a different operator sequence stop matching |
| Nothing changed | Nothing (every gremlin is a cache hit and starts no subprocess) |

The active sequence contains only successfully instantiated, selected operators. The five built-in operators
in their default registry order add no identity component to the key, and cache version 1 is unchanged. Keys
written before the identity component existed could belong to any operator sequence, for example a run with
`--gremlin-operators=boolean`, and gremlin ids are sequential per sequence. Serving such a row to a default run
would report a false kill, so the runner fidelity marker moved to `rf22` and the first run after upgrading
rebuilds the cache once. Other sequences add ordered
`(module, qualified class name, operator name)` identities, including duplicates. Skipping a constructor
that raises an exception can shift sequential gremlin IDs; the operator-identity component prevents those
IDs from matching verdicts for a different mutation. Restoring the same sequence can reuse its own cached
verdicts when the other key components also match and the operator suppliers allow cache reuse. Except
for supported `conftest.py` operators, an operator that is unowned by an installed distribution or not
importable by its qualified name always misses the cache, and its run writes no results. Stable operator
identities do not override that rule. A cacheable non-default sequence misses its older keys once, then
reuses its own results when nothing else changes. Operator identity does not include arbitrary mutable
instance settings.

### Source File Changed

When `src/auth.py` changes:

```python
# Old content hash: abc123
# New content hash: xyz789

# The mutations in auth.py are invalidated, and so are those whose file or tests reach it through imports
invalidated = [m for m in mutations if "src/auth.py" in m.reached_files]
```

### Test File Changed

When `tests/test_auth.py` changes:

```python
# Find mutations covered by tests in this file
tests_in_file = get_tests("tests/test_auth.py")
# ["test_login_success", "test_login_failure"]

# Find mutations those tests cover
invalidated = [
    m for m in mutations
    if m.covering_tests & tests_in_file
]
```

### Nothing Changed

Each gremlin is looked up individually by its key. When every key still matches, every gremlin is a hit and no
gremlin subprocess starts. The run still instruments the source, runs the baseline and does the coverage
pre-scan, so a repeat run is faster, not instant.

This is the common case during development: you run gremlins, read the results, think, and run again.

## Cache Storage

### Cache Location

By default, pytest-gremlins stores the cache in your project:

```text
.gremlins_cache/
  results.db           # SQLite database of cached gremlin results
```

### Cache Format

Results are stored in a SQLite database (`results.db`). Each row records
the cache key (built from gremlin ID, source hash, and test hashes) along
with the gremlin's outcome (zapped, survived, timeout, or error).

### Cache Size

The cache holds one small row per gremlin, so it stays compact. We have not measured sizes; check
`.gremlins_cache/results.db` in your own project. Storage is cheap; re-running analysis is expensive.

## Configuration

### Enabling Cache

Pass `--gremlin-cache` on the command line, or set `cache = true` in `pyproject.toml`:

```toml
[tool.pytest-gremlins]
cache = true
```

### Clearing Cache

To start fresh, ignoring all cached results:

```bash
pytest --gremlins --gremlin-clear-cache
```

### Cache Sharing

The cache can be shared across CI jobs using the CI platform's caching mechanism. See
[CI/CD Integration](../cookbook/ci-integration.md) for full configurations.

The pattern on every platform is:

1. Restore `.gremlins_cache/` before the mutation run
2. Run mutation testing with `--gremlin-cache`
3. Save `.gremlins_cache/` after the run — even if the threshold check failed

```yaml
# .github/workflows/gremlins.yml
- name: Restore gremlins cache
  uses: actions/cache/restore@v4
  with:
    path: .gremlins_cache
    key: ${{ runner.os }}-gremlins-${{ hashFiles('src/**/*.py', 'tests/**/*.py', 'pyproject.toml') }}
    restore-keys: |
      ${{ runner.os }}-gremlins-

- name: Run mutation testing
  run: pytest --gremlins --gremlin-cache --gremlin-report=html

- name: Save gremlins cache
  uses: actions/cache/save@v4
  if: always()   # Save even if threshold check fails
  with:
    path: .gremlins_cache
    key: ${{ runner.os }}-gremlins-${{ hashFiles('src/**/*.py', 'tests/**/*.py', 'pyproject.toml') }}
```

Note: Use `actions/cache/restore` and `actions/cache/save` separately (not the combined
`actions/cache`). The combined action cannot have `if: always()` applied to the save step
independently — it either saves on success or not at all.

### How CI Caching Interacts with IncrementalCache

The CI platform cache and IncrementalCache do different jobs:

- **CI platform cache (outer):** moves `.gremlins_cache/` onto the runner's disk before the job starts
- **IncrementalCache (inner):** reads that directory and decides which gremlins to skip

When you change one file, the outer cache key changes (it hashes all source files), so the exact
key misses. `restore-keys` falls back to the previous warm cache. The full `.gremlins_cache/`
directory lands on disk, IncrementalCache finds cache hits for every unchanged file, and only the
changed file's gremlins actually run.

Without the outer cache, IncrementalCache starts empty on every CI job — all gremlins run every
time. Without IncrementalCache, the outer cache is all-or-nothing: one changed file forces a full
re-run. They need each other.

**Why content hashes instead of commit SHAs:** a commit SHA changes on every push, even when no
Python file changed. With a SHA-keyed cache, every commit starts cold. With a content hash, two
commits that touch only documentation or CI config share the same warm cache.

## Performance Characteristics

The times below are illustrations, not measurements. Your numbers depend on your suite.

### First Run

The first run has no cache benefit - everything must be analyzed:

```text
First run: 5 minutes (1,000 mutations, no cache)
```

### Repeat Run (Nothing Changed)

If nothing changed, every gremlin is a cache hit and no gremlin subprocess starts. The run still instruments the
source, runs the baseline and does the coverage pre-scan, so the time is a fraction of the first run, not zero.

### Partial Change

Changing one source file invalidates its own mutations and those of the gremlins that reach it through imports:

```text
Changed src/auth.py (100 mutations out of 1,000; no other file or test imports it)
Re-analyzed: 100 mutations (10% of total)
```

### Optimal Workflow

The cache makes this workflow practical:

1. **Full run:** the slow one (first time or nightly CI)
2. **Work on auth.py:** Make changes
3. **Incremental run:** only auth.py mutations, and those of gremlins that reach it through imports
4. **Fix test_auth.py:** Add better tests
5. **Incremental run:** only mutations covered by changed tests
6. **No changes:** much faster, since every gremlin is cached (the baseline and coverage pre-scan still run)

## Cache Integrity

### Corruption Detection

pytest-gremlins does not checksum individual entries. It protects the cache at the database level: if SQLite reports
that `results.db` is corrupted or is not a database (its "corrupt" or "not a database" error codes, extended codes
included) when the cache opens, `ResultStore` logs a warning, deletes the file and creates a new empty database
(`cache/store.py`). The run then re-tests every gremlin.

Nothing else deletes the file. A database that is locked (another process holds it) or fails in any other way that is
not corruption is left untouched. When that happens while the cache is being opened, the run goes on without the cache,
prints a notice, and re-tests every gremlin; the rows are there for the next run. This covers opening only: a lock taken
after the cache has opened, while old rows are pruned, still ends the run with `database is locked`.

### Version Compatibility

Cache keys include an internal cache version. Upgrading pytest-gremlins, including a minor or patch bump, keeps the
cache. A release that changes how verdicts are computed (operators, instrumentation, verdict decisions) raises the cache
version, so the first run after that upgrade is cold: old entries stop matching.

The same holds when a package providing a `pytest_gremlins.operators` entry point is installed, removed or
changes version.

The key also names the interpreter that ran the tests: implementation name and version, full Python version (so a
patch release or a release candidate counts), free-threaded build, pointer width (32 or 64 bit), `sys.platform` and
machine architecture. A verdict reached under Python 3.13 is never read under 3.14, because the same tests can kill a
gremlin on one and miss it on the other. Entries of several interpreters sit side by side in `results.db`, so
returning to the first interpreter hits its entries again. The key does not name the versions of your project's own
dependencies.

Neither change deletes anything: every cached verdict misses, and the old rows stay in `results.db` until their
source file changes and the run prunes them (see
[Pruning stranded rows](../api/cache.md#pruning-stranded-rows)).

Each key also ends with a runner marker that changes when a release changes how gremlins are run. Opening the cache
deletes every row whose key does not end with the current marker, so a release that changes the marker does remove
the old rows.

## Debugging Cache Behavior

To force a clean re-analysis, clear the cache before running:

```bash
pytest --gremlins --gremlin-clear-cache --gremlin-cache
```

The cache directory (`.gremlins_cache/`) can also be deleted manually.

## Trade-offs

### Stale Results Risk

If cache invalidation has bugs, results could be stale. Mitigations:

- Conservative invalidation (when in doubt, re-analyze)
- Version-keyed entries: the cache version, the interpreter and platform, and operator package versions are part of
  every key, so a change misses every cached verdict
- `--gremlin-clear-cache` flag for verification

### Disk Space

The cache uses disk space. For most projects, this is negligible (< 10 MB). The
`.gremlins_cache/` directory can be deleted at any time to reclaim space.

### Line Endings

Test files are hashed byte for byte, so CRLF and LF copies of one file hash differently. On Windows with
`core.autocrlf=true` the cache can miss after every checkout and never warm across platforms. Correctness is
unaffected (a miss only re-runs work). See
[Cache never warms across checkouts on Windows](../guide/troubleshooting.md#cache-never-warms-across-checkouts-on-windows).

### Cache Warming

The first run (or after cache clear) is slow. For CI, consider running a full
analysis nightly and using the warmed cache for PR checks:

```bash
# Nightly: full analysis, populates cache
pytest --gremlins --gremlin-cache

# PR checks: reuses warmed cache, only re-tests gremlins whose key changed
pytest --gremlins --gremlin-cache
```

## Inspiration and Prior Art

Incremental mutation analysis is proven technology:

**PIT (Java):**

> "PIT can complete analysis of a large codebase in under 3 minutes after an initial
> 31-hour run, by remembering which mutations have been killed by which tests."

**Stryker (JavaScript):**
> "Incremental mode remembers the results from the previous run and only runs the mutants that might have a different outcome."

pytest-gremlins brings these same benefits to Python.

## Summary

Incremental analysis transforms mutation testing from a batch job into an interactive tool:

1. **Cache results** keyed by content hashes
2. **Invalidate smartly** when source or tests change
3. **Skip the subprocess** for every gremlin whose key still matches

The result: repeat runs skip most of the work. How much you save depends on your project, so measure it.
