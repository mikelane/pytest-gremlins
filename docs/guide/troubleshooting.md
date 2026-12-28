# Troubleshooting

This guide documents common errors you may encounter when using pytest-gremlins, along with their causes and solutions.

## Installation Errors

### Error: Python version not supported

**Symptom:**

```text
ERROR: Package 'pytest-gremlins' requires a different Python: 3.10.x not in '>=3.11'
```

Or when using pip:

```text
ERROR: Ignored the following versions that require a different python version: ...
```

**Cause:** pytest-gremlins requires Python 3.11 or later. You are running an older Python version.

**Solution:**

1. Check your Python version:

   ```bash
   python --version
   ```

2. Install Python 3.11 or later:

   ```bash
   # macOS with Homebrew
   brew install python@3.11

   # Ubuntu/Debian
   sudo apt install python3.11

   # Using pyenv
   pyenv install 3.11.0
   pyenv local 3.11.0
   ```

3. Create a virtual environment with the correct Python:

   ```bash
   python3.11 -m venv .venv
   source .venv/bin/activate
   pip install pytest-gremlins
   ```

**Prevention:** Always verify your Python version meets requirements before installing packages.

---

### Error: Dependency conflict with pytest

**Symptom:**

```text
ERROR: pytest-gremlins requires pytest>=8.4.2, but you have pytest 7.x.x
```

Or pip resolver errors mentioning pytest version conflicts.

**Cause:** Your project has an older version of pytest pinned that conflicts with pytest-gremlins requirements.

**Solution:**

1. Upgrade pytest:

   ```bash
   pip install --upgrade pytest
   ```

2. If you have version constraints in your `pyproject.toml` or `requirements.txt`, update them:

   ```toml
   [project]
   dependencies = [
       "pytest>=8.4.2",
   ]
   ```

3. Re-install pytest-gremlins after upgrading pytest.

