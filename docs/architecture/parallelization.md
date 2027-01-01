# Parallel Execution

Parallel execution is the fourth pillar of pytest-gremlins' speed architecture. By
running gremlins on several worker processes at once, we cut wall-clock time with the CPU cores you have.

## The Problem: Sequential Bottleneck

Even with mutation switching, coverage guidance, and caching, sequential execution has limits. Each gremlin costs
at least one pytest subprocess start (several hundred milliseconds in the
[measured runs](../performance/runner-redesign-spike.md)) plus its tests, so the time grows with the gremlin count:

```text
1,000 gremlins x 1 second average per gremlin = 1,000 seconds = 16+ minutes
```

The 1 second is an illustration, not a measurement. Modern machines have many CPU cores sitting idle during
sequential execution. Parallel execution puts them to work.

## How It Works

pytest-gremlins runs gremlins on a pool of worker processes that pull from one shared queue:

```mermaid
graph TB
    subgraph "Main Process"
        QUEUE["Gremlin Queue"]
        RESULTS["Result Collector"]
    end

    subgraph "Worker Pool"
        W1["Worker 1"]
        W2["Worker 2"]
        W3["Worker 3"]
        W4["Worker 4"]
    end

    QUEUE -->|"next gremlin"| W1
    QUEUE -->|"next gremlin"| W2
    QUEUE -->|"next gremlin"| W3
    QUEUE -->|"next gremlin"| W4

    W1 -->|"results"| RESULTS
    W2 -->|"results"| RESULTS
    W3 -->|"results"| RESULTS
    W4 -->|"results"| RESULTS
```

### Worker Assignment

Each worker takes one gremlin at a time. For that gremlin it starts a new pytest subprocess with `ACTIVE_GREMLIN`
set in the subprocess environment, waits for the verdict, then takes the next gremlin:

```python
# One worker, sketched
for gremlin in queue:
    env = {**os.environ, "ACTIVE_GREMLIN": gremlin.id}
    run_pytest_subprocess(selected_tests(gremlin), env=env)
```

Workers share the same instrumented sources but set different environment variables. This is why
mutation switching is essential - without it, workers would fight over file modifications.

A `--gremlin-batch` batch groups gremlins for dispatch, but each gremlin still gets its own subprocess.

### Result Collection

Each worker returns a `WorkerResult` dataclass of plain values (the gremlin id, its status such as zapped,
survived, timeout or error, the killing test and timing). The main process collects them as futures complete.

## Why Mutation Switching Enables This

Traditional mutation testing cannot parallelize easily:

```mermaid
sequenceDiagram
    participant W1 as Worker 1
    participant FS as Filesystem
    participant W2 as Worker 2

    W1->>FS: Write mutation to file
    W2->>FS: Write different mutation to file
    Note over FS: CONFLICT!
    W1->>FS: Read file (sees W2's mutation!)
```

With mutation switching, there is no conflict:

```mermaid
sequenceDiagram
    participant W1 as Worker 1
    participant CODE as Instrumented Code
    participant W2 as Worker 2

    W1->>W1: Set ACTIVE_GREMLIN=calculator_93c8_g001
    W2->>W2: Set ACTIVE_GREMLIN=calculator_93c8_g002
    W1->>CODE: Execute (reads calculator_93c8_g001 path)
    W2->>CODE: Execute (reads calculator_93c8_g002 path)
    Note over CODE: No conflict! Each sees its own mutation
```

Each worker:

- Reads the same instrumented code
- Sets its own environment variable
- Executes its own mutation path
- Reports its own results

No locks. No file copies. No coordination needed.

## Implementation Details

### Process Pool

pytest-gremlins wraps Python's `ProcessPoolExecutor` in `WorkerPool` (`pytest_gremlins.parallel.pool`). The plugin
submits one job per gremlin and collects results as they finish. This sketch shows the shape, not the code:

```python
with WorkerPool(max_workers=workers) as pool:
    futures = [pool.submit(gremlin) for gremlin in gremlins]
    for future in as_completed(futures):
        results.append(future.result())  # a WorkerResult
```

### Worker Start-up

A pool worker is a plain Python process that waits for jobs. It does not import your instrumented modules or warm
anything up. Each job starts a fresh pytest subprocess that bootstraps pytest, installs the import finder for the
instrumented sources and runs the selected tests (see
[The Gremlin Execution Loop](gremlin-execution-loop.md)). So the start-up cost is paid once per gremlin.

