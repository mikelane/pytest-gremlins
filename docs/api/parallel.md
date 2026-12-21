# Parallel Module

The parallel module implements **parallel execution**, the fourth pillar of pytest-gremlins' speed
strategy. Gremlins are distributed across multiple worker processes for faster results on
multi-core machines.

## Overview

Sequential execution:

```text
1000 gremlins x 50ms = 50 seconds (1 worker)
```

Parallel execution:

```text
1000 gremlins x 50ms / 8 workers = 6.25 seconds
```

The mutation switching architecture makes parallelization safe because each worker operates
independently with its own `ACTIVE_GREMLIN` environment variable.

## Module Imports

The parallel package does not re-export its classes from `__init__.py`.
Import directly from the submodules:

```python
from pytest_gremlins.parallel.pool import WorkerPool, WorkerResult
from pytest_gremlins.parallel.pool_config import PoolConfig
from pytest_gremlins.parallel.persistent_pool import PersistentWorkerPool
from pytest_gremlins.parallel.batch_executor import BatchExecutor
from pytest_gremlins.parallel.aggregator import ResultAggregator
from pytest_gremlins.parallel.distribution import (
    DistributionStrategy,
    RoundRobinDistribution,
    WeightedDistribution,
)
```

---

## WorkerPool

Basic worker pool using `ProcessPoolExecutor`.

::: pytest_gremlins.parallel.pool.WorkerPool
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - max_workers
        - timeout
        - submit
        - shutdown

### WorkerPool Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `max_workers` | `int \| None` | CPU count | Number of worker processes |
| `timeout` | `int` | `30` | Timeout per gremlin (seconds) |
| `grace_seconds` | `float` | `10.0` | Time past `timeout` before the gremlin's worker is killed |
| `worker_target` | `Callable \| None` | `None` | Function a worker runs for one gremlin; tests replace it |

### Usage Example

```python
from concurrent.futures import as_completed
from pytest_gremlins.parallel.pool import WorkerPool

with WorkerPool(max_workers=4, timeout=30) as pool:
    futures = {}

    for gremlin_id in ['pricing_685a_g001', 'pricing_685a_g002', 'pricing_685a_g003']:
        future = pool.submit(
            gremlin_id=gremlin_id,
            test_command=['pytest', '-x', 'tests/'],
            rootdir='/path/to/project',
            instrumented_dir='/tmp/instrumented',
            env_vars={},
        )
        futures[future] = gremlin_id

    for future in as_completed(futures):
        result = future.result()
        print(f'{result.gremlin_id}: {result.status.value}')
```

---

## WorkerResult

Result from a worker process (serializable for multiprocessing).

::: pytest_gremlins.parallel.pool.WorkerResult
    options:
      show_root_heading: true
      show_source: true

### WorkerResult Attributes

| Attribute | Type | Description |
|-----------|------|-------------|
| `gremlin_id` | `str` | ID of the tested gremlin |
| `status` | `GremlinResultStatus` | ZAPPED, SURVIVED, TIMEOUT, or ERROR |
| `killing_test` | `str \| None` | Test that killed the gremlin |
| `execution_time_ms` | `float \| None` | Execution time in milliseconds |
| `error_output` | `str` | Captured stderr or exception message when the status is ERROR (default `''`) |

---

## PoolConfig

Configuration for optimized worker pool settings.

::: pytest_gremlins.parallel.pool_config.PoolConfig
    options:
      show_root_heading: true
      show_source: true

### PoolConfig Parameters

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `max_workers` | `int` | CPU count | Number of worker processes |
| `timeout` | `int` | `30` | Timeout per gremlin (seconds) |
| `start_method` | `StartMethod` | `'auto'` | Process start method |
| `warmup` | `bool` | `True` | Pre-warm workers on startup |
| `batch_size` | `int` | `10` | Gremlins per batch |
| `executor` | `str` | `'subprocess'` | Execution strategy, `'auto'` or `'subprocess'` |

