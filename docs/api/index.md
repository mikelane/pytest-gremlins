# API Reference

This section describes how pytest-gremlins is built, module by module. Only `pytest_gremlins.api` is a supported
public API; see [Python API](../guide/api.md) and the [Compatibility Policy](../guide/compatibility.md). Every other
module here is internal and can change in any release.

pytest-gremlins is a fast-first mutation testing plugin for pytest.

## Architecture Overview

pytest-gremlins achieves speed through four architectural pillars:

| Pillar | Module | Description |
|--------|--------|-------------|
| Mutation Switching | `instrumentation` | Instrument code once, toggle mutations via environment variable |
| Coverage-Guided Selection | `coverage` | Run only tests that cover the mutated code |
| Incremental Analysis | `cache` | Skip unchanged code/tests on subsequent runs |
| Parallel Execution | `parallel` | Distribute gremlins across worker processes |

## Module Map

<!-- cspell:ignore prescan -->

```text
pytest_gremlins/
├── __init__.py           # Package info, version
├── config.py             # Configuration loading
├── plugin.py             # pytest plugin hooks
├── api.py                # The supported Python API (see the Python API guide)
├── _api_plugin.py        # Private plumbing behind api.run
├── recording.py          # Holds cache writes until api.run's review callback decides
├── addopts.py            # Splits PYTEST_ADDOPTS and addopts strings
├── argument_files.py     # Expands @file command-line arguments
├── ast_copy.py           # Iterative AST copy of any depth
├── control_run.py        # Unmutated control run of the gremlin subprocess
├── gremlins_options.py   # Strips plugin options from the pre-scan
├── node_id_args.py       # Reads node ids from a file in the child
├── node_id_file.py       # Hands node ids to a child through a file
├── notices.py            # Warnings that must reach the terminal
├── process_tree.py       # Ends a timed-out test's whole process tree
├── rerun_options.py      # Carries rerunfailures settings to subprocesses
├── rootdir_mismatch.py   # Stops early when the rootdir cannot resolve
├── verdicts.py           # Turns subprocess outcomes into verdicts
├── _typing_compat.py     # Typing helpers across Python versions
├── xdist_options.py      # Strips xdist options from subprocesses
│
├── operators/            # Mutation operators
│   ├── protocol.py       # GremlinOperator protocol
│   ├── entry_points.py   # Third-party operators from entry points
│   ├── registry.py       # Operator registration
│   ├── defaults.py       # Built-in operator list
│   ├── arithmetic.py     # +, -, *, / mutations
│   ├── boolean.py        # and/or, True/False mutations
│   ├── boundary.py       # Off-by-one mutations
│   ├── comparison.py     # <, <=, >, >= mutations
│   └── return_value.py   # Return statement mutations
│
├── instrumentation/      # AST transformation
│   ├── gremlin.py        # Gremlin dataclass
│   ├── transformer.py    # AST transformer
│   ├── switcher.py       # Environment-based switching
│   ├── finder.py         # Mutation point finder
│   ├── origin_finder.py  # Import hook that serves instrumented source
│   ├── spawn_hook.py     # Gives spawned child interpreters the import hook
│   └── pragma.py         # Pardon pragma parsing
│
├── coverage/             # Coverage-guided selection
│   ├── mapper.py         # Line-to-test mapping
│   ├── collector.py      # Coverage data collection
│   ├── context_plugin.py # Coverage.py dynamic context plugin
│   ├── nodeid_markers.py # Strips size markers from node IDs
│   ├── prescan_main.py   # Entry point of the coverage pre-scan
│   ├── prescan_shards.py # Divides node ids among pre-scan shards
│   ├── sharded_prescan.py# Runs the pre-scan as several processes
│   ├── subprocess_bootstrap.py# Self-bootstrapping context plugin
│   ├── selector.py       # Test selection
│   ├── prioritized_selector.py  # Prioritized selection
│   └── types.py          # Coverage type definitions
│
├── cache/                # Incremental analysis
│   ├── hasher.py         # Content hashing
│   ├── store.py          # SQLite result cache
│   ├── incremental.py    # Cache coordinator
│   ├── versions.py       # Fingerprint of the installed code
│   ├── periodic_flush.py # Flush policy for long runs
│   └── types.py          # Cache type definitions
│
├── parallel/             # Parallel execution
│   ├── pool.py           # Worker pool
│   ├── pool_config.py    # Pool configuration
│   ├── persistent_pool.py # Persistent workers
│   ├── batch_executor.py # Batch execution
│   ├── exit_codes.py     # Bootstrap subprocess exit codes
│   ├── worker_kill.py    # Kills a hung worker and its children
│   ├── lightweight.py    # Lightweight runner command builder
│   ├── runner_eligibility.py# Which tests the lightweight runner judges
│   └── aggregator.py     # Result aggregation
│
└── reporting/            # Result reporting
    ├── results.py        # GremlinResult dataclass
    ├── score.py          # MutationScore aggregation
    ├── console.py        # Terminal output
    ├── html.py           # HTML reports
    ├── json_reporter.py  # JSON reports
    ├── percent_format.py # Rounds displayed percentages down
    ├── diff.py           # Source diff generation
    ├── history.py        # Run history tracking
    ├── sonarqube_export.py  # SonarQube export
    ├── stryker_export.py    # Stryker Dashboard export
    └── types.py          # Reporting type definitions
```

