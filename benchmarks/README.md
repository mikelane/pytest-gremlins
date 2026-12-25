# pytest-gremlins Benchmark Suite

This directory contains the benchmark infrastructure for comparing pytest-gremlins against mutmut.

## Quick Start

```bash
# Install benchmark dependencies
pip install psutil mutmut

# Run synthetic benchmark (fast, good for CI)
python benchmarks/run_benchmarks.py --project synthetic --runs 3

# Results are saved to benchmarks/results/
```

## Benchmark Philosophy

From [Issue #39](https://github.com/mikelane/pytest-gremlins/issues/39):

> The entire value proposition of pytest-gremlins is **speed**. If we can't demonstrate significant
> speed improvements over mutmut in fair, reproducible benchmarks, we have not achieved our MLP goals.

### Fairness Principles

1. **Same test suite** - Both tools run against identical code and tests
2. **Same mutations** - Similar mutation operators where possible
3. **Same environment** - Same hardware, Python version, dependencies
4. **Multiple runs** - Report mean and standard deviation
5. **Transparent methodology** - All settings and configurations documented
6. **Honest reporting** - If we're slower somewhere, we say so

### What We DON'T Do

- Cherry-pick benchmarks where we happen to win
- Use different mutation operators than mutmut
- Run mutmut with suboptimal settings
- Exclude warm-up runs that favor us
- Test only on tiny projects where overhead dominates
- Ignore scenarios where mutmut might win

## Benchmark Projects

### Synthetic (Default)

A small but representative Python project with:

- ~150 lines of source code across 3 modules
- ~50 test cases covering most code paths
- Arithmetic, comparison, and boolean operations
- Loops and conditional logic

Good for quick benchmarks and CI validation.

### Real Projects

The speed scorer (`benchmarks/score.py`, below) runs these. A held-out project comes in a later change (#1109 stays
open); until then the corpus is three projects.

| Project    | Pin    | Shape                                                 | Status        |
| ---------- | ------ | ----------------------------------------------------- | ------------- |
| cachetools | v8.0.5 | many fast unit tests, 275 gremlins                    | Scored        |
| attrs      | 25.3.0 | hypothesis-heavy (fixed seed), 681 gremlins           | Scored        |
| humanize   | 4.17.0 | small, parametrized tests and doctests, 492 gremlins  | Scored        |
| httpx      | -      | -                                                     | Planned       |
| rich       | -      | -                                                     | Planned       |

## Speed scorer (`score.py`)

`score.py` answers "is this change faster, and still correct?" on pinned real projects. It times two scenarios and
reports a speedup only when every verdict matches a checked-in reference.

```bash
uv run python benchmarks/score.py prepare --ref origin/main      # fetch projects, build venvs (needs network once)
uv run python benchmarks/score.py run --ref origin/main          # cold + edit loop, 5 repeats, parity on every run
uv run python benchmarks/score.py compare baseline.json candidate.json    # speedup, "no significant change" or parity failure
uv run python benchmarks/score.py regenerate --ref origin/main   # rebuild the reference; refuses to overwrite without --force
```

Projects, pins and each project's scripted edit live in `benchmarks/corpus.toml`; adding a project needs no code
change. Reference verdicts are in `benchmarks/reference/<project>.json`. Results go to `benchmarks/results/`
(ignored by git).

- **Held-out projects**: a project with `holdout = true` in the manifest is for checking that a speed-up is not tuned
  to the corpus. `prepare`, `run` and `regenerate` leave it out unless given
  `--include-holdout`, and naming it with `--project` without the flag exits 2. No project is held out yet.
- **cold**: a fresh copy of the pinned tree, no `.gremlins_cache`, a full run.
- **edit loop**: the cache the cold run left, then the manifest's one-line edit, then a re-run. It fails only when the
  re-run re-tested 0 gremlins, because then it timed nothing. Re-testing every gremlin is legitimate when every test
  file imports the edited module, so it gets a note, not a failure: `run` and `compare` print it as a note, for example
  "re-tested 276 of 276 (nothing reused)", and the exit code stays 0.
- **Parity**: every run's verdicts are compared with the reference: cold against a reference of the unedited tree,
  edit loop against a reference of the *edited* tree, each made sequentially, uncached and unbatched, three runs, with
  disagreeing gremlins marked `unstable`. A changed, missing or extra gremlin fails the score, and so does a run that
  found no gremlins at all. `regenerate` refuses runs that found none, and a reference with none in a scenario is
  refused when loaded. Gremlins are keyed by path, line, operator and description (the report has no column), not by
  raw id. A reference records the pytest-gremlins
  build that made it as `generated_from`, git's short version name of that commit (`git describe --tags --abbrev=12`,
  for example a tag, a commit count and a 12-character abbreviation), never the full hash.
