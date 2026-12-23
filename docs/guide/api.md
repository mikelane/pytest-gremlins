# Python API

`pytest_gremlins.api` runs a mutation pass from Python and tells you what happened to each gremlin. Use it when you
drive pytest-gremlins from another tool: to run only some gremlins, to run a gremlin against tests you chose, or to
read verdicts as data instead of parsing a report.

It is the only public Python module. Everything else under `pytest_gremlins` is private. See the
[Compatibility Policy](compatibility.md#programmatic-api) for what that promises.

## Run a pass

```python
from pytest_gremlins import api

if __name__ == '__main__':
    result = api.run(['--gremlin-targets=src/calc.py', 'tests'])

    for outcome in result.outcomes:
        print(outcome.gremlin_id, outcome.verdict)
```

!!! warning "Guard the call in a script"
    Call `run` under `if __name__ == '__main__':`, as with `multiprocessing`. With `--gremlin-parallel`,
    `--gremlin-batch` or `-n`, gremlins run in worker processes, and a worker can import your main module again. In a
    script without the guard, that import calls `run` again, and every gremlin is scored `error` (see
    [#1295](https://github.com/mikelane/pytest-gremlins/issues/1295)).

`run` starts pytest in the current process with `--gremlins` added to the arguments you give. It takes the same
arguments and honors the same configuration as the command line, so a run without a plan behaves like
`pytest --gremlins`. It returns a `RunResult`:

| Field | Meaning |
|-------|---------|
| `exit_code` | The pytest exit code of the run. |
| `inventory` | What the run found, or `None` when it stopped before any gremlin was found, as when the baseline run fails. |
| `outcomes` | One `GremlinOutcome` per gremlin that took part, in run order. |

Each `GremlinOutcome` has the `gremlin_id`, a `verdict`, the `killing_test` when the run knows one (else `None`), and
the `tests` the gremlin ran against (for a verdict read from `--gremlin-cache`, the tests of the run that cached it).
The `verdict` is one of `zapped`, `survived`, `timeout`, `error` and `pardoned`; see
[Verdicts](verdicts.md) for what each means. A minor release may add a verdict, so treat a value you do not know as
not zapped. A gremlin caught before any test ran, at collection, has no `killing_test`; a later release will report
the phase.

## Choose what runs with a plan

A plan is a function. `run` calls it once, after the baseline run passes, with an `Inventory`. It returns a list of
`GremlinPlan` entries.

```python
from pytest_gremlins import api


def plan(inventory: api.Inventory) -> list[api.GremlinPlan]:
    in_calc = [gremlin for gremlin in inventory.gremlins if gremlin.file_path.endswith('calc.py')]
    return [api.GremlinPlan(gremlin.gremlin_id) for gremlin in in_calc]


if __name__ == '__main__':
    result = api.run(['--gremlin-targets=src', 'tests'], plan=plan)
```

The `Inventory` holds every gremlin found, as `GremlinInfo` values, the target files that could not be instrumented, as
`SkippedFile` values, and, as `tests`, the node id of every collected test.

- **The order of the entries is the run order.**
- **A gremlin the plan leaves out does not run.** That is how you split a run into shards.
- **An entry with only a `gremlin_id`** lets coverage-guided selection pick its tests, as it does on the command line.
- **An entry with `tests`** runs the gremlin against exactly those node ids, in that order, and ignores coverage.
- **When every entry names its tests, the coverage pre-scan is skipped**, since nothing would use its result.
  `--gremlin-explain` then prints `Covering set: unknown` and the selected list, with no drift check.

```python
def plan(inventory: api.Inventory) -> list[api.GremlinPlan]:
    return [
        api.GremlinPlan(gremlin.gremlin_id, tests=('tests/test_calc.py::test_add',))
        for gremlin in inventory.gremlins
    ]
```

### Plan entries with different tests under `--gremlin-batch`

With `--gremlin-batch`, gremlins whose plan entries name different `tests` are not run in one batch. Each distinct
selection gets its own worker pool, and the pools run one after another. Verdicts are correct, but
`--gremlin-workers` runs nothing concurrently across selections and every selection pays the cost of starting a pool.
For a plan whose entries all name different tests, batching can be slower than not batching. Entries that leave
`tests` open, and runs from the command line, are not affected. This is tracked in
[#1296](https://github.com/mikelane/pytest-gremlins/issues/1296).

### Plan errors

`run` raises `PlanError`, before any gremlin runs, when the plan:

- returns something that is not a sequence of entries, such as `None`,
- names a gremlin id that is not in the inventory,
- returns an entry that is not a `GremlinPlan`, such as a bare gremlin id string,
- names the same gremlin twice,
- gives an entry an empty `tests` tuple, since a gremlin with no tests cannot be judged, or
- names a test that was not collected.

`PlanError` and its base class `ApiError` are the errors `run` raises on its own account. An exception your plan
callback raises itself is not wrapped: it propagates out of `run` unchanged, once the pytest run it cut short has
ended, so `except ApiError` does not catch it.

## Cache namespaces

With `--gremlin-cache`, a gremlin whose plan entry names its tests is cached under a key that includes those tests in
their order. A run from the command line keeps the command-line key, and so does a plan entry that leaves the tests
open when you give no namespace, so those runs share cached verdicts as before.

Pass `cache_namespace` to keep your verdicts apart from those of another caller on the same project. Verdicts cached
under one namespace are never read under another, and never read by a run without one.

```python
if __name__ == '__main__':
    api.run(args, plan=plan, cache_namespace='nightly-review')
```

## Extra plugins

`plugins` takes pytest plugin objects and registers them for the run, as `pytest.main(..., plugins=...)` does.

## What is not here yet

`run` reports verdicts after the run. A hook that confirms a kill before it reaches the cache, and a record of which
test failed and in which phase, are planned for later releases and are not part of this API yet.