## Quick Navigation

### Core Plugin

- [Plugin Module](plugin.md) - pytest hooks and session management
- [Configuration](plugin.md#configuration) - Loading config from pyproject.toml

### Mutation Operators

- [Operators Module](operators.md) - All mutation operators
  - [GremlinOperator Protocol](operators.md#protocol)
  - [OperatorRegistry](operators.md#registry)
  - [Built-in Operators](operators.md#built-in-operators)

### Instrumentation

- [Instrumentation Module](instrumentation.md) - AST transformation and switching
  - [Gremlin Dataclass](instrumentation.md#gremlin)
  - [Source Transformation](instrumentation.md#transformer)
  - [Origin Finder](instrumentation.md#origin-finder)

### Coverage

- [Coverage Module](coverage.md) - Coverage-guided test selection
  - [CoverageMap](coverage.md#coveragemap)
  - [TestSelector](coverage.md#testselector)
  - [PrioritizedSelector](coverage.md#prioritizedselector)

### Cache

- [Cache Module](cache.md) - Incremental analysis caching
  - [ContentHasher](cache.md#contenthasher)
  - [ResultStore](cache.md#resultstore)
  - [IncrementalCache](cache.md#incrementalcache)

### Parallel Execution

- [Parallel Module](parallel.md) - Worker pools and batch execution
  - [WorkerPool](parallel.md#workerpool)
  - [PersistentWorkerPool](parallel.md#persistentworkerpool)
  - [BatchExecutor](parallel.md#batchexecutor)

### Reporting

- [Reporting Module](reporting.md) - Result presentation
  - [GremlinResult](reporting.md#gremlinresult)
  - [MutationScore](reporting.md#mutationscore)
  - [Reporters](reporting.md#reporters)
  - [SonarQubeExporter](reporting.md#sonarqubeexporter)
  - [StrykerExporter](reporting.md#strykerexporter)

## Domain Language

pytest-gremlins uses a playful "gremlins" theme throughout its API:

| Traditional Term | Gremlin Term | Description |
|------------------|--------------|-------------|
| Original code | **Mogwai** | The innocent, unmutated code |
| Mutant | **Gremlin** | A mutation injected into code |
| Kill mutant | **Zap** | Test catches the mutation |
| Surviving mutant | **Survivor** | Test gap found |
| Start mutation testing | **Feed after midnight** | Enable with `--gremlins` |

## Quick Start Example

```python
# Run mutation testing from command line
# pytest --gremlins

# Programmatic access to operators. This registry is local to this script:
# pytest --gremlins reads only get_default_registry(), so it never sees it.
from pytest_gremlins.operators import OperatorRegistry, ComparisonOperator

registry = OperatorRegistry()
registry.register(ComparisonOperator)

# Transform source code with the operators from this registry
from pytest_gremlins.instrumentation import transform_source

source = '''
def is_adult(age):
    return age >= 18
'''
gremlins, tree = transform_source(source, 'example.py', operators=registry.get_all())
print(f'Found {len(gremlins)} gremlins')

# Work with results
from pytest_gremlins.reporting import MutationScore, GremlinResultStatus

# score = MutationScore.from_results(results)
# print(f'Mutation score: {score.percentage:.1f}%')
```

## Package Info

::: pytest_gremlins
    options:
      show_root_heading: true
      show_source: false
      members:
        - __version__