- **Reference environment**: a reference also records the Python version and the installed packages of the venv that
  made it (`environment`). When a run or `compare` fails parity, the scorer prints every difference from the current
  environment (a changed Python, a package with another version, one added or removed), so a verdict changed by a new
  pytest or coverage release is not mistaken for a pytest-gremlins regression. The three references now in the
  repository predate the field. Their environment was read afterwards from the venvs that made them, hence
  `"backfilled": true`. A reference without the field still works; the scorer then says it records no environment.
  `regenerate` records the field itself.
- **Noise**: `compare` calls a change faster or slower only when the medians differ by more than the larger of the two
  runs' ranges (max minus min). It refuses (exit 2) files from another machine or Python unless
  `--allow-different-environment` is given (the comparison then notes both machines or Python versions), and files run
  with different gremlins arguments unless `--allow-different-args` is given (the difference is then printed as a
  note). It always refuses files scored from a different project commit, a different edit or different installed
  packages (each score file records the venv's `uv pip freeze` without pytest-gremlins and the project itself, and the
  refusal names the packages; delete the older venv under the cache's `venvs/` directory and score both refs again),
  and a file that has no pin for a project it scored. It fails when the candidate lacks a project the baseline has. It
  also checks the work of both files and names the file in each finding: a cold run that read from a cache, or an edit
  loop that re-tested 0 gremlins, fails whichever file it is in. With fewer than three repeats on either side it gives
  no significance verdict. `compare` recomputes parity from the stored verdicts, so editing a result file does not
  help. A score file whose seconds are zero, negative, NaN or infinite is refused with exit 2.
- **gremlins re-tested**: the report holds no count of child test executions and does not mark cached results, so the
  scorer reports the cache misses of the run's `Cache:` line instead: how many gremlins were sent to child test runs.
  It is not a count of test executions. A run with `--gremlin-cache` that prints no `Cache:` line is an error, not a
  full re-test.
- **Environment**: the same command must score the same in any shell, so the scorer drops these inherited variables
  before it runs pytest-gremlins: every `PYTEST_*`, `COVERAGE_*`, `GREMLIN_*`, `HYPOTHESIS_*` and `PYTHON*` variable
  (the interpreter's own switches, so a new one is dropped too), `ACTIVE_GREMLIN`, and the colour switches `PY_COLORS`,
  `NO_COLOR` and `FORCE_COLOR`. A project may set an `env` table in the manifest (for example `PYTEST_ADDOPTS`);
  it is applied after the drop, to every run including `regenerate`.

- **Lock**: `prepare`, `run` and `regenerate` hold an exclusive `flock` on `<cache>/locks/<environment>.lock` while they
  use that environment's venv and work tree, where `<cache>` is `~/.cache/pytest-gremlins-scorer` unless
  `PYTEST_GREMLINS_SCORER_CACHE` says otherwise. If another scorer holds it, the command exits 2 at once and names the
  lock; it never waits, because a wait would overlap the other scorer's timed runs. The OS releases the lock when the
  process ends, so a kill leaves nothing stale.
- **Regenerate and writes**: `regenerate` refuses to overwrite a readable reference without `--force` after its runs,
  because its per-gremlin difference listing needs them. A reference it cannot read (truncated, or with no gremlins)
  is refused with exit 2 before any run starts, and `--force` replaces it with a note that no differences could be
  listed. Score and reference files are written to a temporary file in the same directory and then moved into place,
  so a kill never leaves half a file.
- **Exit codes**: 0 means the command succeeded and, for `run` and `compare`, parity and the work checks held. 1 means a
  score failed: parity, the work checks, or `regenerate` refusing to overwrite a readable reference. 2 means the
  command could not run: a bad or missing file, a refused comparison, a filesystem error, or another scorer holding the
  lock. 130 means Ctrl-C, after the run's process tree was ended.

Run the scorer under whatever timing lock the machine uses (a file lock around `uv run python benchmarks/score.py
run ...`); the scorer takes none itself. **The numbers compare only within one machine, one Python and one session.**
The result file records the machine name, Python version and the 1-minute load average before each run.

### Baseline (main at `0acbf382`)

Apple M2 Max, 12 cores, macOS arm64, Python 3.13.18 in the scorer's venv. Options: `--gremlin-parallel
--gremlin-cache` (all cores), no batch. Median of 5 repeats, spread is max minus min, two independent scoring runs
back to back. The machine's 1-minute load average before each run was 44-75, so other work was running; the spread
suggests it did not matter.

| Project    | Scenario  | Run 1 median (spread) | Run 2 median (spread) | Gremlins re-tested |
| ---------- | --------- | --------------------- | --------------------- | ------------------ |
| cachetools | cold      | 30.8 s (0.5 s)        | 31.0 s (0.9 s)        | 275 of 275         |
| cachetools | edit loop | 18.3 s (0.3 s)        | 18.4 s (1.2 s)        | 184 of 276         |

The 184 of 276 on main is partly the #1302 bug (stale warm-cache verdicts when an imported file changes), so main's
18.3 s edit loop is not a fair target once #1302 lands: a correct import-aware cache re-tests all 276 here (32.6 s
on #1302's head, one repeat).

`compare` of the two runs reports "no significant change" for both scenarios. With every test call delayed by 5 ms
(a test-only plugin, not shipped), `compare` reports "significantly slower": cold 30.8 s to 40.0 s, edit loop 18.3 s
to 28.1 s.

attrs and humanize were scored later, at main `39e15dc6`, same machine and options, median of 5 repeats. The load
average before each run was 60-120, partly from the run itself (it uses all cores).

| Project  | Scenario  | Median (spread)    | Gremlins re-tested |
| -------- | --------- | ------------------ | ------------------ |
| attrs    | cold      | 163.8 s (8.0 s)    | 681 of 681         |
| attrs    | edit loop | 168.7 s (22.5 s)   | 681 of 681         |
| humanize | cold      | 25.4 s (1.3 s)     | 492 of 492         |
| humanize | edit loop | 25.7 s (2.2 s)     | 492 of 492         |

humanize was scored twice; the first run read 28.6 s cold and 26.6 s edit loop (spreads 4.8 s and 3.4 s) and hit the
one-gremlin flake described below. A default `score.py run` (three projects, 5 repeats, cold plus edit loop) takes about
37 minutes: cachetools about 4, humanize about 4.5 and attrs about 28. The first `prepare` adds the downloads and venv
builds. `regenerate` is much slower, because it runs sequentially: humanize about 20 minutes and attrs about 1.5 hours.

### Known limits

- Every project's edit is behavior-preserving, so none of them can detect a stale cached verdict (#1302): a stale
  verdict equals the fresh one. cachetools rewrites `-= 1` as `= x - 1` in `Cache.__delitem__`. attrs rewrites
  `cls.__dict__` as `vars(cls)` in `_has_own_attribute` (`src/attr/_make.py`), a small helper that most of attrs
  calls and that the other modules import. humanize swaps the operands of `gnu or binary` in its byte-size formatter
  (`src/humanize/filesize.py`). Each is the kind of one-line change made while refactoring, not the best or worst
  case for the cache. Each changes the body of a covered function that has gremlins.
- attrs and humanize re-test every gremlin in the edit loop ("re-tested 681 of 681", "492 of 492"): every attrs test
  imports `attr`, and `filesize.py` is imported by the package `__init__`, which every humanize test imports. The
  edit-loop time is therefore close to the cold time for both.
- attrs seeds hypothesis through the manifest (`env.PYTEST_ADDOPTS = "--hypothesis-seed=0"`), because the scorer
  drops inherited `PYTEST_*` variables. The seed reaches the gremlins' child runs: a one-off check (a tiny project with
  a hypothesis test that logs the examples it draws, run with `--gremlins --gremlin-parallel` in an empty
  environment plus that variable) gave each child the same examples as a plain run with `--hypothesis-seed=0`, and
  `--hypothesis-seed=1` gave others. The seed does not stop hypothesis from reading its example database (#1305).
  Five cold and five edit-loop runs gave no verdict differences.
- humanize had one verdict change in the first 20 parallel runs (`src/humanize/time.py:262 boolean: False to True`,
  zapped in 19 runs and error in one edit-loop run). The reference runs (sequential, three per scenario) did not see
  it, so the reference does not list it as unstable; a parity failure on that gremlin is this flake, not a regression.
  The cause is not known.
- humanize's `tests/test_i18n.py::test_update_translations` runs only where bash and the gettext command-line tools
  (the extract, merge and compile programs) are on `PATH`, and is skipped elsewhere. The reference was made on a
  machine that has them. The recorded environment lists Python packages only, so it does not cover them.
- A project that takes its version from git (attrs and humanize use hatch-vcs) cannot be built from the work tree,
  which has no `.git`. The scorer pins `SETUPTOOLS_SCM_PRETEND_VERSION` to the manifest tag for the install and keeps
  the files the build generates (humanize's `_version.py`) in the checkout, so each fresh work tree has them.
  Every fetch of a checkout writes a new token beside it and a venv records the token of the checkout it was built
  from, so a checkout deleted and fetched again rebuilds the venv instead of running without those files. A venv and
  checkout made before tokens existed are reused as they are.
- Reference generation runs the project sequentially six times, so it is slow; do it deliberately.
- `prepare`, `run` and `regenerate` are POSIX only (they use `flock`, `venv/bin/python` and process groups). On
  Windows they exit 2 and say so. `compare` and the parity logic work everywhere, so a score file made on macOS
  or Linux can be compared on Windows.

## Configurations Tested

### mutmut

| Config      | Description                             |
| ----------- | --------------------------------------- |
| `default`   | Standard mutmut run                     |
| `no-backup` | Skip backup file creation (--no-backup) |

### pytest-gremlins

| Config       | Description                   | Expected Speedup            |
| ------------ | ----------------------------- | --------------------------- |
| `sequential` | No parallelization or caching | ~2-5x (mutation switching)  |
| `parallel`   | Multiple workers              | ~N x cores additional       |
| `with-cache` | Incremental analysis          | ~100x on repeat runs        |
| `full`       | All optimizations             | Maximum speedup             |

## Running Benchmarks

### Basic Usage

```bash
# Run with defaults (synthetic project, 3 runs)
python benchmarks/run_benchmarks.py

# More runs for better statistics
python benchmarks/run_benchmarks.py --runs 10

# Specify output directory
python benchmarks/run_benchmarks.py --output /path/to/results
```

### CI Usage

```bash
# Single run for CI (fast)
python benchmarks/run_benchmarks.py --runs 1 --project synthetic
```

## Output

Results are saved in two formats:

1. **Markdown** (`benchmark_YYYYMMDD_HHMMSS.md`) - Human-readable report
2. **JSON** (`benchmark_YYYYMMDD_HHMMSS.json`) - Machine-readable data

## Metrics Collected

| Metric           | Description                        |
| ---------------- | ---------------------------------- |
| Wall time        | Total execution time               |
| Mutations total  | Number of mutations generated      |
| Mutations killed | Mutations caught by tests          |
| Mean/Stddev      | Statistical measures across runs   |

## Interpreting Results

### What Good Results Look Like

If pytest-gremlins is working as designed:

- **Sequential mode** should be ~2-5x faster than mutmut (mutation switching)
- **Parallel mode** should scale roughly linearly with cores
- **Cache mode** should be nearly instant on unchanged code
- **Full mode** should combine all benefits

### Warning Signs

If we see:

- Sequential slower than mutmut -> instrumentation overhead too high
- Parallel not scaling -> worker coordination issues
- Cache not helping -> invalidation problems
- Similar mutation counts but different kill rates -> operator differences

## Architecture Background

pytest-gremlins achieves speed through four pillars:

1. **Mutation Switching** - Instrument code once, toggle via env var
2. **Coverage Guidance** - Only run tests that cover mutated code
3. **Incremental Analysis** - Cache results, skip unchanged code
4. **Parallel Execution** - Distribute work across workers

See [NORTH_STAR.md](../docs/design/NORTH_STAR.md) for details.

## Development

### Adding New Benchmark Projects

1. Add a `ProjectConfig` in `run_benchmarks.py`
2. Define mutmut and gremlins configurations
3. Implement setup/teardown if needed

### Testing the Benchmark Suite

```bash
# Run benchmark tests
pytest tests/benchmark/
```

## Continuous Integration

Benchmarks run automatically in CI to prevent performance regressions.

### When Benchmarks Run

| Event                    | Runs? | Purpose                                      |
| ------------------------ | ----- | -------------------------------------------- |
| Push to main             | Yes   | Track trends, post results as commit comment |
| Weekly (Sunday midnight) | Yes   | Catch gradual regressions                    |
| Manual workflow_dispatch | Yes   | Investigation or baseline update             |
| Pull requests            | No    | Too slow, would block PRs                    |

### Regression Detection

The `check_regression.py` script compares current results against `baseline.json`:

```bash
# Check for regressions (exits non-zero if >10% slower)
python benchmarks/check_regression.py \
    --baseline benchmarks/baseline.json \
    --current benchmarks/results/benchmark_YYYYMMDD.json \
    --threshold 10
```

### Baseline Management

The baseline file (`baseline.json`) contains reference times from a known-good state:

```json
{
  "gremlins_sequential": 45.63,
  "gremlins_parallel": 10.36,
  "gremlins_full": 11.42,
  "mutmut_default": 37.22
}
```

To update the baseline after achieving performance improvements:

1. Go to Actions > Benchmarks workflow
2. Click "Run workflow"
3. Check "Update baseline with current results"
4. Click "Run workflow"

The workflow will commit the new baseline automatically.

### Regression Threshold

The default threshold is 10%, meaning:

- A config is flagged as regressed if it's >10% slower than baseline
- Improvements (>10% faster) are noted but don't cause failure
- Exact threshold changes should be discussed and documented
