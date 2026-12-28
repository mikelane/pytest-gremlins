# Plugin Module

<!-- cspell:ignore hookwrapper conftests -->

The plugin module provides the pytest integration for pytest-gremlins. It implements pytest hooks
that enable mutation testing as part of the test lifecycle.

## Overview

The plugin handles:

1. **Command-line options** - Adding `--gremlins` and related flags
2. **Configuration** - Loading settings from pyproject.toml and merging with CLI
3. **Source discovery** - Finding Python files to mutate
4. **Instrumentation** - Transforming source code with embedded mutations
5. **Test execution** - Running tests against each gremlin
6. **Result reporting** - Displaying mutation scores and survivors

## Command-Line Options

| Option | Default | Description |
|--------|---------|-------------|
| `--gremlins` | `False` | Enable mutation testing |
| `--gremlin-operators` | All | Comma-separated list of operators to use |
| `--gremlin-report` | `console` | Report format: `console`, `html`, `json`, `stryker`, or `sonarqube` (repeatable) |
| `--gremlin-targets` | None (auto-discovered) | Comma-separated source directories/files |
| `--gremlin-exclude` | None | Glob patterns to exclude from mutation (repeatable) |
| `--gremlin-cache` | `False` | Enable incremental analysis cache |
| `--gremlin-clear-cache` | `False` | Clear cache before running |
| `--gremlin-parallel` | `False` | Enable parallel execution |
| `--gremlin-workers` | CPU count | Number of parallel workers, or `auto`; implies `--gremlin-parallel` |
| `--gremlin-batch` | `False` | Group gremlins into worker tasks; does not reduce subprocesses |
| `--gremlin-batch-size` | `10` | Gremlins per worker task |
| `--gremlin-coverage-timeout` | `120` | Seconds (1-86400) the coverage pre-scan may run before coverage-guided test selection is disabled |
| `--gremlin-prescan-workers` | `1` | Serial processes (1-64) the coverage pre-scan is sharded across; if any shard fails or times out, selection is disabled |
| `--gremlin-mutant-timeout` | `30` | Seconds (1-86400) one attempt of a gremlin's test run may take before it is reported as a timeout; scaled up for pytest-rerunfailures reruns |
| `--gremlin-executor` | `auto` | `auto` (same as `subprocess`) or `subprocess`; `fork` and `inprocess` exit with a usage error ([#532](https://github.com/mikelane/pytest-gremlins/issues/532)) |
| `--gremlin-no-coverage-filter` | `False` | Run every test for every gremlin instead of the coverage-selected ones |
| `--gremlin-explain` | None | Print a test-selection diagnostic for one gremlin id, then skip the mutation loop |
| `--gremlins-html-dir` | None | Output directory for HTML reports |
| `--strict-pardons` | `False` | Treat pardoned gremlins as CI failures (exit non-zero if any exist) |
| `--gremlin-audit-pardons` | `False` | Audit pardon pragma usage |
| `--gremlin-max-pardons-pct` | None | Maximum percentage of pardoned gremlins |
| `--max-pardons` | None | Maximum absolute number of pardoned gremlins |
| `--gremlin-min-completeness-pct` | None | Lowest percentage (0-100) of eligible gremlins that must reach a verdict; below it the session exits 1 |

## Usage Examples

### Basic Usage

```bash
# Enable mutation testing
pytest --gremlins

# Target specific directory
pytest --gremlins --gremlin-targets=mypackage/

# Generate HTML report
pytest --gremlins --gremlin-report=html
```

### With Caching

```bash
# Enable incremental caching (faster subsequent runs)
pytest --gremlins --gremlin-cache

# Clear cache and start fresh
pytest --gremlins --gremlin-cache --gremlin-clear-cache
```

### Parallel Execution

```bash
# Run with parallel workers (auto-detects CPU count)
pytest --gremlins --gremlin-parallel

# Specify worker count
pytest --gremlins --gremlin-parallel --gremlin-workers=8

# Group gremlins into worker tasks (does not reduce subprocesses)
pytest --gremlins --gremlin-batch --gremlin-batch-size=20
```

### Selective Operators

```bash
# Use only comparison and boundary operators
pytest --gremlins --gremlin-operators=comparison,boundary

# Use only arithmetic operator
pytest --gremlins --gremlin-operators=arithmetic
```

## Configuration

Configuration can be specified in `pyproject.toml` under `[tool.pytest-gremlins]`:

```toml
[tool.pytest-gremlins]
# Mutation operators to enable
operators = ["comparison", "arithmetic", "boolean"]

# Source paths to mutate
paths = ["src/mypackage"]

# Glob patterns to exclude from mutation
exclude = ["**/migrations/**"]

# Number of parallel workers ("auto" or an integer)
workers = "auto"

# Enable incremental analysis cache
cache = true

# Report formats
report = ["html", "json"]

# Gremlins per batch in batch mode
batch_size = 20

# Seconds the coverage pre-scan may run (default 120)
coverage_timeout = 300

# Serial processes the coverage pre-scan is sharded across (default 1)
prescan_workers = 4

# Seconds one attempt of a gremlin's test run may take (default 30)
mutant_timeout = 60

# Pardon budget (percentage and absolute cap)
max-pardons-pct = 5.0
max_pardons = 10

# Fail the session when fewer than 95% of eligible gremlins reach a verdict
min-completeness-pct = 95
```

### Configuration Precedence

1. CLI arguments (highest priority)
2. pyproject.toml `[tool.pytest-gremlins]` section
3. Built-in defaults (lowest priority)

---

## GremlinConfig

::: pytest_gremlins.config.GremlinConfig
    options:
      show_root_heading: true
      show_source: true
      members:
        - operators
        - paths
        - exclude
        - workers
        - cache
        - report
        - batch_size
        - max_pardons_pct
        - max_pardons
        - min_completeness_pct
        - coverage_timeout
        - prescan_workers
        - mutant_timeout

## Configuration Functions

::: pytest_gremlins.config.load_config
    options:
      show_root_heading: true
      show_source: true

::: pytest_gremlins.config.merge_configs
    options:
      show_root_heading: true
      show_source: true

---

## GremlinSession

The `GremlinSession` dataclass maintains state throughout a mutation testing run.

::: pytest_gremlins.plugin.GremlinSession
    options:
      show_root_heading: true
      show_source: true

### Session Attributes

The table lists the main attributes. The dataclass has more (see the source above), for example `gate_outcomes`,
`gate_score`, `skipped_files`, `explain_gremlin_id` and the baseline and rerun settings.

| Attribute | Type | Description |
|-----------|------|-------------|
| `enabled` | `bool` | Whether mutation testing is active |
| `operators` | `list[GremlinOperator]` | Active mutation operators |
| `report_formats` | `list[str]` | Output formats (console/html/json/stryker/sonarqube) |
| `gremlins` | `list[Gremlin]` | All discovered gremlins |
| `results` | `list[GremlinResult]` | Test results for each gremlin |
| `source_files` | `dict[str, str]` | Map of file paths to source code |
| `test_files` | `list[Path]` | Collected test file paths |
| `target_paths` | `list[Path]` | Source paths to mutate |
| `instrumented_dir` | `Path \| None` | Temp directory with instrumented code |
| `coverage_collector` | `CoverageCollector \| None` | Coverage data collector |
| `test_selector` | `TestSelector \| None` | Coverage-based test selector |
| `prioritized_selector` | `PrioritizedSelector \| None` | Priority-ordered selector |
| `test_node_ids` | `dict[str, str]` | Map of test names to pytest node IDs |
| `total_tests` | `int` | Total number of collected tests |
| `cache_enabled` | `bool` | Whether caching is active |
| `cache` | `IncrementalCache \| None` | The cache instance |
| `source_hashes` | `dict[str, str]` | Content hashes for source files |
| `test_hashes` | `dict[str, str]` | Content hashes for test files |
| `cache_hits` | `int` | Number of cache hits |
| `cache_misses` | `int` | Number of cache misses |
| `parallel_enabled` | `bool` | Whether parallel mode is active |
| `parallel_workers` | `int \| None` | Number of workers (None = auto) |
| `batch_enabled` | `bool` | Whether batch mode is active |
| `batch_size` | `int` | Gremlins per batch |
| `xdist_item_ids` | `list[str] \| None` | Test IDs captured from xdist workers |
| `xdist_active` | `bool` | Whether xdist is active |
| `xdist_workers` | `int \| None` | Number of xdist workers |
| `coverage_mode` | `CoverageMode` | PIGGYBACK (reuse pytest-cov) or PRIVATE |
| `exclude_patterns` | `list[str]` | Glob patterns to skip during source discovery |
| `strict_pardons` | `bool` | Treat pardoned gremlins as CI failures (exit non-zero if any exist) |
| `audit_pardons` | `bool` | Whether to audit pardon pragma usage |
| `max_pardons_pct` | `float \| None` | Maximum percentage of pardoned gremlins |
| `max_pardons` | `int \| None` | Maximum absolute pardon count |
| `min_completeness_pct` | `float \| None` | Lowest completeness percentage the run must reach, or None when the gate is off |
| `coverage_timeout` | `int` | Seconds the coverage pre-scan may run |
| `prescan_workers` | `int` | Number of workers the coverage pre-scan uses |
| `mutant_timeout` | `int` | Seconds one gremlin's tests may run |

---

## pytest Hooks

The plugin implements these pytest hooks (the hooks the plugin registers in the gremlin subprocesses are not listed):

### pytest_addoption

Adds command-line options for mutation testing configuration.

```python
def pytest_addoption(parser: pytest.Parser) -> None:
    """Add command-line options for pytest-gremlins."""
```

### pytest_configure

Initializes the gremlin session based on command-line options and pyproject.toml.
When xdist is available, also registers the `pytest_xdist_node_collection_finished` hook.

```python
def pytest_configure(config: pytest.Config) -> None:
    """Configure pytest-gremlins based on command-line options."""
```

### pytest_sessionstart

Attaches per-test coverage context switching to pytest-cov's coverage in PIGGYBACK mode (when `--cov` is
active). In PRIVATE mode it does nothing: the coverage pre-scan subprocess collects the coverage data.

```python
def pytest_sessionstart(session: pytest.Session) -> None:
    """Attach per-test coverage contexts when piggybacking on pytest-cov."""
```

### pytest_collection_finish

After test collection completes, discovers source files and generates gremlins.

```python
def pytest_collection_finish(session: pytest.Session) -> None:
    """After test collection, discover source files and generate gremlins."""
```

### pytest_xdist_node_collection_finished (xdist only)

Captures test node IDs from the first xdist worker's collection.

```python
def pytest_xdist_node_collection_finished(node: object, ids: list[str]) -> None:
    """Capture collected test IDs from xdist workers."""
```

### pytest_sessionfinish

After all tests run, executes mutation testing against each gremlin.

```python
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """After all tests run, execute mutation testing."""
```

### pytest_terminal_summary

Adds mutation testing results to pytest's terminal output.

```python
def pytest_terminal_summary(
    terminalreporter: pytest.TerminalReporter,
    exitstatus: int,
    config: pytest.Config,
) -> None:
    """Add mutation testing results to terminal output."""
```

### pytest_load_initial_conftests

A hook wrapper that moves an installed gremlin finder back to the front of `sys.meta_path`, ahead of the
assertion-rewrite hook that an in-process pytester session installs.

```python
@pytest.hookimpl(hookwrapper=True)
def pytest_load_initial_conftests() -> Generator[None, None, None]:
    """Keep an installed gremlin finder ahead of the assertion-rewrite hook."""
```

### pytest_unconfigure

A hook wrapper that cleans up temporary files and closes resources after the other `pytest_unconfigure` hooks run.

```python
@pytest.hookimpl(hookwrapper=True)
def pytest_unconfigure(config: pytest.Config) -> Generator[None, None, None]:
    """Clean up the session this Config owns and restore the one it displaced."""
```

---

## Environment Variables

| Variable | Description |
|----------|-------------|
| `ACTIVE_GREMLIN` | Set by plugin to indicate which gremlin is active during test execution |
| `PYTEST_GREMLINS_SOURCES_FILE` | Path to JSON file containing instrumented source code |

---

## Internal Functions

These functions are internal to the plugin but documented for understanding the implementation.

### Source Discovery

```python
def _discover_source_files(
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> dict[str, str]:
    """Discover Python source files to mutate."""
```

### Test Selection

```python
def _select_tests_for_gremlin_prioritized(
    gremlin: Gremlin,
    gremlin_session: GremlinSession,
) -> list[str]:
    """Select tests for a gremlin, ordered by specificity."""
```

### Mutation Testing Execution

```python
def _run_mutation_testing(
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Run mutation testing for all gremlins (sequential mode)."""

def _run_parallel_mutation_testing(
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Run mutation testing in parallel across multiple workers."""

def _run_batch_mutation_testing(
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Run mutation testing using batch execution."""
```