**Related:** [Getting Started](getting-started.md#requirements)

---

### Error: Dependency conflict with coverage.py

**Symptom:**

```text
ERROR: pytest-gremlins requires coverage>=7.12.0, but you have coverage 6.x.x
```

**Cause:** Your project has an older version of coverage.py that doesn't support the features
pytest-gremlins needs (like dynamic contexts for test selection).

**Solution:**

1. Upgrade coverage:

   ```bash
   pip install --upgrade coverage
   ```

2. If using pytest-cov, ensure it's also up to date:

   ```bash
   pip install --upgrade pytest-cov
   ```

**Prevention:** Use a dependency manager like uv or poetry that handles transitive dependencies correctly.

---

## Configuration Errors

### Error: Unknown operator requested

**Symptom:**

```text
ERROR: pytest-gremlins: --gremlin-operators has unknown operator 'comparision'. Valid operators: ...
```

(The run stops with exit code 4 and the message lists the valid operator names: the operators registered on the
default registry when the check runs, so a registered custom operator appears in the list too. A misspelled name in the
`operators` key of `pyproject.toml` produces the same error, naming `[tool.pytest-gremlins].operators`.)

**Cause:** You specified an operator name in configuration that doesn't exist. Common causes:

- Typo in operator name
- A custom operator that was not registered: its `conftest.py` was not loaded, its package is not installed, or its
  entry point failed to load (see [Registration](extensibility.md#registration))
- A custom operator registered in a `conftest.py` that pytest loads too late. The name check runs in
  `pytest_configure`, before collection. A custom operator is known to that check when it is registered in the root
  `conftest.py`, in a `conftest.py` in a directory named on the command line or in `testpaths`, or through an entry
  point. An operator registered in a conftest that pytest loads only during collection, such as one in a subdirectory
  of the directory you pass, is not registered yet, so naming it exits with code 4

**Solution:**

1. Check the correct operator names. Available operators are:

   - `comparison` (not "comparision")
   - `arithmetic`
   - `boolean`
   - `boundary`
   - `return`

2. Fix your configuration:

   ```toml
   [tool.pytest-gremlins]
   operators = ["comparison", "arithmetic", "boolean"]
   ```

3. Or on the command line:

   ```bash
   pytest --gremlins --gremlin-operators=comparison,arithmetic
   ```

**Related:** [Operators](operators.md)

---

### Error: No source paths discovered

**Symptom:**

No gremlins found, even though your code has mutable expressions.

```text
================== pytest-gremlins mutation report ==================

No gremlins found: no source paths were discovered.

pytest-gremlins looks for source code in this order:
  1. --gremlin-targets CLI option
  2. [tool.pytest-gremlins] paths in pyproject.toml
  3. [tool.setuptools] package config in pyproject.toml
  4. [project].name heuristic in pyproject.toml
  5. setup.cfg [options] / [options.packages.find]
  6. Installed package metadata (importlib.metadata)
  7. src/ directory

If your source code is elsewhere, use: pytest --gremlins --gremlin-targets=your_package

=====================================================================
```

**Cause:** pytest-gremlins could not auto-discover your source code. This happens when:

- You don't have a `pyproject.toml` (e.g., using `requirements.txt`)
- Your `pyproject.toml` doesn't have `[tool.setuptools]` configuration
- Your source code is not in a `src/` directory

**Solution:**

1. Point directly at your source code:

   ```bash
   pytest --gremlins --gremlin-targets=mypackage
   ```

2. Or set the paths once in `pyproject.toml`:

   ```toml
   [tool.pytest-gremlins]
   paths = ["mypackage"]
   ```

**Prevention:** Always verify your project structure matches your configuration.

---

### Error: gremlin runs start in the rootdir

**Symptom:**

The run stops before any gremlin executes, with exit code 4 and one message that starts like this:

```text
ERROR: pytest-gremlins: gremlin runs start in the rootdir /path/to/project, but ...
```

**Cause:** Gremlin runs always start in the pytest rootdir. When you start the session somewhere else, two things
that the session resolved against its own directory can fail to resolve from the rootdir, and every gremlin would
score ERROR. pytest-gremlins stops the run instead, in these cases only:

- Gremlins would run, but `addopts` in your ini file, or `PYTEST_ADDOPTS`, names a relative `@file` that exists
  from the directory you started in but not from the rootdir (for example `cd sub && pytest --gremlins ..` with
  `sub/args.txt`). The message names the file. A file that exists from both directories does not stop the run.
- Gremlins would run, but none of the collected tests has a node id that names its test file from the rootdir.
  This happens when `--rootdir` points below the tests, when `-c cfg/pytest.ini` puts the rootdir in a
  subdirectory that does not hold the tests, or when the tests lie outside the rootdir.
  If only some tests are affected, the run continues as before.

A run that finds no sources to mutate does not stop in either case: it still ends with "No gremlins found".
With `-n` (pytest-xdist) both checks run after the workers finish the test session, before any gremlin is built,
and end with the same message and exit code.

Starting pytest from a subdirectory of the rootdir (`cd tests && pytest --gremlins`) is not affected. Neither is a
`--rootdir` above the project: the coverage pre-scan uses the same rootdir as your session, so gremlins score
normally even when the project has its own ini file. A `--rootdir` given as a symlinked path to the project
can give the tests node ids that do not name their file; the run then stops with this message, so pass the real
path instead.

**Solution:** Run pytest from the rootdir, name the argument file with an absolute path, or drop `--rootdir` and
point `-c` at a config file in the project root. Gremlin runs and the coverage pre-scan read the same config
file as your session, whatever the file is called (for example `gremlin.ini` holding `pythonpath`), and never a
`pytest.ini` nested below it that your session did not read.

---

### Warning: a file was skipped and not mutation tested

**Symptom:**

```text
pytest-gremlins: skipped src/demo/chain.py: could not instrument (RecursionError: maximum recursion depth exceeded)
```

If every target was skipped, the mutation report says `1 file(s) skipped and not mutation tested`
and lists the files instead of `No gremlins found`. The HTML and JSON reports are still written, with a total of 0
and the skipped files listed.

**Cause:** Instrumenting the file raised an exception. Long operator chains are fine: a chain of 120 `+` terms
or 245 `|` terms is instrumented normally. The usual trigger is a very long chain of method calls, such as
`x.conjugate().conjugate()...` with about 160 links or more, whose instrumented tree is too deep for Python's
recursion limit when it is written back out as source. Very long `+` (about 160 terms) and `|` (about 320 terms)
chains hit the same limit. Any other exception from instrumentation is reported the same way. The other targets
are still mutation tested, but the skipped file gets no gremlins, so the score says nothing about its tests.
The exit code does not change, so a skipped file never fails CI on its own. Watch for this line in the output.

**Solution:** Split the long expression, for example into a loop or a `sum(...)`. Run with
`--log-cli-level=ERROR` to see the full traceback.

---

### Warning: malformed TOML in pyproject.toml

**Symptom:** The `[tool.pytest-gremlins]` settings have no effect and pytest-gremlins runs with
its defaults. It logs this warning and does not stop:

```text
Skipping gremlin config: malformed TOML in /path/to/pyproject.toml
```

**Cause:** `pyproject.toml` is not valid TOML. pytest-gremlins skips the whole file's config
instead of failing.

**Solution:**

1. Validate your TOML syntax. Common mistakes:

   ```text
   # WRONG - missing quotes around string
   [tool.pytest-gremlins]
   operators = [comparison, arithmetic]
   ```

   ```toml
   # CORRECT
   [tool.pytest-gremlins]
   operators = ["comparison", "arithmetic"]
   ```

2. Check for mismatched brackets or unclosed strings.

3. Use a TOML validator or IDE with TOML support.

---

## Terminal notices

pytest captures log records, so a warning that only went to the log never reached you unless you set `log_cli` or
`--log-file`. pytest-gremlins prints the warnings you can act on as `pytest-gremlins: warning: ...` lines in the
terminal output, with no logging option needed. The log record is still written.

These warnings are printed this way:

| Warning | What it means | What to do |
| --- | --- | --- |
| `gremlin pragma at FILE:LINE ... pragma ignored` | A `# gremlin: pardon[...]` comment has an unknown reason code, no justification, or no code line to attach to, so it pardons nothing. | Fix the pragma. |
| `gremlin pragma at FILE:LINE has both a line-above and same-line pardon` | Two pragmas target one line; the same-line one wins. | Remove one. |
| `Dead gremlin pragma at line N of FILE` | A pragma sits on a line with no gremlins. | Remove it. |
| `Skipping A as a mutation target: it is the same file on disk as B` | Two targets are one file (a symlink or hard link); it is mutated once, under B. | List only one of them in the targets. |
| `Failed to persist history to PATH for the report at PATH` | The HTML report was written, but its score history file could not be read or updated; the notice ends with the cause, such as `IsADirectoryError`. A corrupt `history.json` that is also not writable prints this notice only, ending `, and the existing history is corrupt`, with the write error (such as `PermissionError`) as the cause. One unreadable file prints this notice only. | Check that `history.json` next to the report is a writable file. When only the write fails, the report still shows the previous trend, and an existing `history.json` keeps its previous entries on disk: the new history is written to a temporary file next to it (next to the file a symlink points to) and only then replaces it. In a directory where no file can be created, the file is rewritten in place, so a write that fails partway there can still empty it. |
| `Could not read existing history from PATH` or `Could not load history from PATH` | The history file is not valid JSON, not valid UTF-8 or nested too deeply to decode; the trend starts fresh. | Fix or delete the file. |
| `Could not read FILE for the Stryker report` | The Stryker report holds an empty source for that file. | Check the file's permissions and encoding. |
| `Could not run the unmutated control run` or `... to confirm a timeout` | The check that tells a real timeout from a slow machine could not start. | Check that the Python test command can be launched. |
| `Not permitted to kill process N; it may outlive the run.` | The operating system refused to stop a worker process or a test command it started. | End the process yourself. |
| `Cannot kill ...; it may outlive the run.` and `Cannot run taskkill ...` | A worker process could not be stopped and may keep running. | End the process yourself. |
| `Cannot list the descendants of worker N; its test commands may outlive the run`, or `Cannot list the descendants of worker 100, 200, 300: neither ps, /proc nor the Windows process snapshot gave a process list; ...` | The process list could not be read, so the commands a worker started were not stopped. When the whole listing fails while an interrupted run abandons its workers, one warning names every worker, comma-separated. | End the leftover test commands yourself. |
| `No time left to run taskkill on worker N; its test command may outlive it.` (Windows only) | The shared 10 second budget for walking process trees ran out before `taskkill` ran for this worker. | End the leftover test commands yourself. |
| `Failed to read coverage data` | The coverage database could not be read, so test selection has less data. | Re-run; check disk space and permissions. |
| `could not write finished results to the cache` | A cache flush failed; the run continues and retries. | Check disk space and permissions on `.gremlins_cache/`. |
| `skipped FILE: could not instrument` | The file was not mutation tested. See [below](#warning-a-file-was-skipped-and-not-mutation-tested). | Split the long expression. |

When a warning comes from an exception, the notice ends with the cause in parentheses, as
`(IsADirectoryError: [Errno 21] Is a directory: ...)`. Read it to see why, for example, a history file could not
be read.

Warnings raised while pytest starts up (a corrupted cache database, a malformed `pyproject.toml`, no source paths
discovered) already reach the terminal through Python's default logging output.

## Runtime Errors

### Mutation testing skipped because the baseline run did not pass

**Symptom:** pytest-gremlins prints one line on stderr and no mutation report, and pytest exits with
its own non-zero status. The line names the reason:

```text
pytest-gremlins: skipping mutation testing because 2 baseline test(s) failed; mutation scores need a passing suite
pytest-gremlins: skipping mutation testing because test collection failed (1 error(s)); fix the collection errors first
pytest-gremlins: skipping mutation testing because the baseline test session was interrupted; rerun it to completion first
pytest-gremlins: skipping mutation testing because pytest reported a usage error (exit 4)
pytest-gremlins: skipping mutation testing because no tests were collected
pytest-gremlins: skipping mutation testing because the baseline run ended with exit code 3
pytest-gremlins: skipping mutation testing because the baseline test session was stopped early (pytest.exit)
```

**Cause:** Mutation testing needs every baseline test to pass. A gremlin is zapped when a test that
covers it fails, so a test that already fails without any mutation would be counted as a kill for every
gremlin it covers, and tests that never ran back no verdict at all. Any baseline in which a test failed
(in setup, call or teardown), a module could not be collected (including with
`--continue-on-collection-errors`), the session was interrupted, pytest reported a usage error such as an
unknown node id, no tests were collected, or `pytest.exit(...)` stopped the run (with any return code,
including 0) therefore skips the whole mutation run, with or without pytest-xdist. pytest-gremlins keeps
pytest's own exit status. With `--collect-only`, `--setup-plan`, `--setup-only`, `--fixtures` or
`--fixtures-per-test` it prints its own notice instead, naming the mode (for example `--collect-only detected`).

Failing non-test checks do not block mutation testing. If every test passed but pytest still exited 1
(for example `--cov-fail-under` was not met), pytest-gremlins prints one note and continues:

```text
pytest-gremlins: baseline tests all passed; the non-zero exit came from a non-test check (e.g. --cov-fail-under), so mutation testing continues
```

**Solution:**

1. Run pytest without `--gremlins` and fix every failure and error it reports until all tests collect
   and pass:

   ```bash
   pytest
   ```

2. If test modules cannot import your package, make it importable from the tests, for example with
   an editable install (`pip install -e .`) or pytest's `pythonpath` setting:

   ```toml
   [tool.pytest.ini_options]
   pythonpath = ["src"]
   ```

3. Rerun with `--gremlins` once the plain run passes.

---

### Error: SyntaxError during instrumentation

**Symptom:**

```text
SyntaxError: invalid syntax
```

Or the mutation testing silently skips certain files.

**Cause:** pytest-gremlins couldn't parse a Python file. This typically happens when:

- The file contains syntax errors
- The file uses Python features newer than your Python version
- The file is not valid UTF-8

**Solution:**

1. Run your tests without mutation testing first to catch syntax errors:

   ```bash
   pytest
   ```

2. Check that all files can be parsed:

   ```bash
   python -m py_compile src/yourmodule.py
   ```

3. Ensure consistent encoding (UTF-8) in all source files.

**Prevention:** Set up pre-commit hooks to validate syntax before committing.

---

### Error: AST transformation produces unexpected result

**Symptom:**

```text
TypeError: Expected ast.Module, got <class 'X'>
```

**Cause:** Internal error during AST transformation. This is rare and typically indicates:

- An edge case in the code structure
- A bug in pytest-gremlins (please report it!)

**Solution:**

1. Try excluding the problematic file temporarily:

   ```toml
   [tool.pytest-gremlins]
   exclude = ["**/problematic_file.py"]
   ```

2. Report the issue with a minimal reproduction at:
   [https://github.com/mikelane/pytest-gremlins/issues](https://github.com/mikelane/pytest-gremlins/issues)

**Related:** [Contributing](../contributing.md)

---

### Error: Cache database corrupted

**Symptom:**

```text
WARNING: Cache database corrupted at .gremlins_cache/results.db, recreating
```

**Cause:** The SQLite cache database was corrupted. This can happen due to:

- Process termination during a write
- File system issues

Concurrent access is not a cause: a database that another process holds locked is kept as it is. When it is locked as
the run opens it, [the run goes on without the cache](#warning-the-cache-database-cannot-be-used).

**Solution:**

This warning is informational - pytest-gremlins automatically recreates the cache. No action
required.

To manually clear the cache:

```bash
pytest --gremlins --gremlin-clear-cache
```

Or delete the cache directory:

```bash
rm -rf .gremlins_cache/
```

**Prevention:** Avoid forcefully killing pytest-gremlins during execution.

---

### Warning: The cache database cannot be used

**Symptom:**

```text
pytest-gremlins: warning: the cache database .gremlins_cache/results.db cannot be used (OperationalError: database is locked), so no ...
```

**Cause:** SQLite could not open `.gremlins_cache/results.db` for a reason other than corruption. The usual cause is
another process holding the file locked, such as a second pytest-gremlins run on the same project, or a backup or sync
tool. After waiting five seconds for the lock, pytest-gremlins gives up on the cache for this run.

**Solution:** The run is complete and its verdicts are correct, but every gremlin ran again and nothing was cached. The
database file and its rows are untouched, so the next run that can open it hits the cache again. Wait for the other
process to finish, then rerun. If the cause says `database disk image is malformed`, a page of the file is damaged
beyond what opening it can detect, so pytest-gremlins does not delete it for you and `--gremlin-clear-cache` cannot repair
it: delete the `.gremlins_cache/` directory yourself. With `--gremlin-clear-cache`, the notice ends
`The cache was not cleared.`, and the cache is cleared by no run until the lock is gone.

The rest of the notice reads: `The database is left as it is. Verdicts are not affected; every gremlin is run again.`

This covers a failure while the cache is being opened. If another process locks the database just after that, while old
rows are pruned, the run ends with `sqlite3.OperationalError: database is locked` instead. The rows are kept; rerun once
the other process has finished.

---

### Cache never warms across checkouts on Windows

**Symptom:** The incremental cache re-runs every gremlin after a fresh checkout, or a cache restored
from a Linux/macOS run (for example in CI) never hits on Windows, even though no code changed.

**Cause:** Test files are hashed byte for byte. With `core.autocrlf = true` (a common Windows default),
git writes files committed with LF as CRLF, so the same test file hashes differently than on a
Linux/macOS checkout. This costs cache hits only. Results stay correct, because a different hash
causes a cache miss and never serves a wrong result.

**Solution:** Make line endings deterministic, then re-checkout the files so existing CRLF files are
rewritten. Changing the setting alone does not touch files already on disk. The simplest way to re-checkout
is a fresh clone. To do it in place, commit or stash your changes first, because
`git rm --cached -r . && git reset --hard` discards uncommitted work.

Pick either remedy:

- Set `core.autocrlf=input` globally so git does not convert to CRLF on checkout. Use `--global`, not a
  repo-local setting: a fresh clone does not keep repo-local config, so it would be checked out with CRLF
  again:

  ```bash
  git config --global core.autocrlf input
  ```

- Or commit a `.gitattributes` that pins Python files to LF:

  ```text
  *.py text eol=lf
  ```

---

### Error: Test timeout exceeded

**Symptom:**

The console summary shows a `Timeout` line (it appears only when the count is above zero):

```text
Timeout: 5 gremlins (3%)
```

In the JSON report these gremlins have `"status": "timeout"`.

Their `error_output` field holds the last 1000 characters each of stdout and stderr that the run printed
before it was killed. The last test it started, or the last line it printed, shows where it hung. Nothing
is added to the console output.

**Cause:** A test took longer than the configured timeout (default: 30 seconds) when running with a
mutation active.

Common causes:

- Mutation caused an infinite loop
- Mutation caused extremely slow computation
- Test is inherently slow
- System under heavy load

In parallel and batch mode, a `TIMEOUT` is first re-run alone with the mutant active, because the
timeout may have come from contention with the other workers. If it finishes alone, it is scored
normally (a kill or a survivor). A `TIMEOUT` that repeats alone is only scored as a kill when the
same tests finish within half the timeout without the mutant. If they take longer than that, or time
out too, the gremlin is reported as `ERROR` instead (never as a kill), with the measured unmutated
time and the limit in its error text, and the terminal summary shows a line such as:

<!-- markdownlint-disable MD013 -->
```text
Warning: 3 timeouts counted as errors, not kills: without the mutant, their tests do not finish within half the 1s timeout. Raise the timeout with --gremlin-mutant-timeout or [tool.pytest-gremlins].mutant_timeout, or speed up those tests.
```
<!-- markdownlint-enable MD013 -->

and the JSON report gains a `timeout_warning` object with the count, the timeout, and the message.

**Slow tests: the 50% headroom rule and the two messages.** A timeout counts as a kill only if the same tests finish
within 50% of the limit without the mutant. A single test that takes longer than that can therefore never confirm a
timeout: every gremlin that runs it ends as `ERROR`, however long the run takes. pytest-gremlins reports this twice:

- **Before any gremlin runs**, it checks the baseline run's per-test times against the limit (after rerun scaling) and
  prints one warning on stderr when any test is over half of it:

    <!-- markdownlint-disable MD013 -->
    ```text
    pytest-gremlins: warning: 2 baseline tests took more than half the 30s mutant timeout, so a gremlin whose tests include one can only end as an ERROR, never a kill. The slowest is tests/test_report.py::test_big at 41.3s; try --gremlin-mutant-timeout 83 (at least 2x the slowest; a gremlin runs several tests together, so it may need more)
    ```
    <!-- markdownlint-enable MD013 -->

  It only warns; the run goes on. The suggested value is twice the slowest test rounded up, at least one second above
  the current limit, and never above 86400. When the slowest test is so slow that twice its time is over 86400, the
  message gives 86400 and says it is the maximum and less than 2x the slowest, so those tests may still not fit.
  A gremlin runs several tests together, so treat the value as a floor. The check
  is skipped when the baseline produced no per-test times.
- **At the end of the run**, the `Warning:` line about downgraded timeouts (and the JSON report's
  `timeout_warning.message`) also names the slowest unmutated confirmation run and the flag to try, for example
  `... The slowest unmutated run took 41.3s; try --gremlin-mutant-timeout 83 (at least 2x the slowest; ...)`. The
  JSON object's fields are unchanged.

Raise the limit with `--gremlin-mutant-timeout N` or `[tool.pytest-gremlins].mutant_timeout`. A limit already at
86400 seconds cannot rise, so both messages say so instead of suggesting a value.

**Solution:**

1. Raise the timeout with `--gremlin-mutant-timeout` or `[tool.pytest-gremlins].mutant_timeout`
   (see [Per-Mutant Timeout](configuration.md#per-mutant-timeout)), or identify slow tests and
   optimize them:

   ```bash
   pytest --durations=10
   ```

   A timeout already at the 86400-second maximum cannot be raised, so lower any reruns or rerun delays instead.

2. Narrow the run to the files you are changing with `--gremlin-targets`, so fewer gremlins (and fewer slow
   tests) run.

**Prevention:** Keep individual tests fast (under 1 second when possible).

---

### Error: Memory issues with large codebases

**Symptom:**

```text
MemoryError
```

Or the system becomes unresponsive during mutation testing.

**Cause:** pytest-gremlins instruments all source code at once, which can consume significant memory
for large codebases.

**Solution:**

1. Run mutation testing on specific paths:

   ```bash
   pytest --gremlins --gremlin-targets=src/core
   ```

2. Reduce the number of parallel workers:

   ```bash
   pytest --gremlins --gremlin-workers=2
   ```

3. Run mutation testing in batches by module:

   ```bash
   pytest --gremlins --gremlin-targets=src/auth
   pytest --gremlins --gremlin-targets=src/api
   ```

4. Exclude non-critical code:

   ```toml
   [tool.pytest-gremlins]
   exclude = ["**/migrations/*", "**/generated/*"]
   ```

**Prevention:** Start with a subset of code and expand gradually.

---

### Error: assertion rewriting is unavailable with pytest X.Y

**Symptom:** Gremlins report ERROR, and the error output begins with
`pytest-gremlins: assertion rewriting is unavailable with pytest X.Y`.

**Cause:** pytest-gremlins reuses pytest's private assertion-rewriting API so that assert messages in
gremlin runs match those of a normal run. A pytest release changed that API. Running on with plain
asserts would make tests that match assert messages fail for every gremlin and report false kills,
so the run stops instead.

**Solution:** Pin pytest to the last version that worked, and
[report the pytest version](https://github.com/mikelane/pytest-gremlins/issues) so support can be added.

---

### Error: RuntimeError - WorkerPool is not active

**Symptom:**

```text
RuntimeError: WorkerPool is not active. Use as context manager.
```

Or:

```text
RuntimeError: PersistentWorkerPool is not running. Use as context manager.
```

**Cause:** Internal error - the parallel worker pool was accessed outside its context manager.

**Solution:**

This indicates a bug in pytest-gremlins. Please:

1. Report the issue with full traceback at:
   [https://github.com/mikelane/pytest-gremlins/issues](https://github.com/mikelane/pytest-gremlins/issues)

2. As a workaround, disable parallel execution:

   ```bash
   pytest --gremlins  # without --gremlin-workers
   ```

---

### Error: Invalid worker or timeout value

**Symptom:**

The run stops before any test runs, with exit code 4 (see [Exit Codes](exit-codes.md)). For a bad worker count:

```text
python -m pytest: error: argument --gremlin-workers: Workers must be a positive integer, got '-1'
```

For a bad per-gremlin timeout:

```text
Exit: --gremlin-mutant-timeout must be a positive integer number of seconds no greater than 86400, got 0.
```

**Cause:** A `--gremlin-*` option (or the matching `[tool.pytest-gremlins]` key) is outside its allowed range.

**Solution:**

Use valid values:

- `--gremlin-workers`: a positive integer (omit it to use the CPU count)
- `--gremlin-batch-size`: a positive integer (default: 10)
- `--gremlin-mutant-timeout`: a positive integer number of seconds, at most 86400

```bash
pytest --gremlins --gremlin-workers=4
```

`workers` and `batch_size` are also configurable via `pyproject.toml`. See
[Configuration](configuration.md#complete-configuration-reference) for the full list of keys.

---

## Integration Errors

### Using pytest-cov with gremlins

pytest-cov and `--gremlins` work in the same run; you don't need `--no-cov`. For example, this
prints both the coverage table and the mutation report:

```bash
pytest --gremlins --cov=src --cov-report=term
```

pytest-gremlins strips the pytest-cov options (`--cov*` and `--no-cov*`) from `addopts` in the
subprocesses it starts, the coverage pre-scan and the gremlin runs, so pytest-cov can't take over
the pre-scan's coverage measurement. Your main run keeps its pytest-cov report. A failing
`--cov-fail-under` doesn't block mutation testing; pytest-gremlins prints a note and goes on,
and pytest's exit code still reports the coverage failure.

If coverage numbers look wrong only in runs with `--gremlins`, please
[open an issue](https://github.com/mikelane/pytest-gremlins/issues) with the pytest-cov and
coverage.py versions and your `addopts`.

### pytest-cov when plugin autoload is disabled

Gremlin runs pass `--no-cov` only when pytest-cov is loaded in your session, not merely installed. With
`PYTEST_DISABLE_PLUGIN_AUTOLOAD=1` or `--disable-plugin-autoload`, an installed pytest-cov that you did not load with
`-p` registers nothing, and gremlin runs leave `--no-cov` out. Earlier versions passed it anyway, so every gremlin run
failed with `unrecognized arguments: --no-cov`, and the run had no usable verdicts.

When autoload is disabled for gremlin runs (by the environment, or by the flag in `addopts` or `PYTEST_ADDOPTS`) and
your session loaded pytest-cov, for example with `-p pytest_cov` on the command line, gremlins loads it in the gremlin
runs under the name your session registered it with (`pytest_cov` or `pytest_cov.plugin`) and passes `--no-cov`.

### pytest-xdist when plugin autoload is disabled

Gremlin runs get `-n 0` only when they can parse it. With autoload disabled for gremlin runs (by the environment, or by
the flag in `addopts` or `PYTEST_ADDOPTS`) and pytest-xdist loaded in your session, for example with `-p xdist` or
`-p xdist.plugin` on the command line, gremlins loads it in the gremlin runs under the name your session registered it
with (`xdist` or `xdist.plugin`) and passes `-n 0`. If your session did not load xdist, `-n 0` is left out. Earlier
versions passed `-n 0` after `-p xdist` anyway, so every gremlin run failed with `unrecognized arguments: -n`.

Earlier versions that saw `-p xdist.plugin` ran gremlins without xdist at all, so a test that uses an xdist fixture
(`worker_id`, `testrun_uid`) errored under every gremlin and was reported as a kill, a false kill. Sessions whose
gremlin runs now load xdist this way add an `xdist-668` part to the cache key, so the first run after upgrading
re-tests them (one cache miss). Autoload can be disabled by the environment, by the flag in `addopts` or
`PYTEST_ADDOPTS`, or by `--disable-plugin-autoload` given only on the command line. Sessions that keep autoload on,
and sessions with autoload off but no xdist, keep their cache.

Autoload can also stay on while `addopts` or `PYTEST_ADDOPTS` holds `-p no:xdist` and your command line loads xdist
again with `-p xdist`. The command line does not reach gremlin runs, so they inherit the block and used to fail with
`unrecognized arguments: -n` on every gremlin. They now get `-p xdist` (under the name your session registered it
with) before `-n 0`, which overrides the block, and the same `xdist-668` cache key part applies to those sessions. A
bare `PYTEST_PLUGINS=xdist` needed no change.

In both setups the coverage pre-scan gets the same `-p xdist` loader. Earlier versions left it out, so a test that uses
an xdist fixture (`worker_id`, `testrun_uid`) errored in the pre-scan and its coverage was lost. A gremlin only such a
test catches was then reported as survived, and when every covering test used such a fixture the pre-scan recorded
nothing and printed the `--cov in addopts` hint. These sessions already carry the `xdist-668` cache key part, so no
further cache change applies.

---

### Using pytest-xdist with gremlins

Since v1.5.0, `--gremlins` and `-n` work together. The recommended way to run parallel
mutation testing is:

```bash
pytest --gremlins -n auto
```

This uses a two-phase model: Phase 1 distributes your test suite across xdist workers;
Phase 2 reuses xdist's resolved worker count for mutation evaluation.

**Common issues:**

**Workers crash or hang with `-n auto`:**

Reduce the worker count to give each process more memory:

```bash
pytest --gremlins -n 2
```

**You want parallel mutations without xdist test distribution:**

Use the built-in worker pool instead:

```bash
pytest --gremlins --gremlin-parallel       # all CPU cores
pytest --gremlins --gremlin-workers=4      # explicit count
```

**Running without xdist installed:**

pytest-gremlins operates in single-worker mode when xdist is absent. No error is raised.

---

### Error: SyntaxError with `from __future__ import annotations`

**Symptom:**

```text
SyntaxError: from __future__ imports must occur at the beginning of the file
```

**Cause:** In versions before v1.5.0, gremlin injection could insert code before `__future__`
imports. Python requires `__future__` imports to appear before any other statements.

**Solution:**

Upgrade to v1.5.0 or later. The instrumentation engine now inserts gremlin switches after
`__future__` imports at the AST level, so this error no longer occurs.

```bash
pip install --upgrade pytest-gremlins
```

---

### Survivors in a target first imported inside an in-process pytester run

**Symptom:**

Your tests call `pytester.runpytest()`, `runpytest_inprocess()` or `inline_run()`. The module under test is
first imported by that inner session, and gremlins that your tests do catch are reported as survivors.

**Cause:** The inner session installs its own assertion-rewrite hook at the front of `sys.meta_path`. For a
target that hook claims (a `python_files` match, a `conftest.py`, or a `pytest.register_assert_rewrite`
name), it serves the module before pytest-gremlins can instrument it. pytest-gremlins re-fronts its finder
when the inner session loads the gremlins plugin, which covers the default setup.

**Solution:**

Leave the gremlins plugin enabled in the inner session. Four inner-session settings defeat the fix, so a
target first imported there is not instrumented:

- `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`
- `-p no:gremlins`
- loading the target itself as a plugin with `-p package.module`
- loading the target itself as a plugin through `PYTEST_PLUGINS=package.module`

pytest imports `-p` and `PYTEST_PLUGINS` modules while it parses its configuration, before the point where
pytest-gremlins puts its finder back in front. A target loaded from the inner `conftest.py` through
`pytest_plugins` is fine.

In those cases, import the target in the outer test before the inner session starts. With the first two settings,
keeping the target out of `python_files` also works when that pattern is what claims it. It does not help when the
target is loaded with `-p` or `PYTEST_PLUGINS`: pytest marks every module it loads as a plugin for assertion
rewriting, whatever `python_files` says.

**Cache:** A verdict cached while this bug was present can be a survivor that your tests in fact catch. It is
never a false zap. After upgrading, a session that loads the pytester plugin misses the cache once and recomputes
those verdicts. The plugin can be loaded by `-p pytester`, `-p _pytest.pytester`, `pytest_plugins` in a
`conftest.py`, `PYTEST_PLUGINS` or `addopts`. Sessions that never load pytester keep their cache, because pytester
is the only case known to be affected.

---

### Low coverage numbers when measuring a plugin

**Symptom:**

When you run coverage on a pytest plugin (pytest-gremlins itself, or your own plugin), module-level lines
such as imports, constants and function definitions show as uncovered even though tests exercise the code.

**Cause:** This is a property of measuring coverage for pytest plugins, not a testing gap:

1. **Plugin import timing**: pytest imports the plugin module tree *before* coverage.py starts measuring.
   Module-level code runs during loading, so it shows as uncovered.

2. **Subprocess code paths**: Code that runs in a child process (worker pools, the per-gremlin subprocesses)
   needs coverage's subprocess support to be measured.

3. **In-process pytester runs**: pytester runs pytest inside or beside the main process, and coverage data
   from those runs does not reach the main report unless you configure it to.

**Solution:**

Start coverage before pytest imports the plugin, for example `coverage run -m pytest` instead of
`pytest --cov`, and enable subprocess measurement in your coverage configuration. pytest-gremlins itself
enforces `fail_under = 97` in `pyproject.toml`, so the numbers there are the result of that setup.

For contributors: see the
[Code Coverage section in CONTRIBUTING.md][coverage-docs]
for the coverage configuration this project uses.

[coverage-docs]: https://github.com/mikelane/pytest-gremlins/blob/main/CONTRIBUTING.md#code-coverage

**Related:** [Contributing Guide](https://github.com/mikelane/pytest-gremlins/blob/main/CONTRIBUTING.md)

---

### Error: Coverage collection fails

**Symptom:**

Gremlins that one or two tests should cover run the whole test suite instead. When
gremlins run one at a time (no `--gremlin-parallel` or `--gremlin-batch`), the progress lines
show every test selected, for example:

```text
Gremlin 4/120: utils_1a2b_g004 - running 250/250 tests
```

pytest-gremlins prints one of these warnings to stderr before the gremlins run, depending on what went wrong
(each prints on one line; the first two are wrapped here):

```text
Coverage collection returned no data. If you have --cov in pytest addopts, this may interfere with
gremlins' coverage-guided test selection. See https://github.com/mikelane/pytest-gremlins/issues/113
```

```text
pytest-gremlins: coverage pre-scan exceeded 120s; coverage-guided test selection disabled
(set coverage_timeout / --gremlin-coverage-timeout to raise it)
```

```text
pytest-gremlins: coverage pre-scan could not start (<cause>); coverage-guided test selection disabled, so every gremlin runs the full test suite
```

When coverage maps no test to a gremlin's line, pytest-gremlins runs all tests for that gremlin rather than
marking it survived. The verdicts stay correct, but the run is slower.

**Cause:** Coverage collection failed to map tests to source lines. Common causes:

- Source files are outside the coverage measurement scope
- Tests import modules before coverage starts
- Dynamic imports that bypass coverage
- The pre-scan ran longer than its limit (120 seconds by default)
- `--cov` in your pytest `addopts` interferes with the pre-scan

**Solution:**

1. Verify coverage is working normally:

   ```bash
   pytest --cov=src --cov-report=term-missing
   ```

2. Ensure source paths match what pytest-gremlins expects:

   ```toml
   [tool.pytest-gremlins]
   paths = ["src/mypackage"]  # Match your coverage source
   ```

3. Check for import order issues in conftest.py.

4. If the pre-scan timed out, raise `--gremlin-coverage-timeout` (up to 86400 seconds) or shard the pre-scan
   with `--gremlin-prescan-workers`. To rule coverage guidance out while you debug, pass
   `--gremlin-no-coverage-filter`. Every gremlin then runs the full suite, which is slow.

---

### Error: IDE integration issues

**Symptom:**

IDE shows errors or warnings about instrumented code, or debugging doesn't work correctly during mutation testing.

**Cause:** pytest-gremlins modifies code at runtime, which IDEs can't see.

**Solution:**

1. **For debugging:** Run without mutation testing first:

   ```bash
   pytest tests/test_specific.py
   ```

2. **For IDE analysis:** The original source is unchanged; IDE analysis should work normally on
   your source files.

3. **For test discovery:** pytest-gremlins doesn't affect test discovery. If tests aren't
   discovered, check your IDE's pytest configuration.

---

### Error: CI/CD environment issues

**Symptom:**

Mutation testing works locally but fails in CI with:

- Permission errors
- Missing dependencies
- Timeout errors

**Cause:** CI environments have different configurations than local development.

**Solution:**

1. **Permission errors:** Ensure the CI user can write to the cache directory:

   ```yaml
   # GitHub Actions
   - name: Run mutation testing
     run: |
       mkdir -p .gremlins_cache
       pytest --gremlins
   ```

2. **Timeout errors:** The timeout defaults to 30 seconds. If tests are timing out, raise it with
   `--gremlin-mutant-timeout`, optimize the tests, or exclude slow tests from mutation testing.

3. **Memory limits:** Reduce parallelism:

   ```bash
   pytest --gremlins --gremlin-workers=2
   ```

4. **Cache not persisting between runs:** Store the cache as an artifact:

   ```yaml
   # GitHub Actions
   - uses: actions/cache@v4
     with:
       path: .gremlins_cache
       key: ${{ runner.os }}-gremlins-${{ hashFiles('src/**/*.py', 'tests/**/*.py', 'pyproject.toml') }}
       restore-keys: |
         ${{ runner.os }}-gremlins-
   ```

   The cache is used only when you run with `--gremlin-cache`. For the full recipe, including saving the cache
   when a gate fails, see [CI Integration](../cookbook/ci-integration.md). If you test several Python versions,
   put the version in the key too (see
   [matrix builds](../cookbook/ci-integration.md#matrix-builds-put-the-python-version-in-the-outer-key)).

---

## Why did my mutant survive?

Not every survivor points to a weak test. Sometimes pytest-gremlins reports a gremlin as a
survivor even though a test *does* exercise the mutated code — because the code your test runs
is not the code the gremlin mutated. This section covers the non-obvious ways a mutation can
become invisible to the tests that appear to cover it.

### Closure-captured callables

**Symptom:**

A gremlin on a small helper function is reported as a survivor, and no test you write against
the object that uses the helper will zap it — even a test that clearly depends on the helper's
return value.

Consider a Pydantic model that stamps each record with a creation time:

```python
from datetime import UTC, datetime

from pydantic import BaseModel, Field


def _now() -> datetime:
    return datetime.now(tz=UTC)


class HistoryEntry(BaseModel):
    timestamp: datetime = Field(default_factory=_now)
```

pytest-gremlins produces a gremlin that mutates `_now` to return `None`. You have a test that
builds a `HistoryEntry` and asserts its `timestamp` is a `datetime`, so you expect the gremlin
to die. It survives.

**Cause:**

The mutation is real, but the test never runs it. When gremlins mutates `_now`, it rebinds the
*module-level name* `_now` to the mutated version. That works for callers that look the name up
at call time, such as `_now()` inside another function body.

`Field(default_factory=_now)` does not look the name up at call time. It captures the function
*object* `_now` references — the original, un-mutated `_now` — at **class-definition time**,
which is import time. Pydantic stashes that object on the field and calls it directly whenever a
`HistoryEntry` is instantiated. Rebinding the module global afterward has no effect on the
reference Pydantic already holds, so `HistoryEntry()` keeps calling the original function. The
gremlin's mutated `_now` is never on the code path your test exercises, so the gremlin survives
invisibly.

This is a general Python behavior, not a Pydantic quirk. Any construct that captures a callable
by reference at import or definition time hides mutations of that callable the same way:

- `Field(default_factory=fn)` (Pydantic)
- `dataclasses.field(default_factory=fn)`
- Decorator registration that runs at import time, e.g. `@app.route(...)` storing the handler in
  a routing table
- `functools.partial(fn, ...)` assigned to a module-level constant

In each case the captured reference is resolved once, when the module loads, and pytest-gremlins
mutates the name afterward. The two never meet.

**Solution:**

Test the mutated function *directly*, not only through the object that captured it. A direct test
gives the mutation a code path that actually resolves the `_now` name at call time:

```python
def test_now_returns_a_timestamp() -> None:
    assert _now() is not None
```

With this test in place, the gremlin that makes `_now` return `None` finally has a test that runs
the mutated name, and the survivor gets zapped.

The broader rule: cover small factory and helper functions with their own tests, in addition to
any integration test that reaches them through a model, dataclass, decorator, or `partial`. The
integration test proves the wiring; the direct test gives every mutation of the helper somewhere
to fail.

---

## Getting Help

### Debugging Tips

1. **Enable verbose output:**

   ```bash
   pytest --gremlins -v
   ```

2. **Run on a single file first:**

   ```bash
   pytest --gremlins --gremlin-targets=src/mymodule.py tests/test_mymodule.py
   ```

3. **Generate an HTML report for detailed results:**

   ```bash
   pytest --gremlins --gremlin-report=html
   ```

   Then open `coverage/gremlins/index.html` in your browser for a detailed breakdown of all gremlins and
   their status.

4. **Rule out cache issues:** the cache is off unless you pass `--gremlin-cache`, so run without that flag. To
   start from an empty cache, clear it before the run:

   ```bash
   pytest --gremlins --gremlin-cache --gremlin-clear-cache
   ```

### Reporting Issues

If you encounter a bug not covered here:

1. **Search existing issues:**
   [https://github.com/mikelane/pytest-gremlins/issues](https://github.com/mikelane/pytest-gremlins/issues)

2. **Create a new issue** with:

   - pytest-gremlins version (`pip show pytest-gremlins`)
   - Python version (`python --version`)
   - Operating system
   - Full error traceback
   - Minimal code to reproduce the issue
   - Configuration (pyproject.toml snippet)

3. **Include your environment:**

   ```bash
   pip freeze
   ```

   Paste the output into the issue.

### Community Resources

- **GitHub Discussions:**
  [https://github.com/mikelane/pytest-gremlins/discussions](https://github.com/mikelane/pytest-gremlins/discussions)
- **Issue Tracker:**
  [https://github.com/mikelane/pytest-gremlins/issues](https://github.com/mikelane/pytest-gremlins/issues)

### Related Documentation

- [Getting Started](getting-started.md) - Installation and first run
- [Configuration](configuration.md) - All configuration options
- [Operators](operators.md) - Mutation operator reference
- [Reports](reports.md) - Understanding output and reports