### Load Balancing

Assignment is dynamic. All gremlins go onto the executor's shared queue, and each worker takes the next one when it
finishes its current gremlin. A worker that draws a slow gremlin falls behind while the others keep pulling work, so
no worker sits idle while another holds a long list. There are no precomputed per-worker lists.

### Communication

Each job returns a `WorkerResult` (`pytest_gremlins.parallel.pool`) through the executor's result future. The pool
also sends a small start report over a queue when a worker begins a gremlin, which is how it detects a worker that
hangs.

## The Lightweight Runner Is Disabled

Every gremlin runs its tests through the real pytest bootstrap. Earlier releases routed
gremlins to a lightweight runner that imported the test module and called the test function
directly, without starting pytest. That is only faithful for a test that needs nothing from
pytest, and it fabricated verdicts for async, parametrized and fixture-taking tests, for tests
that depend on `conftest.py` imports or `pytest_configure` hooks, and for tests that import
helpers from pytest's `sys.path` (the test file's directory or an ini `pythonpath`). Gating
which tests it may judge kept leaking cases, so it is off in v1.10.1. The redesign
([#538](https://github.com/mikelane/pytest-gremlins/issues/538), closed) produced a spike whose follow-ups are
[#802](https://github.com/mikelane/pytest-gremlins/issues/802),
[#803](https://github.com/mikelane/pytest-gremlins/issues/803) and
[#804](https://github.com/mikelane/pytest-gremlins/issues/804), all open. See the
[runner redesign spike](../performance/runner-redesign-spike.md). Plain suites are slower as a
result (roughly 5x in one measurement), in exchange for verdicts that come from pytest itself.

The eligibility predicate (`is_lightweight_safe`), the runner script generator and the
`70` "cannot verify" exit code are kept, unused, as groundwork for that redesign.

### Fork and in-process executors were removed

`--gremlin-executor=fork` and `--gremlin-executor=inprocess` fail at startup with a usage error
(exit code 4) that names the value you passed and points to `--gremlin-executor=subprocess`, the
default. They toggled a flag in the pytest process, whose modules are never instrumented, so they
did not run the mutated code and could report every gremlin as a survivor. They were removed in
[#532](https://github.com/mikelane/pytest-gremlins/issues/532) (closed), along with the `ForkExecutor` and
`InProcessExecutor` classes. A faster per-gremlin path, if one ships, will come from the open follow-ups
[#803](https://github.com/mikelane/pytest-gremlins/issues/803) and
[#804](https://github.com/mikelane/pytest-gremlins/issues/804).

### Code that runs in `multiprocessing` spawn children

A child started with the `spawn` (or `forkserver`) start method is a fresh interpreter, so it never
inherits the import finder the bootstrap installed in the test process. Before #604 it ran the original
code, and a gremlin that only that child exercised was reported SURVIVED even when the tests caught it.

Each gremlin's test run sets three environment variables, and a spawned child inherits all of them:

- `PYTEST_GREMLINS_SOURCES_FILE`, the path to the instrumented sources.
- `ACTIVE_GREMLIN`, the gremlin under test.
- `PYTHONPATH`, with a `spawn_hook` directory prepended to whatever was there. That directory holds one
  file, `sitecustomize.py`, which installs the same finder at interpreter start-up. Python imports only
  the first `sitecustomize` it finds on `sys.path`, so the hook shadows any of yours (coverage.py's
  subprocess measurement can use one); it therefore finds and runs the next one itself. The directory
  holds nothing else, so no other file from the gremlin temp directory becomes importable.

The hook serves only an interpreter of the same implementation and `(major, minor)` version as the one that
wrote the sources, which the generated `sitecustomize.py` embeds. The shipped trees are pickled ASTs, and
another version cannot read them. So a test that starts, say, `python3.11` from a 3.14 suite gets the
original code in that child, silently, exactly as in the control run: at worst a false SURVIVED, never a
false ZAPPED. As a second line of defense the loader falls back to the shipped source text whenever it cannot
unpickle a tree.

The part of the hook that runs before that version check, and its chaining to your own `sitecustomize`, parse
and run on every interpreter from Python 2.7 up. The finder's source does not (it evaluates `X | None` at
import), so the hook carries it as a string and compiles it only after the check passes. An older interpreter
such as Python 3.9 therefore starts cleanly: nothing on its stderr, and your `sitecustomize` still runs
once.

If the hook cannot install the finder (for example, the sources file is missing or unreadable), the child
still starts, so your tests are not hidden behind a start-up failure. It prints a `pytest-gremlins:` warning
and a traceback on stderr, and that child runs the original code.

Limitation: `-E` and `-I` make an interpreter ignore `PYTHONPATH`, and `-S` skips the `site` import that
loads `sitecustomize`, so a child started with any of them still runs the original code.

### Cached results

The incremental cache key includes a runner fidelity version (`rf23`), so verdicts cached by
v1.9.0 or by interim builds, which used the lightweight runner, are recomputed once after upgrading.
So are timeouts cached before they were confirmed against the unmutated tests (#565).
So are verdicts cached while instrumented modules had no `__file__` (#525), when target code that read it
failed under every gremlin.
So are verdicts cached under keys that ignored the project source files a gremlin's tests import (#1302).
So are verdicts cached while doctest gremlins errored because `--doctest-modules` typed on the command line
never reached gremlin runs, and while doctest ini settings set by `-o` or `-c` never
reached them, which cached every gremlin as ZAPPED (#594). Those settings now key the cache too.
So are verdicts cached before the key covered the `conftest.py` files between the rootdir and each covering
test (#702). Editing one of them is now a cache miss for the gremlins that test covers. A gremlin whose selected
test cannot be matched to a node id is never cached.
So are verdicts cached for gremlins in a package `__init__.py` (#591), which were never activated and so
were all cached as SURVIVED.
So are verdicts cached while instrumented files were registered under a module name guessed from
`sys.path` and `pythonpath` (#597). When the guess differed from the name the tests imported, the
instrumented code never loaded and that file's gremlins were all cached as SURVIVED.
So are verdicts cached while a `conftest.py` or a file matching `python_files` was never instrumented (#603),
because pytest's assertion-rewrite hook served it ahead of the gremlin finder; that file's gremlins were all
cached as SURVIVED.
So are verdicts cached while code that ran in a `multiprocessing` `spawn` child was never instrumented (#604);
a gremlin only that child exercised was cached as SURVIVED.
A session that loads the pytester plugin adds a `pytester-615` part to the key, whether it loads it with
`-p pytester`, `-p _pytest.pytester`, `pytest_plugins` in a `conftest.py`, `PYTEST_PLUGINS` or `addopts`.
Before #615 was fixed, an in-process pytester session (`runpytest()`, `inline_run()`) served an instrumented target
uninstrumented through its own assertion-rewrite hook, and a gremlin only such a test exercised was cached as
SURVIVED. Those sessions get one cache miss. Sessions that never load pytester keep their cache (#891).
The key also carries the interpreter's optimize level, read from `PYTHONOPTIMIZE` the way CPython reads it (#613),
so a verdict reached with `assert` statements stripped is never served to a run that keeps them.
So are verdicts cached while instrumented modules were compiled under their module name (#563), when a
test that looked up source (`inspect.getsource`) failed under every gremlin and was cached as ZAPPED.
So are verdicts cached when a gremlin subprocess that crashed outside a test, such as a plugin that could
not register during pytest startup, was scored ZAPPED (#656); it is now an ERROR.
So are verdicts cached before the key carried the rerun budget (#671); a kill reached without reruns was
served to a run that reruns flaky tests whenever both settings scaled to the same timeout.
So are all verdicts cached before gremlin runs were given the config file your session read (#1023). A gremlin
run used to look for a config file starting from the tests it ran, so it could read a nested `pytest.ini` your
session never read, with its own rerun count, `xfail_strict` or `filterwarnings`, and could skip a `conftest.py`
above that file. Which projects were affected depends on where their tests sit, so every project misses the cache
once after upgrading.
So are all verdicts cached before the key carried the active operator sequence (#789). Gremlin ids are
sequential per sequence, so a verdict cached by a run with `--gremlin-operators=boolean` sat under the key a
default run uses for a different mutation. Every project misses the cache once after upgrading.
Gremlins whose mutant stopped the suite from loading (a conftest import error, a test module that
failed to collect, or a changed parametrize id) are recorded as ZAPPED with the killing test
`<collection>`; ones cached as ERROR before that change are recomputed too.

Verdicts are not cached in these cases, so fixing the cause never replays stale errors from a warm cache:

- while load failures are unattributable (the unmutated suite cannot load in the gremlin subprocess)
- after a kill is downgraded to ERROR because the gremlin's own unmutated selection fails to load
- after a timeout is downgraded to ERROR because the unmutated selection takes more than half the
  limit, or times out
- when a parallel gremlin is scored ERROR because its worker could not be launched or crashed, for example
  when it was killed for running out of memory (`BrokenProcessPool`). Its tests never ran, so the next run
  tests it again (#981)

## Configuration

### Number of Workers

Use `--gremlin-parallel` to enable parallel mode. Pass `--gremlin-workers=N` to pin the worker count (implies `--gremlin-parallel`):

```bash
pytest --gremlins --gremlin-parallel        # use all CPU cores
pytest --gremlins --gremlin-workers=4       # use 4 workers
```

### Worker Timeout

Each gremlin's test run has a per-mutant timeout: 30 seconds by default, set with
`--gremlin-mutant-timeout` or `mutant_timeout` (1-86400), and scaled up when
pytest-rerunfailures reruns are configured. A gremlin that exceeds it in the pool is re-run
alone first, since the timeout may have come from contention with other workers. A timeout
that repeats counts as `TIMEOUT` (a kill) only when the gremlin's tests, run without the
mutant, finish within half the timeout. Otherwise the gremlin is reported as `ERROR`. See
[Error: Test timeout exceeded](../guide/troubleshooting.md#error-test-timeout-exceeded).

Every test run (gremlin, timeout confirmation, control run and coverage pre-scan) starts in its own process
group (`start_new_session` on POSIX, `CREATE_NEW_PROCESS_GROUP` on Windows). On a timeout or an interrupt the
whole group is ended, so children of a timed-out test do not pile up, and reading the output afterwards is bounded
so a stray process holding the pipes cannot stall a worker. This lives in `pytest_gremlins.process_tree`.

The shards of the sharded coverage pre-scan follow the same contract: each starts in its own session and is
registered, a timeout or an interrupt kills its whole tree, and a SIGTERM to the pytest process ends them too.

Because a command in its own session no longer shares the caller's process group, signals sent to that group do not
reach it. `process_tree` keeps a registry of the live commands, each recorded with the process that started it, and
ends them in these cases:

- A SIGTERM to a pool worker (the pool initializer installs a handler): the worker ends its commands, then terminates
  as SIGTERM would.
- A SIGTERM to the pytest process from the coverage pre-scan until the last gremlin has run (main thread only;
  the previous handler is called afterwards, or the default action runs, and is restored when the run ends).
  It ends the main process's own commands, then sends SIGTERM to its child processes (the pool workers) and waits up
  to 2 seconds for them to end theirs and exit, so under `--gremlin-parallel` no worker's command runs on. SIGINT
  stays with pytest.
- Where SIGTERM is ignored (`SIG_IGN`), nothing is installed and no command is ended: the caller asked for the signal
  to have no effect, and a run is not turned into an error result that could be cached.
- An interrupt while control runs execute in a thread pool, and interpreter exit: every command still running is ended.

A SIGINT or SIGTERM that arrives between a command being started and being recorded in the registry is held back.
While `run_bounded` starts a command, it swaps the process's Python-level SIGINT and SIGTERM handlers for ones that
only record the signal. Right after the command is registered, and inside the guard that kills and reaps it, the
original handlers are put back and each recorded signal is delivered to them. If a handler raises, the command is
killed and reaped as for any other interrupt. A pool worker calls `run_bounded` on its own main thread, so its
commands get this protection too.

The swap is not a signal mask. Blocking SIGTERM around the start would be inherited by the command (a signal mask
survives `exec`), so its own SIGTERM would stop working. Handlers are reset by `exec`, so the swapped signals
start at their default dispositions in the command.

The window is still open in three cases, and a signal arriving in it leaves the command running and not recorded:

- `run_bounded` is called off the main thread. Python runs signal handlers only on the main thread, so there is
  nothing to swap.
- The signal's current handler is the default action (`SIG_DFL`). Only handlers written in Python are swapped,
  and the default action terminates the process without running Python code.
- Windows. The swap is skipped there.

A signal set to `SIG_IGN` needs no deferral: it is discarded, so nothing is raised and the command is registered
normally.

SIGKILL cannot be handled, so it is covered by a deadman pipe instead. The first time a process runs a test command it
starts a watchdog helper (`python -I -S`, in its own session) and keeps the write end of the pipe on the helper's stdin.
It tells the watchdog `+pgid` when a command starts and `-pgid` when it has been reaped. The helper blocks reading the
pipe; the pipe reaches end-of-file only when every holder of the write end is gone, and then the helper SIGKILLs each
process group it still knows. The caller can die by SIGKILL of one pid or of its whole group (a CI job timeout,
`timeout -s KILL`), an OOM kill or a crash; the watchdog is not in the caller's group, so it survives all of them.

- The watchdog is a separate process, so it still runs when a mutant keeps the test command inside a C loop that
  holds the GIL (catastrophic regex backtracking). The mutant timeout, enforced by the caller, ends such a command in
  the normal case.
- A forked pool worker closes the copy of its parent's pipe at fork time (`os.register_at_fork`), so a worker that
  outlives a killed main process does not keep the pipe open. Commands and the watchdog are started with
  `close_fds`, so they never hold a write end.
- A watchdog that died is replaced the next time a command starts or ends, and the commands still running are
  handed to the new one, so they stay protected.
- Writing to a watchdog that died raises SIGPIPE, which would kill a process that left it at the default action. On
  macOS the pipe is marked `F_SETNOSIGPIPE`, so the write fails with `BrokenPipeError` instead (macOS delivers the
  signal to the process, not the writing thread, so masking it is not enough). Elsewhere the writing thread blocks
  SIGPIPE for the write, consumes the one it raised and always restores its mask, even when interrupted.
- Each worker process has its own watchdog, so a worker that is killed alone has its commands ended too.
- At a normal exit the pipe is closed and the helper is waited for, so no zombie or `ResourceWarning` is left. A
  forked child closes its copy of the pipe through the file object that owns it and silently drops the helper's process
  handle, which is not its to wait for, so it prints no error or warning either.
- The watchdog is not started on Windows. There the interrupt and exit cleanup still apply, but a hard kill of the
  gremlins process can leave a test run's processes behind.
- A command that starts a process in a session of its own (`setsid`) escapes both the timeout kill and the watchdog.
- The watchdog trusts that a process group id is not reused between the command being reaped and the `-pgid`
  message reaching it, which is microseconds.

## Performance Characteristics

### Scaling

Parallel speedup depends on:

| Factor | Impact |
|--------|--------|
| CPU cores | More workers help until bootstrap or memory limits bind |
| Mutation count | More mutations = better parallelization efficiency |
| Test duration | Longer tests = more overhead hiding |
| Memory | Workers compete for memory bandwidth |

### Actual vs. Ideal Speedup

!!! warning "Projections, not measurements"
    The figures on this page are estimates, not benchmark results. Every gremlin runs in a fresh pytest
    subprocess, so worker start-up and pytest bootstrap are a large share of each gremlin's cost, and they do not
    shrink as you add workers. Measure on your own project, and see
    [Performance Analysis](../performance/profiling-report.md) for measured numbers.

Speedup is below the core count. The gap comes from:

- Subprocess start-up and pytest bootstrap per gremlin
- Result collection overhead
- Memory bandwidth limits
- Uneven gremlin run times

### When Parallelization Helps Most

| Scenario | Speedup |
|----------|---------|
| Many gremlins, slow tests | Largest |
| Few gremlins, fast tests | Minimal (overhead dominates) |
| Memory-heavy tests | Limited by memory bandwidth |
| I/O-bound tests | Good (I/O waits are parallel) |

## Edge Cases

### Worker Crashes

A crash and a hang are handled differently:

- **A worker that crashes or is killed** (for example by the out-of-memory killer) breaks the process pool
  (`BrokenProcessPool`). The gremlin that was running scores ERROR. Its tests never ran, so the verdict is not cached
  and the next run tests it again (#981).
- **A worker that hangs** past the mutant timeout plus a grace period is killed with everything it started, and the
  gremlin scores TIMEOUT. The pool replaces its executor and submits the gremlins that were queued or in flight on the
  other workers again, so their verdicts are unaffected (#976).

### Test Isolation

Tests must be isolated for parallel execution to work:

```python
# GOOD: Isolated test
def test_calculation():
    calc = Calculator()
    assert calc.add(2, 2) == 4

# BAD: Shared state
shared_calc = Calculator()

def test_addition():
    shared_calc.add(2, 2)  # Modifies shared state!
    assert shared_calc.result == 4
```

pytest-gremlins runs each worker with a fresh interpreter, but tests within a worker run
sequentially. Shared state within the test file can cause issues.

### Database Tests

Tests using databases need careful handling:

```python
# Option 1: Separate database per worker
@pytest.fixture
def db():
    db_name = f"test_db_{os.getpid()}"
    return create_database(db_name)

# Option 2: Transaction rollback
@pytest.fixture
def db_session():
    session = create_session()
    yield session
    session.rollback()
```

## pytest-xdist Integration (v1.5.0+)

Since v1.5.0, `--gremlins` and `-n` work together. pytest-gremlins reads the worker count xdist resolved and uses it
as the default for parallel mutation evaluation:

- **The baseline test run** is distributed by xdist as usual.
- **The coverage pre-scan and every gremlin run** strip the xdist options (`-n`, `--dist` and the like) and run
  non-distributed. coverage.py does not trace xdist workers, so a distributed run would record no coverage and
  verdicts would not match a plain run (see `pytest_gremlins.xdist_options`).
- **Mutation evaluation** uses the same worker count, run by pytest-gremlins' own worker pool. Each worker starts a
  subprocess per gremlin with its own `ACTIVE_GREMLIN`, so mutations never interfere.

The practical upside: `-n 4` is all you need for both a distributed baseline run and four mutation workers.

```bash
pytest --gremlins -n 4           # explicit worker count
```

### Standalone Worker Pool

If you want parallel mutations *without* xdist test distribution, the built-in worker
pool is still available:

```bash
pytest --gremlins --gremlin-parallel       # all CPU cores
pytest --gremlins --gremlin-workers=4      # explicit count
```

### Running Without xdist

When pytest-xdist is not installed, pytest-gremlins operates in single-worker mode
automatically. No error is raised.

## Monitoring Parallel Execution

pytest-gremlins logs progress to the console as workers complete mutations.
For detailed results, generate an HTML report:

```bash
pytest --gremlins --gremlin-parallel --gremlin-report=html
```

## Debugging Parallel Issues

### Single Worker Mode

When debugging, run with a single worker to get sequential output:

```bash
pytest --gremlins --gremlin-workers=1
```

### Investigate a Specific Mutation

There is no command that runs one gremlin by hand: `ACTIVE_GREMLIN=<id> pytest ...` without
`--gremlins` runs the original code. To see which tests a gremlin was given, pass its full id
to `--gremlin-explain`:

```bash
pytest --gremlins --gremlin-explain=auth_1a2b_g034
```

## Trade-offs

### Memory Usage

Each worker uses memory independently:

```text
8 workers x 200MB per worker = 1.6GB total
```

On memory-constrained systems, reduce worker count.

### Startup Overhead

Every gremlin starts a fresh pytest subprocess that bootstraps pytest and re-imports your code, so this cost is paid
once per gremlin, not once per worker. Workers do not amortize it. For a suite with heavy imports or many plugins,
it can dominate the run, and it is the main reason a small project may not gain much from more workers. See
[Performance Analysis](../performance/profiling-report.md) for measured numbers.

### Complexity

Parallel systems are harder to debug. When something goes wrong:

1. Try single-worker mode first
2. Check for test isolation issues
3. Look for shared state problems
4. Review worker logs

## Summary

Parallel execution spreads gremlins across worker processes:

1. **Workers pull gremlins** from one shared queue, so a slow gremlin does not hold up the others.
2. **Mutation switching enables safety** - no file locking needed.
3. **Each gremlin runs in its own process.** On Linux and macOS a pool worker forks it from a warm template that
   has already imported pytest; elsewhere, and in batch runs, it is a new interpreter, so pytest bootstrap is part
   of every gremlin's cost.
4. **A crashed worker costs a verdict, not the run.** The gremlin scores ERROR and runs again next time.

Combined with mutation switching, coverage guidance, and incremental analysis, parallel
execution makes mutation testing practical on larger codebases. How much faster depends on your suite: measure it
with your own run rather than trusting the projections on this page.

<!-- cspell:ignore SIGPIPE SETNOSIGPIPE -->
