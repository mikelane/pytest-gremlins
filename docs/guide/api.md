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

Each `GremlinOutcome` has the `gremlin_id`, a `verdict`, the `killing_test` when the run knows one (else `None`), the
`tests` the gremlin ran against (for a verdict read from `--gremlin-cache`, the tests of the run that cached it), and
the `failure`. The `verdict` is one of `zapped`, `survived`, `timeout`, `error` and `pardoned`; see
[Verdicts](verdicts.md) for what each means. A minor release may add a verdict, so treat a value you do not know as
not zapped.

The `failure` of a killed gremlin is a `Failure` naming the first failure in its run: `test`, the node id of the
test or collector that failed, and `phase`, a `FailurePhase`. The phase is `setup`, `call` or `teardown` for a
failing test, and `collection` for a failure at collection. When the suite continues past a collection error
(`--continue-on-collection-errors`), `test` names the collector that failed, such as a test module that does not
import. When the gremlin stopped the suite from loading at all, no test ran, and `test` and `killing_test` are
`None`. The `failure` is `None` when the run recorded no failure: a gremlin that was not killed, a kill whose run was
cut short before it recorded one, or a verdict cached before failures were recorded. A minor release may add a phase,
so do not assume these four are all there are.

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

With `--gremlin-batch`, gremlins whose plan entries name different `tests` are never put in the same batch, because a
batch runs one test command and would lose each entry's test order. Entries that name the same tests in the same order
share batches; the same tests in a different order count as a different selection. Entries that leave `tests` open
share batches with each other, run against the union of their coverage-guided selections.

All of these batches run on one worker pool, started once for the run, so `--gremlin-workers` runs batches of
different selections at the same time. The run prints one `Starting batch execution` line, which counts the batches of
every selection. A kill that happened while the tests were being collected is confirmed against the tests of that
gremlin's own batch, not against every test the plan names.

### Plan errors

`run` raises `PlanError`, before any gremlin runs, when the plan:

- returns something that is not a sequence of entries, such as `None`,
- names a gremlin id that is not in the inventory,
- returns an entry that is not a `GremlinPlan`, such as a bare gremlin id string,
- names the same gremlin twice,
- gives an entry an empty `tests` tuple, since a gremlin with no tests cannot be judged, or
- names a test that was not collected.

`PlanError`, `ReviewError` and their base class `ApiError` are the errors `run` raises on its own account. An
exception your plan callback raises itself is not wrapped: it propagates out of `run` unchanged, once the pytest run it
cut short has ended, so `except ApiError` does not catch it.

When `plan` raises, for any reason, the run writes no reports (HTML, JSON, Stryker or SonarQube) and decides no score
or exit gates, and it does not print the empty-run report. The console shows one line:
`pytest-gremlins: the plan callback raised <ExceptionType>; no reports written.` With `-p no:terminal` the line goes
to stderr.

## Cache namespaces

With `--gremlin-cache`, a gremlin whose plan entry names its tests is cached under a key that includes those tests in
their order. A run from the command line keeps the command-line key, and so does a plan entry that leaves the tests
open when you give no namespace and no `review`, so those runs share cached verdicts as before.

Pass `cache_namespace` to keep your verdicts apart from those of another caller on the same project. Verdicts cached
under one namespace are never read under another, and never read by a run without one.

```python
if __name__ == '__main__':
    api.run(args, plan=plan, cache_namespace='nightly-review')
```

## Review results before they are cached

By default a verdict reaches `--gremlin-cache` as soon as it is final. Pass `review` to hold every result a run
produces until your code has decided on it. Only results you commit reach the cache.

```python
from collections.abc import Sequence

from pytest_gremlins import api


def review(outcomes: Sequence[api.GremlinOutcome]) -> list[api.Decision]:
    return [
        api.Commit() if outcome.verdict == 'zapped' else api.Reject('look at this by hand')
        for outcome in outcomes
    ]


if __name__ == '__main__':
    result = api.run(args, plan=plan, review=review, review_batch_size=50)
```

`review` returns one decision per outcome, in the order it received them:

- **`Commit()`** keeps the verdict and caches it when it is cacheable, exactly as a run without `review` would.
- **`Reject(reason)`** reports the gremlin as `error`, with the message
  `pytest-gremlins: rejected by the runner: <reason>` (`(no reason given)` when the reason is blank), and never
  caches it. The next run runs the gremlin again.
  The message appears only in the console output and the result's error output; `GremlinOutcome` carries only the
  `error` verdict.
  `Decision` is `Commit | Reject`.

What is reviewed, and when:

- **Every result the run produced, whether or not its gremlin ran tests.** A cache hit is not reviewed: an earlier
  reviewed run committed it. Without a `cache_namespace`, a reviewed run uses a reserved namespace of its own, so it
  never reuses verdicts from a command-line `--gremlin-cache` run. A run that gives the same `cache_namespace` but no
  `review` also writes verdicts under it, and nobody reviewed those: keep reviewed callers and callers without
  `review` on different namespaces. Pardoned gremlins are not reviewed either.
- **After the mutation phase ends**, pooled and batch confirmation included, in run order. The results are not
  counted in the score, the reports or the exit code until they are decided.
- **In batches of at most `review_batch_size` outcomes.** `None` makes one call with all of them. When there is
  nothing to review, `review` is not called. `run` raises `TypeError` before the mutation run starts when the size is
  not an `int` (a `bool` included), and `ValueError` when it is below 1.
- **Each batch is committed and flushed to the cache before the next call.** If `review` raises on batch N, batches
  1 to N-1 stay cached.

`run` raises `ReviewError`, a subclass of `ApiError`, when `review` returns something that is not a sequence, a
different number of decisions than outcomes, an item that is neither a `Commit` nor a `Reject`, or a `Reject` whose
reason is not a `str`. Nothing from that
batch or a later one is cached. Any other exception your `review` raises propagates out of `run` unchanged, once the
pytest run has ended, as one from `plan` does.

When `review` raises anything but `AbortRun`, the run writes no reports (HTML, JSON, Stryker or SonarQube) and decides
no score or exit gates, as when `plan` raises. The console shows one line:
`pytest-gremlins: the review callback raised <ExceptionType> on batch N; no reports written, M outcomes committed to the
cache.` N counts batches from 1, and M is how many verdicts from this review are in the cache database when the run
ends. A `Reject` is never stored, and neither is a committed result the cache does not keep (one whose verdict is not
cacheable) or one whose write failed; a result that a later flush does store is counted. Without `--gremlin-cache` the
line ends at `no reports written.` and says nothing about the cache.

If a flush fails and verdicts are still waiting, the line is held back and printed on stderr once the cache has closed,
with the number the database then holds. If the cache cannot close either, the line shows what is stored (possibly 0)
and `run` still raises what your `review` raised, with the cache error attached as its context.

Raise `AbortRun`, also an `ApiError`, from `review` to stop cleanly. `run` then returns a `RunResult` with exit code
2. Its `outcomes` and the reports cover only the cache hits, the pardoned gremlins and the batches decided before the
abort. Results held but not yet decided are neither cached nor reported.
The console says how far the review got and why it stopped, in one line:
`pytest-gremlins: the review callback aborted the run after N of M outcomes were decided: <reason>`, where the
reason is the message you gave `AbortRun` and is left out when it has none.

!!! warning "A held run loses undecided results if it is killed"
    Without `review`, finished verdicts are cached while the run goes on, so a killed run keeps them. With `review`,
    a run holds every result until it is decided, and `review` is called only after the whole mutation phase ends.
    If the process dies first, every result not yet committed is lost and the next run starts those gremlins again.
    `review_batch_size` does not change that. It bounds the loss only once the review phase has started: each
    committed batch is cached before the next `review` call, so a kill during review loses only the batches not yet
    committed.

## Extra plugins

`plugins` takes pytest plugin objects and registers them for the run, as `pytest.main(..., plugins=...)` does.

## What is not here yet

A hook that confirms a kill before it reaches the cache is planned for a later release and is not part of this API
yet. `review` decides after a result exists; it does not re-run a gremlin. See
[#1286](https://github.com/mikelane/pytest-gremlins/issues/1286).