### Start Methods

| Method | Description | Platform |
|--------|-------------|----------|
| `'auto'` | Optimal for platform | All |
| `'spawn'` | Fresh interpreter (safest, slowest) | All |
| `'fork'` | Copy parent process (fast, unsafe with threads) | Unix |
| `'forkserver'` | Fork from pre-warmed server (recommended) | Unix |

### Usage Example

```python
from pytest_gremlins.parallel.pool_config import PoolConfig

# Create optimized configuration
config = PoolConfig(
    max_workers=8,
    timeout=60,
    start_method='forkserver',
    warmup=True,
    batch_size=20,
)

# Get multiprocessing context
ctx = config.get_mp_context()
print(ctx.get_start_method())  # 'forkserver'
```

### get_optimal_start_method

::: pytest_gremlins.parallel.pool_config.get_optimal_start_method
    options:
      show_root_heading: true
      show_source: true

---

## PersistentWorkerPool

Optimized worker pool that keeps workers alive across multiple gremlin tests.

::: pytest_gremlins.parallel.persistent_pool.PersistentWorkerPool
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - from_config
        - max_workers
        - timeout
        - config
        - is_running
        - is_warmed_up
        - warmup_completed_count
        - submit
        - submit_batch

### Why Persistent Workers?

Persistent workers keep worker processes alive across gremlin tasks, so the worker processes themselves
are created once instead of once per task. This does not reduce the number of test subprocesses: each gremlin
still runs in its own subprocess, including gremlins submitted through `submit_batch`.

### Usage Example

```python
from pytest_gremlins.parallel.pool_config import PoolConfig
from pytest_gremlins.parallel.persistent_pool import PersistentWorkerPool

config = PoolConfig(max_workers=4, warmup=True, start_method='forkserver')
pool = PersistentWorkerPool.from_config(config)

with pool:
    # Workers are warmed up
    print(f'Warmed up: {pool.is_warmed_up}')

    # Submit individual gremlins
    future = pool.submit(
        gremlin_id='pricing_685a_g001',
        test_command=['pytest', '-x'],
        rootdir='/project',
        instrumented_dir='/tmp/inst',
        env_vars={},
    )
    result = future.result()

    # Or submit a batch (one worker task; still one subprocess per gremlin)
    batch_future = pool.submit_batch(
        gremlin_ids=['pricing_685a_g002', 'pricing_685a_g003', 'pricing_685a_g004'],
        test_command=['pytest', '-x'],
        rootdir='/project',
        instrumented_dir='/tmp/inst',
        env_vars={},
    )
    batch_results = batch_future.result()
```

---

## BatchExecutor

Coordinates batch execution of gremlin tests: gremlins are grouped into batches,
each handed to a worker as one task.

::: pytest_gremlins.parallel.batch_executor.BatchExecutor
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - from_config
        - batch_size
        - max_workers
        - config
        - partition
        - execute
        - execute_batches

### Why Batch Execution?

Batching groups gremlins into worker tasks. It does not reduce subprocesses: the plugin's batch path
still starts one bootstrap subprocess per gremlin. Making a batch share one subprocess was the subject of
[#538](https://github.com/mikelane/pytest-gremlins/issues/538) (closed; its follow-ups are tracked separately).

```text
100 gremlins, batch_size=10 = 10 worker tasks
100 gremlins = still 100 subprocesses
```

### Usage Example

```python
from pytest_gremlins.parallel.pool_config import PoolConfig
from pytest_gremlins.parallel.batch_executor import BatchExecutor

config = PoolConfig(max_workers=4, batch_size=20, warmup=True)
executor = BatchExecutor.from_config(config)

# Partition gremlins into batches
gremlin_ids = [f'pricing_685a_g{i:03d}' for i in range(1, 101)]
batches = executor.partition(gremlin_ids)
print(f'{len(batches)} batches of {executor.batch_size}')

# Execute all gremlins
results = executor.execute(
    gremlin_ids=gremlin_ids,
    test_command=['pytest', '-x', 'tests/'],
    rootdir='/path/to/project',
    instrumented_dir='/tmp/instrumented',
    env_vars={},
)

for result in results:
    print(f'{result.gremlin_id}: {result.status.value}')
```

---

## Lightweight Runner (Disabled)

The lightweight runner is disabled in v1.10.1: the runner script is no longer written, so
`build_lightweight_command` always returns `None` and every gremlin runs through the pytest
bootstrap. The pieces below remain, unused, as groundwork for the redesign spiked in
[#538](https://github.com/mikelane/pytest-gremlins/issues/538) (closed). See
[Parallel Execution](../architecture/parallelization.md#the-lightweight-runner-is-disabled).

- `pytest_gremlins.parallel.runner_eligibility.is_lightweight_safe(item)` decides whether a
  collected `pytest.Item` could be run as a bare call.
- `pytest_gremlins.parallel.lightweight.LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE` (`70`) is the exit
  code the runner uses to abstain; result mapping treats it as `ERROR`.

## ResultAggregator

Thread-safe collection of results with progress tracking.

::: pytest_gremlins.parallel.aggregator.ResultAggregator
    options:
      show_root_heading: true
      show_source: true

### ResultAggregator Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `add_result(result)` | `None` | Add a worker result |
| `add_error(gremlin_id, error)` | `None` | Record an error |
| `get_results()` | `list[WorkerResult]` | Get all results (sorted) |
| `get_progress()` | `tuple[int, int]` | Get (completed, total) |

### ResultAggregator Properties

| Property | Type | Description |
|----------|------|-------------|
| `total_gremlins` | `int` | Total gremlins to test |
| `completed` | `int` | Completed count |
| `zapped_count` | `int` | Zapped gremlins |
| `survived_count` | `int` | Survived gremlins |
| `timeout_count` | `int` | Timed out gremlins |
| `error_count` | `int` | Error gremlins |
| `progress_percentage` | `float` | Progress (0.0 to 100.0) |

### Usage Example

```python
from pytest_gremlins.parallel.aggregator import ResultAggregator
from pytest_gremlins.parallel.pool import WorkerResult
from pytest_gremlins.reporting.results import GremlinResultStatus

aggregator = ResultAggregator(total_gremlins=100)

# Add results as they arrive
aggregator.add_result(WorkerResult(
    gremlin_id='pricing_685a_g001',
    status=GremlinResultStatus.ZAPPED,
    killing_test='test_boundary',
))

# Progress reporting
completed, total = aggregator.get_progress()
print(f'Progress: {completed}/{total} ({aggregator.progress_percentage:.1f}%)')

# Final results
results = aggregator.get_results()
print(f'Zapped: {aggregator.zapped_count}')
print(f'Survived: {aggregator.survived_count}')
```

---

## Distribution Strategies

Strategies for distributing gremlins across workers.

!!! note "The plugin does not use these strategies"
    Nothing in the plugin calls `RoundRobinDistribution` or `WeightedDistribution`. `WorkerPool` submits each
    gremlin to a shared process pool, and idle workers pull the next one. The classes are a library API you can
    call yourself.

### DistributionStrategy Protocol

::: pytest_gremlins.parallel.distribution.DistributionStrategy
    options:
      show_root_heading: true
      show_source: true

### RoundRobinDistribution

Simple round-robin assignment.

::: pytest_gremlins.parallel.distribution.RoundRobinDistribution
    options:
      show_root_heading: true
      show_source: true

```python
from pytest_gremlins.instrumentation import transform_source
from pytest_gremlins.parallel.distribution import RoundRobinDistribution, WeightedDistribution

# Five comparison gremlins to distribute
source = 'a = x > 1\nb = x < 2\nc = x == 3\nd = x != 4\ne = x >= 5\n'
gremlins, _ = transform_source(source, 'm.py')
g0, g1, g2, g3, g4 = gremlins[:5]


def short_ids(buckets):
    return [[g.gremlin_id.rsplit('_', 1)[-1] for g in bucket] for bucket in buckets]


buckets = RoundRobinDistribution().distribute([g0, g1, g2, g3, g4], num_workers=3)
print(short_ids(buckets))
```

Output:

```text
[['g001', 'g004'], ['g002', 'g005'], ['g003']]
```

Worker 0 gets the first and fourth gremlins, worker 1 the second and fifth, worker 2 the third.

### WeightedDistribution

Assigns each gremlin to the worker with the lowest running total of test counts.

::: pytest_gremlins.parallel.distribution.WeightedDistribution
    options:
      show_root_heading: true
      show_source: true

`test_counts` maps a gremlin id to the number of tests that cover it. Continue the example above:

```python
test_counts = {
    g0.gremlin_id: 100,  # Heavy
    g1.gremlin_id: 100,  # Heavy
    g2.gremlin_id: 10,   # Light
    g3.gremlin_id: 10,   # Light
}

buckets = WeightedDistribution().distribute([g0, g1, g2, g3], num_workers=2, test_counts=test_counts)
print(short_ids(buckets))
```

Output:

```text
[['g001', 'g003'], ['g002', 'g004']]
```

Each worker gets one heavy and one light gremlin, so both carry 110 tests.

---

## CLI Integration

Enable parallel execution via command line:

```bash
# Enable parallel execution (auto-detect workers)
pytest --gremlins --gremlin-parallel

# Specify worker count
pytest --gremlins --gremlin-parallel --gremlin-workers=8

# Enable batch mode
pytest --gremlins --gremlin-batch

# Customize batch size
pytest --gremlins --gremlin-batch --gremlin-batch-size=20

# Batch mode with 8 workers
pytest --gremlins --gremlin-batch --gremlin-workers=8 --gremlin-batch-size=20
```

Batch mode takes precedence over parallel mode. With `--gremlin-batch`, `--gremlin-parallel` has no effect, and
`--gremlin-workers` sets how many batch workers run at once (the default is the CPU count). Batch mode runs every
gremlin against the union of the tests covering any gremlin in the run, while parallel mode runs each gremlin against
only its own covering tests. Adding `--gremlin-batch` to a parallel run therefore does not make it faster and can
make it slower.

---

## Performance Comparison

| Mode | Subprocess Calls | Overhead | Best For |
|------|-----------------|----------|----------|
| Sequential | 1 per gremlin | High | Small projects |
| Parallel | 1 per gremlin | High (but concurrent) | Multi-core, many gremlins |
| Batch | 1 per gremlin | High (but concurrent) | Fewer, larger worker tasks |
| Parallel + Batch | Same as Batch | Same as Batch | Nothing: batch mode runs and `--gremlin-parallel` is ignored |

### Example Timings

```text
Project: 1000 gremlins, 8 CPU cores, 600ms per gremlin run

Sequential:                     1000 x 600ms = 600 seconds
Parallel (8 workers):           1000 x 600ms / 8 = 75 seconds
Batch (size=10, 8 workers):     1000 x 600ms / 8 = 75 seconds, usually more
```

Batch mode starts the same 1000 subprocesses as parallel mode on the same 8 workers, so at 600ms per run it also
takes about 75 seconds, and usually longer: every gremlin runs the union of the tests covering any gremlin in the run,
not just its own covering tests.

---

## Best Practices

1. **Use forkserver on Unix** - Fastest subprocess creation
2. **Enable warmup** - Reduces latency on first batch
3. **Prefer parallel mode to batch mode** - Batch mode runs each gremlin against the union of covering tests
4. **Tune batch size** - It sets how many gremlins one worker task covers; keep at least as many batches as
   workers so no worker sits idle. All results arrive together when the last batch finishes, whatever the size
5. **Match workers to cores** - No benefit beyond physical cores
6. **Monitor timeouts** - Increase if legitimate tests are timing out
