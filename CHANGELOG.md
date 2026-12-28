# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## v1.19.0 (2026-12-25)

**This release fixes three ways a run could report a wrong verdict: two in `--gremlin-cache`, and one when `--basetemp`
is set. It also adds the first public Python API, `pytest_gremlins.api`.**

### Upgrade notes

- **The first run after upgrading rebuilds the cache once.** With `--gremlin-cache`, results cached by an earlier
  release are not reused, because some of them can be wrong (see Fix). (#1306)
  [docs](guide/compatibility.md#cache-markers)
- **Your score may drop if you set `--basetemp`.** Overlapping gremlin runs used to share that folder and could delete
  each other's files, which counted as kills. Those kills were never real, and they are gone. (#1319)
  [docs](guide/configuration.md#each-gremlin-run-has-its-own-temporary-folder)
- **An edit can re-test more gremlins than before.** With `--gremlin-cache`, editing a file now re-tests every gremlin
  that reaches it through imports, not only the gremlins in that file. Working out what each gremlin reaches also takes
  longer on large projects. (#1306)
  [docs](api/cache.md#imported-source-files)
- **`killing_test` in the JSON report is now a test's node id.** It used to be `unknown` for almost every killed
  gremlin. The Stryker report's `killedBy` changes the same way. A script that compares the value with `unknown` needs
  an update. (#1300)
  [docs](guide/reports.md#field-reference)
- **A temporary folder that cannot be made now stops the run.** When `--basetemp` or `PYTEST_DEBUG_TEMPROOT` names a
  read-only folder or a file, the run ends with exit code 4 before any gremlin runs. (#1319)
  [docs](guide/configuration.md#each-gremlin-run-has-its-own-temporary-folder)

### Feature

- **A public Python API.** `pytest_gremlins.api.run()` runs a mutation pass from Python and returns each gremlin's
  verdict, the test that killed it and the phase it failed in. A plan function can choose which gremlins run, in what
  order and against which tests. With `--gremlin-batch`, plan entries with different tests share one worker pool. A
  script must call `run` under `if __name__ == '__main__':`. (#1297, #1298, #1300)
  [docs](guide/api.md#run-a-pass)
  [docs](guide/compatibility.md#programmatic-api)
- **Reports name the test that killed each gremlin.** The HTML, JSON and Stryker reports now give the node id of the
  first test that failed, in serial, `--gremlin-parallel` and `--gremlin-batch` runs. (#1300)
  [docs](guide/reports.md#field-reference)

### Fix

- **Stale verdicts after editing an imported file.** With `--gremlin-cache`, editing a module that the mutated file or
  its tests import did not retire the cached verdict, so a run could report a result that was no longer true. (#1306)
  [docs](api/cache.md#imported-source-files)
- **Cached verdicts reused under another Python version.** The same tests can kill a gremlin on one Python version and
  miss it on another. The cache now keeps each interpreter's and platform's verdicts apart. If a CI matrix shares one
  cache, add the Python version to its key, or all but one job starts cold. (#1318)
  [docs](cookbook/ci-integration.md#matrix-builds-put-the-python-version-in-the-outer-key)
- **False kills and errors from shared temporary folders.** Gremlin runs that overlapped could delete each other's
  `tmp_path` files when `--basetemp` was set, and could crash while cleaning up pytest's default folder. Each run now
  has its own folder. (#1319)
  [docs](guide/configuration.md#each-gremlin-run-has-its-own-temporary-folder)
- **`selected_tests` was missing for cached verdicts.** The JSON report now lists the tests behind a verdict read from
  the cache, as it does for a fresh one. (#1297)
  [docs](guide/reports.md#field-reference)

### Internal

- Added a speed scorer that also checks that verdicts match a cold run, with cachetools, attrs and humanize as sample
  projects. (#1307, #1311, #1314)
- Added a fixture project that tells a real kill from an order-dependent failure. (#1294)
- Fixed two flaky tests. (#1310)

## v1.18.0 (2026-12-22)

**`--gremlin-report` can now write a Stryker mutation-testing report and a SonarQube generic issue file directly, so
neither needs a hand-written conversion step.**

(cache kept: the guarded files changed only in report paths, error and report wording, docstrings, the removal of
unused classes and when pool semaphores are freed; no verdict or cache key changes)

### Upgrade notes

### Feature

- **Stryker and SonarQube reports from a run.** `--gremlin-report` and the `report` key in `pyproject.toml` accept
  `stryker` and `sonarqube`. They write `coverage/gremlins/stryker-mutation-report.json` and
  `coverage/gremlins/sonarqube-issues.json` next to the other reports, with file paths relative to the project
  root. If either file cannot be written, the run says so and still writes the other reports. (#1245, #1290)
  [docs](guide/reports.md#writing-the-report-from-a-run)
  [docs](guide/reports.md#sonarqube-export)
  [docs](guide/configuration.md)
- **A custom operator's `description` now shows in reports.** When its `get_description()` is missing or gives no
  usable text, a custom gremlin's report text now reads the operator's `description` before falling back to
  `<name> mutation`. (#1246, #1273)
  [docs](guide/extensibility.md#method-details)

### Fix

- **`SonarQubeExporter` garbled paths in a sibling directory.** A file in a directory that shares the project root's
  prefix (`/a/proj2` under `/a/proj`) lost part of its path, and symlinked paths were not made relative. Both now use
  the same whole-component rule as the new Stryker report. (#1290)
  [docs](guide/reports.md#using-sonarqubeexporter)
- **An unknown `--gremlin-operators` name now says where a custom operator must be registered.** A custom operator
  registered in a `conftest.py` that pytest loads only during collection is not known yet when operator names are
  checked, so the run exits with code 4. The error now names the places where registration works. (#1247, #1274)
  [docs](guide/extensibility.md#registration)
- **Fewer `resource_tracker` errors on macOS with parallel runs.** The worker pool no longer leaves its semaphores to
  the cyclic garbage collector, which could finalize them at an awkward moment. (#1262, #1266)
  (no docs: frees resources sooner and changes no documented behavior)

### Internal

- Removed the unused `DistributionStrategy`, `RoundRobinDistribution` and `WeightedDistribution` classes from
  `pytest_gremlins.parallel.distribution`. The plugin never used them, and no Python API is public. (#1272)
- CI runs the cookbook recipes (#1260, #1265, #1270), flags drift between the documented action inputs and the
  action's latest release (#1259), and keeps the framework recipe tests out of the release gate (#1269).
- pip-audit ignores Pillow CVE-2026-137940, which affects only the docs toolchain, until a fix ships (#1291, #1292).
- The docs-freshness review now searches every page that mentions a changed behavior (#1256).

### Documentation

- Gremlin id examples use real hashes and full ids (#1268).
- Fixed the cookbook recipe YAML, the API key header and the pytest-cov check (#1264).

## v1.17.1 (2026-12-20)

**When a baseline test is too slow for its gremlins' timeouts to be confirmed, pytest-gremlins now says so before any
gremlin runs and names a `--gremlin-mutant-timeout` to try, instead of letting those gremlins end as errors unexplained.**

(cache kept: the guarded files changed only to measure test durations and to word the new warnings; no verdict or
cache key changes)

### Upgrade notes

### Feature

- **An early warning about baseline tests too slow to confirm a timeout.** The unmutated baseline run already times
  every test. When one takes more than half the mutant timeout, a gremlin whose tests include it can only end as an
  ERROR, never a kill, so pytest-gremlins now warns before the gremlins run, names the slowest test and suggests a
  `--gremlin-mutant-timeout` to try. The end-of-run timeout warning (terminal and the JSON report's
  `timeout_warning.message`) also names the slowest unmutated run and a limit to try. The JSON schema is unchanged.
  (#1215, #1250)
  [docs](guide/troubleshooting.md#error-test-timeout-exceeded)

### Fix

### Internal

### Documentation

- Fixed drift between the docs and the code: gremlin ids and examples in the API reference (#1240), troubleshooting,
  FAQ and comparison (#1239), the core guide, reports and operator pages (#1241), and the architecture and design
  pages (#1242).
- Rewrote the CI cookbook for action v1.3.0 and fixed its recipes (#1248), and verified the framework cookbook
  recipes against real runs (#1249).
- Brought the contributor notes in `CLAUDE.md` in line with the architecture (#1251).

## v1.17.0 (2026-12-19)

**A run where gremlins error no longer looks like a clean result: the terminal summary, JSON, HTML, history and
Stryker reports now say how much of the run reached a verdict, a failed run has no score instead of 0%, and the new
`--gremlin-min-completeness-pct` gate can fail the session when too few gremlins reach a verdict.**

(cache kept: the guarded source changed only in how results are reported and how the session exits, not in which
gremlins exist or what verdict one gets: the completeness fields and run status in the score (#1198), no score for failed
runs in history, HTML and Stryker (#1201, #1225), the terminal summary lines and the head-and-tail cut of overlong
stderr in `error_output` (#1202), the completeness gate (#1206), the exit gates and report files without the terminal
reporter (#1209, #1222) and `schema_version` in the JSON report (#1218); each change was reviewed in its own PR with no
cache marker raised)

### Upgrade notes

- **`history.json` and the Stryker export can now hold `null` scores.** A failed run (every eligible gremlin
  errored) or a run with no eligible gremlin writes `score: null` to its history entry, and a file whose eligible
  gremlins all errored is `null` in `by_file`, where earlier versions wrote `0.0`. The Stryker report writes
  `mutationScore: null` for the same runs, and the Stryker Dashboard rejects that upload, so skip it for those runs.
  A script that reads these numbers must skip `null`. History entries also gain `evaluation_status`, `eligible`,
  `evaluated`, `error` and `completeness`, and `score` and `by_file` are stored unrounded, where earlier versions
  rounded them to 2 decimals. The full Stryker report gains an `evaluation` object under `config.pytestGremlins`.
  (#1201, #1225)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#trend-chart)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#using-strykerexporter)

- **The JSON report gains fields and a schema version.** `summary` adds `eligible`, `evaluated`, `evaluated_score`,
  `completeness` and `evaluation_status`; each `files` entry adds `timeout`, `error`, `pardoned` and the same five
  evaluation fields; and the report adds a top-level `schema_version` (now `1`). Existing fields keep their meaning.
  A consumer that rejects unknown keys must accept these. (#1198, #1216, #1218)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/report-schema/#schema-version)

### Feature

- **The score now reports evaluation completeness.** The JSON report's `summary` adds `evaluated_score` (the score
  among gremlins that reached a verdict), `completeness` (the share of eligible gremlins that did) and
  `evaluation_status` (`complete`, `partial`, `failed` or `no_eligible_gremlins`). `percentage` keeps the
  conservative score, with errors in the denominator. (#1198)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#field-reference)
- **The terminal summary states the run status and the score.** After the counts it says whether the run was
  complete, partial or failed, and prints the conservative score, the score among evaluated gremlins and
  completeness. Every percentage is rounded down, so a run with a survivor never shows 100%. When gremlins error, it
  lists the top errored gremlins with the last line of their output. Stderr longer than 2000 characters now keeps its
  start and its end, so the exception line survives in `error_output`. (#1202)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#console-output-sections)
- **Failed runs have no score in the HTML report.** When every eligible gremlin errored, or none was eligible, the
  Mutation Score card and gauge read `n/a` and a line under the summary says why; a partial run also shows the score
  among evaluated gremlins. The per-file chart leaves out files whose gremlins all errored and lists them below it as
  `n/a` with their error count. (#1201, #1225)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#failed-and-partial-runs)
- **A completeness gate.** `--gremlin-min-completeness-pct=PCT`, or `min-completeness-pct` in `pyproject.toml`,
  fails the session with exit code 1 when fewer than `PCT` percent of eligible gremlins reach a verdict. It is off by
  default. (#1206)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#completeness-gate)
- **A published, versioned JSON Schema for the JSON report.** The schema ships with the package, and each report
  carries a top-level `schema_version` naming the schema it follows. (#1216, #1218)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/report-schema/#schema-version)

### Fix

- **The pardon and completeness gates were skipped with `-p no:terminal`.** They are now decided when the session
  finishes, so the exit code is the same without the terminal reporter, and a failing gate's line goes to stderr.
  (#1209)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/verdicts/#pytests-exit-code)
- **`--gremlin-report` files were not written with `-p no:terminal`.** The HTML and JSON reports are now written when
  the session finishes, and the lines saying where they went go to stderr. A report writer that fails no longer
  stops the exit gates from running. (#1222)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#reports-without-the-terminal-reporter)

### Internal

- Contract tests pin the exit code of every `--gremlins` run path. (#1219)
- A release now runs the previous release and the new one on a fixed sample project, cold and warm, and fails
  when any verdict differs without a stated reason. (#1226)

### Documentation

- A new Exit Codes page lists every code a `--gremlins` run can end with and what does not change it. (#1219)
- A new Compatibility page says what patch, minor and major releases may change, and which release gate
  enforces each rule. (#1228)

## v1.16.1 (2026-12-16)

**A failed write no longer empties `history.json`, Windows parallel runs no longer leave test commands running after
teardown, and pytest-xdist 3.9.0's new `--ramp` option no longer reaches gremlin subprocesses.**

(cache kept: the guarded source changed in ways that cannot change a verdict or which gremlins exist: type annotations
and type-checker comments across `src` (#1153, #1161, #1191), invalid-input errors that no run can reach (#1153), the
session root read through the typed `config.rootpath` (#1162), the history write (#1171), the xdist option strip for
child processes (#1177) and the Windows pool teardown that runs after verdicts are scored (#1181); each change was
reviewed in its own PR with no cache marker raised)

### Fix

- **A history write that failed partway lost the saved score history.** `history.json` is now written to a
  temporary file next to it and then replaces it, so a full disk or an I/O error leaves the previous entries on
  disk. (#1171)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#terminal-notices)
- **On Windows, a test command could outlive a parallel run's pool.** A worker could start a test command after the
  teardown had listed its process tree, and that command was then missed. The teardown now suspends every worker
  before it lists their trees, and a worker that `taskkill` cannot end is ended directly. (#1174, #1181)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#a-hung-worker-cannot-stall-a-parallel-run)
- **pytest-xdist 3.9.0's `--ramp` option reached the coverage pre-scan and the gremlin subprocesses.** A `--ramp` in
  `addopts` or `PYTEST_ADDOPTS` is now stripped with its value, like the other xdist options. (#1172, #1177)
  (no docs: restores the documented behavior that xdist options do not reach gremlin subprocesses)

### Internal

- ty 1.4.0, with every rule an error, is now the only type checker. It gates `src`, `tests`, `scripts`,
  `benchmarks`, `examples`, `demo` and the root helper files in CI at Python 3.11 and 3.14, and in the pre-commit,
  pre-push and tox `typecheck` hooks. mypy and every `# type: ignore` comment are removed. (#1145, #1152, #1153,
  #1161-#1164, #1166, #1167, #1180, #1182, #1185, #1187, #1188, #1190, #1191)
- `All Checks Passed` now fails when Type Check fails on a change outside `src`. (#1191)
- The plugin reads the session root from the typed `config.rootpath` instead of the legacy `config.rootdir`; the
  path is the same. (#1162)
- Test robustness: every `runpytest_subprocess` caller shares `utf8_child_output`, with a guard (#1176, #1184), and
  the code-span linearity checks count regex work instead of timing it (#1183).
- Bumped pytest-xdist to 3.9.0, ruff to 0.17.7 and types-pyyaml to 6.0.12.20261206. (#1168, #1169, #1170)

## v1.16.0 (2026-12-11)

**A gremlin that hangs inside a `--gremlin-batch` batch no longer holds up the whole batch, a timed-out gremlin now
shows where it hung, and an operator that fails to load is skipped with a warning instead of crashing the run.**

### Upgrade notes

- **The first run after upgrading rebuilds the cache once.** A run with a non-default operator set (for example
  `--gremlin-operators=boolean`) now records its operators in the cache key, so its verdicts can no longer be served
  to a default run as false kills. Entries cached before this cannot say which operators produced them, so the cache
  is thrown away once and every project starts cold. Later runs reuse the cache as before. (#789, #1135)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/architecture/incremental-analysis/#cache-invalidation-rules)

### Fix

- **An operator whose constructor raised crashed the whole run with an INTERNALERROR.** It is now skipped with a
  `GremlinOperatorWarning` naming the operator and the exception, and the other operators still run. If every
  selected operator fails, the run stops with a usage error naming each one. Thanks to @Dodothereal for the
  approach (#905). (#789, #1135)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/extensibility/#operator-constructor-failures)
- **A gremlin that hung inside a `--gremlin-batch` batch held up the whole batch.** Each gremlin in a batch now has
  its own deadline. Past its timeout plus the grace margin, the worker is killed, the gremlin counts as a timeout
  and is re-run alone, and the gremlins the batch had not reached run again on a fresh worker. (#986, #1142)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#a-hung-worker-cannot-stall-a-parallel-run)
- **Ending a hung worker could leave test commands running.** On Linux and macOS, a worker could start a test
  command between the moment the parent listed the processes to kill and the kill itself; the workers are now stopped
  before the list is read. On Windows, the parent now ends every process below the workers before it ends the
  workers themselves. This applies to `--gremlin-parallel` and `--gremlin-batch` runs. (#976, #1142)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#a-hung-worker-cannot-stall-a-parallel-run)
- **A timed-out gremlin gave no hint of where it hung.** Its `error_output` now holds the last 1000 characters of
  the test command's stdout and of its stderr, and the Stryker export's `statusReason` keeps the end of that output.
  Both can contain your tests' own output, so do not publish reports from runs whose tests print secrets.
  (#984, #1137)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#error-test-timeout-exceeded)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#stryker-dashboard-export)
- **Coverage pre-scan shards and their child processes could outlive the run.** Each shard now starts in its own
  process group and is registered for cleanup, so a timeout, an interrupt or a SIGTERM ends its whole process tree.
  (#983, #1140)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/architecture/parallelization/#worker-timeout)

### Internal

- Define the built-in operator list once, for the transformer and the cache key alike. (#1134, #1136)
- Publish only the gated changelog entry as the GitHub release body. (#1128)
- Replace timing-based assertions with operation counts, and tolerate macOS permission errors in the process-group test
  helpers. (#1124, #1125, #1129, #1131, #1133)
- Batch the December 10 Dependabot bumps and clear the filelock CVEs. (#1127)

### Documentation

- Drop the manual PyPI deployment approval from the release process. (#1121)

## v1.15.1 (2026-12-02)

**A crashed parallel worker no longer leaves a cached ERROR behind, interrupted batch runs keep their finished
work, and warnings you can act on now show up in the terminal.**

(cache kept: ERRORs from crashed pool workers that were cached before this fix are not purged; they refresh when
the gremlin's source or tests change, or when the cache is cleared)

### Fix

- **A gremlin whose parallel worker crashed was cached as ERROR and replayed on every run.** When a worker dies (for
  example, killed for running out of memory), its gremlins are still reported as ERROR, but the verdict is no longer
  cached, so the next run tests them again. (#981, #1068)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/architecture/parallelization/#cached-results)
- **An interrupted `--gremlin-batch` run kept nothing in the cache.** Each batch's verdicts are now cached as soon as
  that batch finishes, so a rerun skips the batches that completed. (#1093)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#incremental-caching)
- **A `--gremlin-batch` run sent SIGINT on its main process kept running every queued batch.** It now drops the queue,
  kills the workers and exits within seconds, like `--gremlin-parallel`. A second Ctrl-C while the workers are being
  killed no longer skips the kill in either mode. (#1095)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#a-hung-worker-cannot-stall-a-parallel-run)
- **A slow or hung `ps` could delay the exit of an interrupted run by about 20 seconds per worker.** Listing the
  workers' child processes now shares one 10-second budget across all workers. (#1099)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#terminal-notices)
- **Warnings you could act on were hidden in pytest's log capture.** Unknown or dead pragmas, unreadable history
  files, workers that may outlive the run and similar warnings now print as `pytest-gremlins: warning: ...` lines in
  the terminal summary. (#1090)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#terminal-notices)
- **An unreadable `history.json` printed three notices for one problem.** It now prints one, naming the file and the
  cause, and a corrupt history file no longer crashes the HTML report. (#1103)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#terminal-notices)
- **`--gremlin-explain` and the `--gremlins` progress output crashed on a non-UTF-8 console.** A test name or module
  name such as `café.py` on an ascii or cp932 stdout raised `UnicodeEncodeError`; such characters now print as
  backslash escapes. (#1097, #1101)
  (no docs: fixes a crash and changes no documented behavior)

### Internal

- Make the #1103 history tests pass on Windows. (#1106)
- Retire the `cut-release.yml` fallback workflow. (#1088)
- Add the project charter for agents. (#1098)
- Bump dev dependencies, including pyyaml 6.0.4. (#1087, #1107)

## v1.15.0 (2026-11-25)

**Interrupted parallel runs now stop cleanly, gremlin runs read the same config as your session, and the release
pipeline is gated end to end.**

### Upgrade notes

- **The first run after upgrading rebuilds the cache once.** The runner marker changed, so every cached verdict is
  dropped and the first run re-runs every gremlin; after that the cache warms again. (#1038)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/architecture/incremental-analysis/#version-compatibility)

### Fix

- **Ctrl-C on a `--gremlin-parallel` run could leave workers running or run every queued gremlin.** However many
  times you press it, gremlins still waiting in the queue are now dropped and every worker is killed, so the run
  exits within seconds. (#980, #1082)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#a-hung-worker-cannot-stall-a-parallel-run)
- **A gremlin run could read a different config file than your session.** A child run on one test file could pick up
  a nested `pytest.ini` your session never read and skip the root `conftest.py`, so verdicts could differ from the
  baseline. Gremlin runs and the coverage pre-scan now read the config file, rootdir and `confcutdir` your session
  used, including relative path settings from `PYTEST_ADDOPTS`. (#1023, #1038)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#flaky-tests-and-pytest-rerunfailures)
- **The `--gremlin-explain` help showed a bare `g001` instead of a full gremlin id.** It now shows an id such as
  `calculator_e336_g001`, the format the docs describe. Thanks to @Dodothereal (#746). (#711, #1055)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#explaining-a-survivor)
- **Timeout messages told you to raise a limit that was already at the 86400-second maximum.** They now say the limit
  is at the maximum and to lower any reruns or rerun delays, or speed up the tests. This covers the downgraded-timeout
  warning and the coverage pre-scan notice. (#944, #1040)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#per-mutant-timeout)

### Internal

- Tag and dispatch `release.yml` from main when a release PR merges. (#1072)
- Run the release PR version guard from the default branch. (#1071)
- Require a minor bump when a cache marker changes. (#1070)
- Fail the release while a `release-blocker` issue is open. (#1066)
- Run each CI job on the Python version it requests. (#1065)
- Fix a regression from #1038, before release, where relative path settings in `PYTEST_ADDOPTS` resolved inside the
  installed package. (#1037, #1067)
- Reject changelog entry shapes the docs gate and the renderer read differently. (#1063)
- Add a dry-run tag-release workflow on push to main. (#1061)
- Add the `prepare_release.py` script that cuts a release branch. (#1054)
- Gate version changes in pull requests with the release PR gates. (#1050)
- Add steward house rules for PR Steward and `/ship` watches. (#1081)

### Documentation

- Explain why mutation switching is fast, with the code it emits. (#1058)
- Remove the local release script and make the release docs agree. (#1048)

## v1.14.3 (2026-11-16)

**Instrumentation no longer hangs when another library has linked AST nodes to their parents.**

v1.14.2 was tagged but never published to PyPI: its release run hung on this bug. This release is the first to ship
the v1.14.2 changes listed below.

(cache kept: no stored verdict, gremlin id or cache key changes. `copy_ast` now copies only each node's declared
fields; a normal tree copies exactly as before, and a process where the hang occurred never finished, so it never
wrote a cache entry.)

### Fix

- **Instrumentation hung in a process where another library had linked AST nodes to their parents.** Libraries such
  as griffe and `executing` set a `parent` attribute on AST nodes, and Python shares one `Load` node across every
  parsed tree, so copying a tree followed that link into the other library's tree and never finished. Affected
  v1.14.0 to v1.14.2. (#1027, #1028)
  (no docs: fixes a hang and changes no documented behavior)

## v1.14.2 (2026-11-16)

**A `--gremlins` run with nothing to mutate no longer stops on the rootdir `@file` check, and a failed collection-kill
check no longer starts extra test collections.**

(cache kept: no stored verdict, gremlin id or cache key changes. The rootdir `@file` check only moved to after source
discovery, so it decides whether a run stops, never what a gremlin scores. The collection-kill fix stops queued checks
after the first failure or interrupt; it changes how a failed check ends, not the verdict any check produces. The
`PYTEST_ADDOPTS` parsing and node-id helper changes are refactors that keep every caller's output identical, and the
sharded coverage pre-scan only filters a `ResourceWarning`.)

### Fix

- **A `--gremlins` run with no sources to mutate stopped with exit 4 on the rootdir `@file` check.** The check now
  runs only when there are sources to mutate, as the node-id check already did, so such a run ends with "No gremlins
  found" and exits 0 again. Runs with sources still stop with exit 4 and the same message. With `-n`, the stop now
  comes after the test session instead of at startup. (#973, #977)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#error-gremlin-runs-start-in-the-rootdir)
- **A failed or interrupted collection-kill check could start another unmutated test collection.** Checks still
  queued after the first failure, Ctrl-C included, now stop instead of starting a new pytest subprocess. (#1022,
  #1024)
  (no docs: stops extra subprocesses after a failure and changes no documented behavior)

### Internal

- `PYTEST_ADDOPTS` is parsed in one place for its three readers. (#936, #970)
- Removed node-id fallbacks that production could no longer reach, and two wrappers around
  `strip_marker_suffix`. (#589, #978)
- The release workflow gates on main CI's test matrix for the tagged commit instead of rerunning it, and fails if any
  `wip` test exists. Its own copy of the matrix had drifted from CI's: it lacked `GREMLINS_COVERAGE_OTHER_PLATFORM`,
  which failed v1.14.1's first release run on Windows coverage. (#1012, #1013, #1014, #1017)
- CI test jobs run in parallel with pytest-xdist, and small and medium tests no longer assert wall-clock durations.
  (#1016, #1019, #1021, #1022, #1024)
- Bumped pytest, mypy, ruff, coverage, tox, tox-uv, types-pyyaml and softprops/action-gh-release. (#963, #964,
  #989-#994)

## v1.14.1 (2026-11-13)

**This release publishes everything listed under 1.14.0. Nothing in the package changes beyond that.**

1.14.0 was tagged but never published to PyPI, because two release-gate tests failed on the tagged commit. Upgrading
from 1.13.2 therefore brings in every 1.14.0 change. Read the
[1.14.0 notes](https://pytest-gremlins.readthedocs.io/en/latest/changelog/#v1140-2026-11-13) before upgrading,
especially their upgrade notes.

### Internal

- The `check_cache_kept.py` tests no longer read the repository's real release tags. Two of them started failing as
  soon as `v1.14.0` was tagged, which stopped that release. (#1007, #1009)

## v1.14.0 (2026-11-13)

**An interrupted run now keeps the results it finished, the coverage pre-scan can be sharded across processes, a hung
worker or runaway mutant is ended at its deadline along with everything it started, and the cache sees helper
modules, conftest files and config files it used to miss.**

(cache kept: no verdict stored by v1.13.2 is reused wrongly. Every cache-key change adds an input to the key or a
key part that only the affected sessions carry, so an affected entry misses once and every other session keeps its
keys byte for byte. Gremlin ids, mutations and verdict rules are unchanged: built-in operator output is identical,
and deep operator chains keep their ids and only add gremlins to files that failed to instrument before. The other
guarded changes, which are config validation, the executor removal, the pre-scan rootdir, writing results during
the run, the per-hook session lookup, the per-gremlin deadline for a hung worker, ending the whole process tree of
a timed-out or interrupted run, and the isolation and failure log of pre-scan shards, change no stored verdict:
they change how a run is ended, which processes it leaves behind and what it prints when a shard fails. A gremlin
that timed out before still scores TIMEOUT, and a hung worker never produced a verdict to store.)

### Upgrade notes

- **A bad `--gremlin-operators` name now stops the run, and empty entries in `--gremlin-operators` and
  `--gremlin-targets` are dropped.** An unknown operator exits 4 with the list of valid names instead of being
  ignored. `--gremlin-targets=src/pkg/a.py,` used to turn the trailing empty entry into `.` and mutate the whole
  project. It now targets only `src/pkg/a.py`, so such runs report fewer gremlins. (#785, #940)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#key-spelling-validation-and-unknown-keys)
- **`--gremlin-executor=fork` and `--gremlin-executor=inprocess` are removed.** Neither could run a gremlin, and
  both already failed at configure time. They now exit 4 with a message that says so. An unknown executor value
  without `--gremlins` is no longer rejected, as with every other `--gremlin-*` option. (#532, #955)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#performance-options)
- **Projects with helper modules, collected-test helpers or conftest-defined operators miss the cache once.** Editing
  a non-test `.py` file under the test root, a helper defined in a collected test file, a conftest that defines an
  operator, or a project module that such a conftest imports now changes the key of the affected gremlins. Before,
  the cached verdict was replayed. Projects with none of these keep their cache. (#760, #899, #910, #911, #922, #924,
  #926, #933)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/api/cache/#invalidation-rules)
- **Sessions that use `-c` or load xdist with plugin autoload off miss the cache once.** Gremlin runs now read the
  `-c` file and load xdist as the session does, so verdicts cached from the old runs are recomputed. Other sessions
  keep their cache. (#668, #685, #951, #925, #928, #954)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#pytest-xdist-when-plugin-autoload-is-disabled)

### Feature

- **`--gremlin-prescan-workers N` shards the coverage pre-scan across parallel processes.** On a 4,000-test suite
  the pre-scan took 37.7 s with one worker, 19.4 s with two and 10.1 s with four. The default of 1 is unchanged. If
  any shard fails, test selection is turned off with the same notices as a failed single-process pre-scan.
  (#527, #952)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#parallel-coverage-pre-scan)
- **The cache file no longer grows with every edit.** After collection, the rows left behind by an edited source
  file are deleted, so `results.db` holds only rows a later run can read. (#930, #934)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/api/cache/#pruning-stranded-rows)
- **Reports show a custom operator's own description.** A custom operator's `get_description(original, mutated)` text
  replaces `<name> mutation`, so two gremlins on one call chain read differently. (#765, #921)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/extensibility/#method-details)

### Fix

- **A hung worker in a parallel run is now ended at the per-gremlin deadline.** A gremlin whose worker stopped
  answering used to hold up the whole run. The parent now ends the worker 10 seconds after the mutant timeout and
  scores the gremlin TIMEOUT in the pooled run, and a solo confirmation run decides the final verdict. It rebuilds
  the pool and re-dispatches only the gremlins in flight that are still inside their timeout. Those that already
  used their whole timeout score TIMEOUT. (#976, #987)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#a-hung-worker-cannot-stall-a-parallel-run)
- **A mutant could run past `--gremlin-mutant-timeout`, in one case for 74 minutes with a 30 second timeout.** The
  timeout ended only the test command's own process, so a child it started could keep the output open and hold
  the run up. Every test run now starts in its own process group, and a timeout, Ctrl-C or SIGTERM ends the whole
  tree. On Linux and macOS a small watchdog also ends the commands if gremlins itself is killed by SIGKILL. (#975,
  #999)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#per-mutant-timeout)
- **A failed pre-scan shard said nothing about why.** Each shard now runs with its own pytest cache directory and
  no bytecode writes, so shards no longer share writable state. When a shard exits with an unexpected code or leaves
  no coverage data, one line on stderr names the shard and shows the last 1000 bytes of its output. (#996, #998)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#parallel-coverage-pre-scan)
- **An interrupted run lost every finished result.** The cache was written once, at the end. Final verdicts are now
  cached as they arrive and committed every 25 results or 5 seconds, so Ctrl-C, SIGTERM, an OOM kill or a CI timeout
  loses at most the last few seconds. A failed cache write prints one warning. `--gremlin-batch` still caches only at
  the end. (#974, #985)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#incremental-caching)
- **A nested pytest run could swap out the outer run's gremlin session.** Pytester, an in-process `pytest.main` or a
  leftover inner `Config` could make the outer run test no gremlins and exit 0. Each hook now reads the session
  from its own config. (#560, #972)
  (no docs: no option, default, verdict or output changes; nested runs now get the report they always should have)
- **Long operator chains crashed instrumentation.** A file with about 120 chained `+` terms or 245 `|` terms hit the
  recursion limit. Those now instrument normally, and a file too deep to unparse is skipped like any other
  unreadable file. (#814, #923)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#warning-a-file-was-skipped-and-not-mutation-tested)
- **Gremlin runs read a different config file than the session when you passed `-c`.** The `-c` file is now
  forwarded to every gremlin run and to the coverage pre-scan. (#951, #954)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#flaky-tests-and-pytest-rerunfailures)
- **Every gremlin scored ERROR with `--rootdir` above a project that has its own ini file.** The pre-scan now gets
  the session rootdir, so node ids match. (#947, #950)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#error-gremlin-runs-start-in-the-rootdir)
- **Every gremlin scored ERROR when the session ran from another directory than the rootdir.** An `@file` argument or
  test file the gremlin runs cannot resolve from the rootdir now stops the run with one clear error. (#686, #690,
  #948)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#error-gremlin-runs-start-in-the-rootdir)
- **Tests using `worker_id` or `testrun_uid` were scored as kills or survivors when xdist was not auto-loaded.** Gremlin
  runs and the coverage pre-scan now load xdist as the session does, including when `-p no:xdist` comes from
  `addopts` or `PYTEST_ADDOPTS`. (#668, #685, #927, #925, #928, #931)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#pytest-xdist-when-plugin-autoload-is-disabled)
- **Editing a helper under the test root, in a collected test file, or in a conftest replayed a stale verdict.**
  Those edits now change the cache key, and so does a project module imported by a conftest-defined operator.
  (#760, #899, #910, #911, #922, #924, #926, #933)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/api/cache/#invalidation-rules)
- **A run with zero gremlins left a stale report in place.** The HTML and JSON reports you asked for are now written
  with zero gremlins. (#889, #912)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#report-contents)
- **A non-table `[tool.pytest-gremlins]` entry caused an INTERNALERROR, and `operators = []` was silent.** A
  non-table entry read through `-c` now exits 4 with a message. An empty `operators` list still runs every operator
  and now says so. (#796, #919)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#key-spelling-validation-and-unknown-keys)
- **The pre-scan hid every assert-rewrite warning.** A `filterwarnings = ["error"]` setting now sees warnings about
  your own modules again, and only the plugin's own warning is ignored. (#838, #914)
  (no docs: restores pytest's own warning behavior in the pre-scan; no documented option or output changes)
- **Windows checkouts with `core.autocrlf=true` missed the cache.** Python sources are now pinned to LF at checkout.
  (#482, #823)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#cache-never-warms-across-checkouts-on-windows)

### Documentation

- Added an HTML report screenshot to the Reports page and moved the beginner questions to their own FAQ page.
  (#957, #959)
- Documented `--gremlin-no-coverage-filter` and `--gremlin-explain`. (#415, #844)
- Fixed drift between the docs and the code, completed the API module map and softened the batch speed claims.
  (#870, #943, #945, #949)
- Docs pages now get social card images on Read the Docs. (#956, #960)
- Described the signal deferral at the start of a test command on the parallelization page the way the code works
  after the process-tree fix. (#1001, #1003)

### Internal

- Removed the fork and inprocess executor code, split verdict construction into `verdicts.py`, and moved the
  argument-file helpers to their own module. (#688, #942, #939, #955)
- Moved the injected `__gremlin_active__` header off real source lines, and typed the `sources.json` entries.
  (#614, #920)
- Type-check tests and gate mypy over `src` and `tests`. (#821, #932)
- Test hygiene: shared integration helpers, deterministic cache performance checks, a tighter docs-default checker
  and docs drift checks, plus fixes for flaky tests. (#596, #606, #558, #700, #721, #618, #726, #764, #774, #834,
  #865, #915, #937, #938, #946, #953, #916, #918, #908, #909, #829, #836, #837, #842, #813, #819)
- The interrupt tests in `tests/parallel` no longer hang when pytest is started as a background job with SIGINT
  ignored. (#1004, #1005)
- CI: a CI and workflow tidy batch, the uv pin, a release cache gate, tox path arguments that narrow the small and
  medium envs, pre-commit hooks that run tools from `uv.lock`, and a `setup-uv` bump. (#631, #839, #869, #877, #907,
  #913, #929, #847, #962)

## v1.13.2 (2026-10-30)

**Custom operators that no installed package owns can no longer be served stale cached verdicts, pytester-based test
suites stop reporting false survivors, and a batch of plugin-loading and report fixes lands.**

### Upgrade notes

- **Operators that no installed package provably owns now miss the cache on every run.** In 1.13.1 an operator
  module under the pytest rootdir added nothing to the cache key, so editing a project-local helper could serve a
  stale verdict. A module outside the rootdir keyed on whichever installed package claimed its top-level name. Now
  an operator keeps cache hits only when it is importable by its qualified name and an installed package owns its
  module file. A regular install owns the file when its `RECORD` or `installed-files.txt` lists it. A PEP 610
  editable install owns it when the file is under the editable project directory and the install's `top_level.txt`
  names the module. Cases that now miss on every run include project-local helper modules, a `conftest.py` above
  the pytest rootdir, a source checkout outside the rootdir with a leftover `<pkg>.egg-info`, an unrecorded file in
  a shared namespace package, `.egg` installs, editable installs without `top_level.txt` (hatchling, uv_build, flit
  and pdm), and editable installs recorded only through a `.pth` file or a setuptools import finder. The docs table
  lists every case. Runs that use these operators are slower but never stale, and they write
  nothing to the cache, so `results.db` does not grow. These keep their cache: operators in a `conftest.py` from
  the rootdir down, normal wheels, zip installs and setuptools editables. This replaces the "still not tracked"
  list in the 1.13.1 note. (#882, #890, #892, #893, #897, #901)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/api/cache/#invalidation-rules)
- **Sessions that load the pytester plugin miss the cache once after upgrading.** Verdicts cached while the
  pytester bug below was present can be false survivors, so they are recomputed. Sessions that never load pytester
  keep their cache. (#891, #895)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#survivors-in-a-target-first-imported-inside-an-in-process-pytester-run)

### Feature

- **Faster instrumentation of long operator chains.** A 120-term chain like `x + x + ...` now instruments in about
  0.3 s instead of 3.2 s. Gremlins and verdicts are unchanged. (#640, #806)
  (no docs: a speedup with no change to options, output or verdicts)
- **Collection-kill confirmations run concurrently with `--gremlin-parallel` and `--gremlin-batch`.** Runs with many
  gremlins that break test collection finish sooner. Verdicts are unchanged. (#553, #807)
  (no docs: a speedup with no change to options, output or verdicts)

### Fix

- **In-process pytester sessions reported caught gremlins as survivors.** When a target was first imported inside
  `pytester.runpytest()`, `runpytest_inprocess()` or `inline_run()`, pytest's assertion-rewrite hook served it
  before pytest-gremlins could instrument it. The gremlin finder now stays in front. (#615, #816)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#survivors-in-a-target-first-imported-inside-an-in-process-pytester-run)
- **With plugin autoload disabled, an installed but unloaded pytest-cov made every gremlin run fail.** Gremlin runs
  got `--no-cov` and stopped with `unrecognized arguments`. pytest-gremlins now passes `--no-cov` only when the
  session loaded pytest-cov, and loads pytest-cov in gremlin runs when only the command line loaded it. (#654, #896)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/troubleshooting/#pytest-cov-when-plugin-autoload-is-disabled)
- **Every gremlin scored ERROR when `--disable-plugin-autoload` was given only on the command line and
  pytest-rerunfailures was loaded by module name.** This happened with a conftest `pytest_plugins`,
  `PYTEST_PLUGINS` or `-p pytest_rerunfailures` in `addopts`. Gremlin runs now register the plugin once. (#684,
  #792)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#flaky-tests-and-pytest-rerunfailures)
- **No JSON or HTML report was written when every target file was skipped.** Reports from an earlier run stayed on
  disk and looked current. The reports are now written with zero gremlins and the skipped files, and such a run is
  not added to the HTML history. (#648, #888)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#report-contents)

### Documentation

- The `--gremlin-batch` and `--gremlin-batch-size` help text and docs now say what batching does: it groups
  gremlins into worker tasks, and each gremlin still runs in its own subprocess. (#733, #777)
- Added a design spike on a faster per-mutant runner. (#538, #809)

### Internal

- Typing cleanups in the instrumentation package, and pre-scan option-stripping tables derived from
  `pytest_addoption`. (#569, #824, #900, #904)
- Deleted the unused `instrumentation/import_hooks` module. (#605, #828)
- Replaced a constant-pinning test with a cache-retirement behavior test. (#833)
- CI: the large test tier runs nightly and gates releases, swallowed hermeticity violations fail the build, PRs that
  change verdicts must raise a cache marker, and a marker may be lowered back to its released value. (#474, #798,
  #800, #898, #903)

## v1.13.1 (2026-10-28)

**Changing the mutant timeout keeps the cached verdicts it cannot change, and upgrading the package behind a
`conftest.py`-registered operator now invalidates the cache.**

1.13.0 was tagged but never published to PyPI, so upgrading from 1.12.2 also brings in everything listed under
1.13.0 below, including its upgrade notes.

### Feature

- **Changing `--gremlin-mutant-timeout` no longer throws away the whole cache.** The cache stores the timeout each
  verdict was reached under. At a new limit it reuses a zapped, survived or error verdict whose run took strictly
  less than that limit, and reuses a timeout verdict only at the limit it was confirmed under. Verdicts match a cold
  run at the new timeout. (#567, #786)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#per-mutant-timeout)

### Fix

- **Upgrading the package that supplies a `conftest.py`-registered operator kept serving old cached verdicts.** The
  cache key now includes the name and version of the installed distribution that owns each registered operator's
  module (editable installs are recognized through PEP 610 metadata), so a version change starts from fresh
  results. This narrows the limitation in the 1.13.0 upgrade note. Still not tracked (#882): operators defined in a
  project-local helper module that a `conftest.py` imports, operators no installed distribution owns, and editable
  installs recorded only through a `.pth` file or a setuptools import finder. After changing one of those, run with
  `--gremlin-clear-cache`. (#873, #884)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/api/cache/#invalidation-rules)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/architecture/speed/#pillar-3-incremental-analysis)

### Internal

- The cache-version guard test skips `__init__.py`, so the version bump in a release no longer fails it. (#881)
- The cache-version guard records one digest per file, so unrelated PRs no longer conflict on it. (#883)

## v1.13.0 (2026-10-28)

**Operator packages can now register themselves through entry points, the cache now notices when an operator package
changes or a release raises the cache version, and a batch of crash and false-kill fixes lands.** The first run after
upgrading starts from an empty cache.

### Upgrade notes

- **The first run after upgrading to 1.13.0 starts from an empty cache, once.** Cached verdicts are now keyed on a
  cache version and on the exact version of every installed package that provides a `pytest_gremlins.operators` entry
  point, and test files are now hashed together with every `conftest.py` above them. Later upgrades keep the
  cache unless the release raises the cache version. Installing, removing or upgrading an operator package
  invalidates it. Operators registered from `conftest.py` are not tracked yet (#873): after changing them, run with
  `--gremlin-clear-cache`. (#702, #758, #867, #874)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/api/cache/#invalidation-rules)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/architecture/incremental-analysis/#version-compatibility)
- **pytest 9.2 rejects an integer `reruns` value in the ini or TOML config.** pytest-rerunfailures declares `reruns`
  as a string option, and pytest 9.2 now enforces that before pytest-gremlins starts. Write `reruns = "2"`, not
  `reruns = 2`. (#862, #863)
  (no docs: this is a pytest 9.2 change, not a pytest-gremlins one)

### Feature

- **Operator packages are discovered through entry points.** A package that declares a `pytest_gremlins.operators`
  entry point has its operators registered as soon as it is installed, with no `conftest.py` needed. A broken entry
  point emits a `GremlinEntryPointWarning` and the others still load. (#742, #788)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/extensibility/#method-3-entry-points)

### Fix

- **Custom operators that match function or method calls produced no gremlins.** `ast.Call` nodes are now offered to
  operators, so the documented Django QuerySet example works. (#698, #757)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/extensibility/#which-nodes-an-operator-is-offered)
- **Editing a `conftest.py` did not invalidate cached verdicts.** A cached ZAPPED or SURVIVED verdict could be
  replayed after a fixture change. A gremlin whose selected test has no matching node id is no longer cached.
  (#702, #758)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/architecture/parallelization/#cached-results)
- **Wrong-typed `[tool.pytest-gremlins]` values raised INTERNALERROR.** They now exit 4 with a clear message. Unknown
  keys warn and name the closest valid key, and every hyphenated key also accepts its underscore spelling. (#566,
  #787)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#key-spelling-validation-and-unknown-keys)
- **`filterwarnings = error` could crash a green run.** The "Coverage collection returned no data", pre-scan timeout
  and pre-scan launch failure notices now go to stderr instead of through `warnings`, so a warning filter can't turn
  them into exceptions. (#543, #759)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#coverage-pre-scan-timeout)
- **On pytest 9.2, `filterwarnings = error` aborted the coverage pre-scan.** The run crashed or, under narrower
  filters, every gremlin ran every test. The pre-scan now ignores pytest's assert-rewrite warning for the plugin
  itself. (#862, #863)
  (no docs: restores the documented coverage pre-scan behavior on pytest 9.2)
- **A per-test `flaky(reruns=N)` marker could time a mutant out as a false kill.** The rerun-scaled mutant timeout
  now covers the widest per-test rerun count, not only the global `--reruns`. (#696, #791)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#flaky-tests-and-pytest-rerunfailures)
- **`--setup-plan`, `--setup-only`, `--fixtures` and `--fixtures-per-test` still ran the mutation phase.** They now
  skip it like `--collect-only`, with a stderr notice that names the mode. (#528, #756)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#configuration-validation)
- **`--cov` in `PYTEST_ADDOPTS` silently disabled coverage-guided test selection.** The coverage pre-scan now strips
  it, so gremlins run only their covering tests again. (#669, #770)
  (no docs: restores documented coverage-guided selection and adds no option or output)
- **An INTERNALERROR when the coverage C tracer was unavailable and warnings were errors.** An unused coverage instance
  caused it and has been removed. (#533, #768)
  (no docs: fixes a crash; the removed hook and fixture were internal)
- **A failed node-ids file write aborted the whole session.** The affected gremlin is now scored ERROR with a
  diagnostic, and the rest of the run and the report complete. (#625, #763)
  (no docs: turns a crash into the existing ERROR verdict)
- **Reports for return gremlins showed the instrumented switch expression.** Diffs and reports now show the line you
  wrote. (#639, #851)
  (no docs: restores the documented report output)

### Internal

- The pickled AST in `sources.json` is zlib-compressed, which shrinks the payload each gremlin run loads to roughly a
  third on the benchmark modules. A benchmark guards its size and decode time. (#612, #805)
- GitHub Releases for PEP 440 alpha, beta and rc tags are now marked as prereleases. (#772)
- CI: actions are pinned to commit SHAs, required checks run on `merge_group`, and `All Checks Passed` fails when
  change detection does not succeed. (#775, #843, #861)
- Tests: warm-cache verdicts are checked against a cold run, and timing-sensitive cache and chain-growth tests count
  calls instead of measuring wall-clock time. (#558, #642, #769, #812, #822, #832, #846)
- Dependencies: bumped commitizen, coverage, playwright, pre-commit, ruff, tox, tox-uv and `astral-sh/setup-uv`,
  added `types-PyYAML` to the dev group, and bumped msgpack, pillow, virtualenv, filelock, uv and certifi to clear
  pip-audit advisories. (#737, #738, #739, #740, #741, #744, #749, #750, #751, #776, #854, #855, #859, #860)

## v1.12.2 (2026-10-18)

**The Stryker export no longer crashes on an unusual `# coding:` line, and the docs gain a page on how a gremlin run
executes.**

### Fix

- **The Stryker export crashed on a non-text codec in a `# coding:` cookie.** A cookie such as `rot13`, `hex`,
  `base64` or `undefined` passed the encoding check but then failed when the file was read. The file is now exported
  with an empty source and a warning, like any other unreadable file. This affects the Python API only, because the
  CLI has no Stryker format. (#681, #724)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#stryker-dashboard-export)

### Internal

- Tests now fail CI when the docs drift from the CLI flags, config keys, defaults and messages. (#725)
- A weekly check compares the action cookbook against `action.yml`. (#727)
- A release is now blocked if its changelog entry does not link to the docs. (#731)

### Documentation

- **New architecture page on the gremlin execution loop.** It walks through what runs once per run and what runs for
  each gremlin. The mutation-switching page's flow diagram now shows one bootstrap subprocess per gremlin, which is
  what the engine does. Thanks to @Dodothereal, whose #487 this page builds on. (#467, #734)

## v1.12.1 (2026-10-18)

**Fewer false kills, and caching works under xdist.** Gremlin runs now get the same doctest and
pytest-rerunfailures settings as your main run. Previously a gremlin could be scored as killed only
because its run compared doctest output under different rules, or skipped a rerun the main run
would have made. `--gremlin-cache` now hits under `-n N`. The minimum pytest is now 8.4.2.

### Upgrade notes

- **pytest 8.4.2 or newer is required.** The plugin uses `--disable-plugin-autoload`, which pytest
  added in 8.4, so pytest 7.x and 8.0–8.3 never worked. The old `pytest>=7.0.0` floor now says so.
  CI tests 8.4.2, 9.0.0 and the latest pytest. (#687, #720)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/getting-started/#requirements)
- **The cache is rebuilt once.** Cached verdicts are now keyed on every rerun setting and on the
  doctest settings the gremlin runs use, so the first run after upgrading re-runs every gremlin.
  (#713, #717)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#incremental-caching)
- **Your score may drop if you use doctests or rerun filters.** Gremlins that were zapped only
  because their run lacked your doctest option flags, or your `--only-rerun` / `--rerun-except`
  filters, now survive. (#594, #713, #717, #719)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/verdicts/#how-a-gremlin-is-scored)
- **The Stryker export renames `character_column` to `utf16_column`.** Columns are now counted in
  UTF-16 code units, which is what the mutation-testing-elements viewer uses. This was an
  undocumented internal field. (#681, #683, #695)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#export-format-reference)

### Fix

- **Gremlins covered only by doctests came back ERROR.** Under `--doctest-modules`, gremlin runs
  never collected the doctests they were asked to run. Gremlin runs and the coverage pre-scan now
  get `--doctest-modules`, `--doctest-glob`, and the resolved doctest option flags and encoding,
  whether those come from the ini file, `-o` or `-c`. On pytest before 9.1, the
  option flags were dropped; they are now passed as top-level `-o` arguments. (#594, #717, #719,
  #720)
  (no docs: gremlin runs now use the main run's doctest settings, and the guides do not describe doctest handling)
- **`--gremlin-cache` never hit under xdist.** The controller hashed sources and tests before the
  workers had collected anything, so every run missed. Each test is now also bound to its own
  file's hash, so same-named test files in different directories no longer share one. A test
  whose file can't be hashed keeps the gremlins it covers out of the cache instead of crashing. (#598,
  #716)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#incremental-caching)
- **A cached survivor could be reused after a rerun setting changed.** The cache key now includes
  the backoff factor, `only_rerun`, `rerun_except`, `--rerun-exclude-path`, `--reruns-mode` and
  `--max-suite-reruns`, resolved from any source. (#677, #713)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#incremental-caching)
- **The mutant timeout ignored `--reruns-delay-backoff-factor`.** The rerun-scaled timeout now adds
  the real backoff sleeps. (#672, #697)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#per-mutant-timeout)
- **The coverage pre-scan could time out on a flaky suite.** Its timeout now scales with the rerun
  budget, like the mutant timeout. Timeout messages show the limit that was actually applied, and
  explain what to change when it hits the 86400 s cap. (#673, #706)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#coverage-pre-scan-timeout)
- **If pytest's private assert-rewrite API changed, every gremlin scored ZAPPED.** Gremlin runs now
  exit with code 72 and are scored ERROR. (#617, #703)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/verdicts/#exit-72-assertion-rewriting-is-unavailable)
- **A huge `PYTHONOPTIMIZE` value crashed the run.** (#643, #709)
  (no docs: fixes a crash on an oversized `PYTHONOPTIMIZE` value; no documented behavior changes)
- **Stryker export type names now match the schema.** `StrykerPosition` is `{line, column}` and
  `StrykerLocation` is `{start, end}`. (#683, #695)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#export-format-reference)

### Documentation

- The guides now document the missing flags, report fields and verdict rules, and fix stale
  examples, versions and wording. The changelog, architecture and extensibility pages are on the
  site. (#699, #704, #705, #712)

### Internal

- `tox -e small` and `tox -e lint` pass again, the ruff floor is `>=0.8.0`, and the test session
  strips more secret-looking environment variables. Rerun ini resolution is consolidated. (#701,
  #709, #714)

## v1.12.0 (2026-10-17)

**Flaky tests no longer inflate the score.** If you use pytest-rerunfailures, a flaky test that
failed once under a gremlin counted as a kill, even though the plugin would have passed it on a
rerun. Gremlin runs now rerun failing tests the way your main run does, and the per-gremlin
timeout grows to leave room for those reruns. A gremlin run that crashed before any test ran is
now an error, not a kill. The Stryker export now validates against the official schema. Your
score may drop after upgrading.

### Upgrade notes

- **Your score may drop if you use pytest-rerunfailures.** Gremlins that were zapped only because
  a flaky test failed once, with no rerun, are now SURVIVED. Gremlin runs that crashed at startup
  are now ERROR instead of ZAPPED. In the other direction, a killed gremlin whose test waited out
  `--reruns-delay` and used to time out is now ZAPPED. (#659, #663, #674, #680, #689)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#flaky-tests-and-pytest-rerunfailures)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/verdicts/#crashes-before-any-test-runs-are-errors-v1120)
- **Gremlin runs take longer when reruns are on.** A killed gremlin can run its killing test up to
  `reruns + 1` times. The per-gremlin timeout is now
  `limit × (reruns + 1) + ceil(reruns × reruns_delay)`, capped at 86400 s. An explicit
  `--gremlin-mutant-timeout` or `mutant_timeout` is the limit for one attempt, and is scaled too.
  (#659, #674)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#per-mutant-timeout)
- **The cache is rebuilt once.** Cached verdicts are now keyed on the rerun budget (`reruns` and
  `reruns_delay`), and the verdict changes above retire older entries, so the first run after
  upgrading re-runs every gremlin. (#663, #678, #680, #689)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#incremental-caching)
- **Stryker reports now contain your source code.** Each file entry in a `StrykerExporter` report
  carries the full text of the mutated file, as the schema requires. Uploading the report to the
  Stryker Dashboard, or sharing it as a CI artifact, shares that code. (#592, #682)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#stryker-dashboard-export)

### Feature

- **pytest-rerunfailures settings now reach gremlin runs.** `--reruns`, `--reruns-delay`,
  `--only-rerun`, `--rerun-except` and the delay backoff factor are passed to gremlin runs and the
  coverage pre-scan, including when they come from `@file` argument files or `-o`. With
  `-c`/`--config-file`, the rerun ini settings from that file are forwarded too; without it,
  gremlin runs read them from the project config. A `-c` rerun pattern that `-o` would change,
  such as one with leading or trailing whitespace, is reset to no filter and named in a warning.
  When a test needed a rerun in the unmutated baseline, one warning names it. (#546, #658, #659,
  #662)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#flaky-tests-and-pytest-rerunfailures)

### Fix

- **A gremlin run that crashed before any test ran was scored as a kill.** The crash exited with
  code 1, the code pytest uses for a failing test, so the gremlin was reported ZAPPED. One example
  is pluggy's `Plugin already registered under a different name` at startup. Such a crash now
  exits 3 and is reported as ERROR, and a missing `PYTEST_GREMLINS_SOURCES_FILE` exits 4. A run
  where a test fails and a teardown hook then raises is also ERROR now. (#656, #663)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/verdicts/#crashes-before-any-test-runs-are-errors-v1120)
- **A killed gremlin could time out when its test waited out `--reruns-delay`.** The timeout did
  not include rerun delays, so the gremlin scored TIMEOUT or ERROR instead of ZAPPED. See the
  upgrade notes for the new timeout. (#655, #674)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#per-mutant-timeout)
- **Two rerun settings with the same timeout shared cached verdicts.** For example,
  `--gremlin-mutant-timeout 60` with no reruns and `--gremlin-mutant-timeout 30 --reruns 1` both
  give a 60 s timeout. A kill cached by the run without reruns could be reused by the run with
  reruns, which is a false kill. The cache key now includes the rerun budget. (#671, #678)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#incremental-caching)
- **Gremlin runs reran failing tests when the main run did not load pytest-rerunfailures.** With
  `-p no:rerunfailures`, `--disable-plugin-autoload`, or the plugin not installed, gremlin runs
  still loaded it and reran tests from the ini settings. Their timeout was not scaled for the
  reruns, and the cache recorded them as having none. Gremlin runs, the coverage pre-scan and
  confirmation runs now get `-p no:rerunfailures`. (#670, #680)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#flaky-tests-and-pytest-rerunfailures)
- **With plugin autoload off, gremlin runs never reran failing tests.** When the session loaded
  pytest-rerunfailures with `-p` and gremlin runs started with autoload off, the session reran
  flaky tests and gremlin runs did not, which caused false kills. Autoload is off in gremlin runs
  when `PYTEST_DISABLE_PLUGIN_AUTOLOAD` is set, or when `--disable-plugin-autoload` comes from ini
  `addopts` or `PYTEST_ADDOPTS`, including `@file` argument files read relative to the rootdir.
  Gremlin runs now load the plugin under the name the session registered it under. (#679, #689)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#flaky-tests-and-pytest-rerunfailures)
- **The Stryker export did not validate against the official report schema.** Each file entry now
  carries `source`, positions are 1-based with a required `end`, and columns count characters
  instead of UTF-8 bytes. Files with a byte-order mark or a PEP 263 `coding:` declaration are
  located correctly. A file that cannot be read exports an empty `source` and logs a warning.
  (#592, #682)
  [docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/reports/#stryker-dashboard-export)

### Internal

- Test assertions no longer print the process environment when they fail, including when pytest
  prints local variables, and an AST check enforces it. (#537, #647)
- The Stryker schema tests use a vendored copy of the report schema and a new dev-only
  `jsonschema` dependency. (#682)
- Bumped commitizen to 4.19.2, tox to 4.65.2 and ruff to 0.17.0. (#664, #665, #666)

## v1.11.4 (2026-10-11)

**Fewer silent gaps.** Code that ran only in a `spawn` or `forkserver` child was never mutated,
so its gremlins were reported SURVIVED even when a test caught them. A source file that failed to
instrument was dropped without a word, and the report could say "No gremlins found". Large
suites crashed on Windows, and long chains of operators made instrumentation look hung. All of
these are fixed. Your score may rise after upgrading.

### Upgrade notes

- **Your score may rise if your tests exercise code in `multiprocessing` children.** Children
  started with `spawn` (the default on macOS and Windows) or `forkserver` now run the mutated
  code, so their gremlins are zapped when a test catches them. A child running a different
  Python version or implementation from the one pytest runs under still runs the original code,
  as before. (#604, #620)
- **Files that can't be instrumented are now reported.** Each one prints
  `pytest-gremlins: skipped <path>: could not instrument (<Type>: <message>)`. The JSON report
  lists it under `skipped_files`, and the HTML report lists it in the "Files skipped and not
  mutation tested" section. Those files are not mutation tested, so they are not counted in the
  score. (#638, #645, #644, #646)
- **The cache is rebuilt once.** Cached verdicts are now keyed on the `PYTHONOPTIMIZE` level, and
  the spawn fix changed verdicts, so the first run after upgrading re-runs every gremlin. (#613,
  #632, #620)

### Fix

- **Gremlins exercised only in a `spawn` or `forkserver` child were always reported SURVIVED.**
  See the upgrade notes above. A user `sitecustomize` module still runs in those children, once.
  (#604, #620)
- **Large suites crashed on Windows with `WinError 206`.** The selected node ids were passed on
  the subprocess command line, which Windows caps at 32,767 characters. They now go through a
  file. pytest receives the same arguments as before, so test selection and order are unchanged.
  (#485, #624, #626)
- **A file that failed to instrument was skipped silently.** For example, a very long operator
  chain could raise `RecursionError`. The file's gremlins vanished, and if no other file had any, the
  run said "No gremlins found" and exited 0. See the upgrade notes above. When every target file
  is skipped, no JSON or HTML report is written yet (#648). Thanks @kocaemre for the JSON and
  HTML report entries. (#638, #645, #644, #646)
- **A cached verdict was reused across `PYTHONOPTIMIZE` levels.** A gremlin zapped only by an
  `assert` could keep its ZAPPED verdict on a run where asserts are stripped. (#613, #632)

### Performance

- **Long operator chains no longer make instrumentation look hung.** The instrumented tree
  doubled with every extra term: an 18-term sum took about 100 s to instrument, and 30 terms
  never finished. A 40-term sum now instruments in 0.15 s. (#611, #641)

### Internal

- `release.yml` can be re-run against an existing tag with Test PyPI skipped, for when
  test.pypi.org is down. Every release now checks that the tag is annotated and matches the
  package version, and installs the built wheel to check its version. (#602, #636)
- The pre-commit ruff and mypy hooks run the versions pinned in `uv.lock`. (#583, #630)
- Bumped `cairosvg` to 2.9.1 to clear CVE-2026-107378. (#633, #634)

## v1.11.3 (2026-10-08)

**More of your code gets real verdicts.** Two kinds of target got verdicts that no test backed.
Gremlins in modules that pytest rewrites assertions in (`conftest.py`, files matching
`python_files`, helpers passed to `pytest.register_assert_rewrite`) were never activated, so they
were reported SURVIVED even when a test caught them. Code that looked up its own source with
`inspect.getsource` failed under every gremlin, so the gremlins its tests ran against were
reported ZAPPED (or ERROR, when the lookup ran at import time). Both are fixed. Your score may
move either way after upgrading.

### Upgrade notes

- **Your score may rise if your targets include files pytest rewrites assertions in.** Those are
  `conftest.py` files, modules matching a custom `python_files` pattern (for example `*_impl.py`),
  and packages passed to `pytest.register_assert_rewrite`. Their gremlins are now zapped when a
  test catches them. pytest's assertion rewriting still applies to them, so a test that checks an
  assert message sees the same message it does without pytest-gremlins. Files named `test_*.py`,
  `*_test.py` or `conftest.py` inside a target directory are still skipped; they are mutated only
  when named explicitly in `--gremlin-targets`. (#603, #616)
- **Your score may move if your code or your tests read the source of your code.** Under a
  gremlin, `inspect.getsource` failed or returned the wrong lines for instrumented code, and
  `linecache` and tracebacks showed no source for it. A test that read source failed for that
  reason alone, so every gremlin it ran against was counted as zapped; those kills no longer
  count, and the score drops. A lookup at import time (for example in a decorator) made every
  gremlin in the file ERROR; those gremlins now get real verdicts. (#563, #610)
- **The cache is rebuilt once.** The cache version changed so that the wrong verdicts above are
  not replayed. The first run after upgrading re-runs every gremlin. (#610, #616)

### Fix

- **Gremlins in files that pytest's assertion-rewrite hook loads were always reported SURVIVED.**
  See the upgrade notes above. Plugins that pytest loads before reading `conftest.py` files
  (through `-p` in `addopts`, entry points or `PYTEST_PLUGINS`) are still not instrumented, as
  before. (#603, #616)
- **Instrumented code reported a module name instead of its file, and shifted line numbers.**
  Tracebacks, `inspect` and `linecache` now see the real file path and the original line numbers.
  On Python 3.11, a very deeply nested file (a few hundred `elif` branches) keeps the old
  behavior. (#563, #610)

## v1.11.2 (2026-10-06)

**Gremlins are no longer reported as survivors because of how your project is laid out.**
pytest-gremlins guessed each target file's module name from its path. When the guess didn't
match the name your tests import, the mutated code never loaded, and every gremlin in that file
was reported SURVIVED, even the ones your tests catch. The mutation run now asks Python's own
import system which file an import loads, so no name is guessed.

### Upgrade notes

- **Your score may rise.** Gremlins your tests catch are now zapped in these cases, where they
  used to survive (#597, #607):
  - targets on a `pythonpath` entry other than the project root or `src/`
  - modules that sit next to their tests in a subdirectory without `__init__.py` and are
    imported by their bare name
  - packages that an editable install serves from a directory whose path does not match their
    import name
  - targets imported through the inner of two nested `pythonpath` entries
  - targets imported through a symlink or hard link with a different file name
- **The cache is rebuilt once.** The cache version changed so that survivors cached under a
  wrong module name are not replayed. The first run after upgrading re-runs every gremlin.
  (#607)
- **Two targets that are the same file on disk now produce one set of gremlins.** For example,
  a symlink and the file it points to. A warning names the skipped path. Previously each
  spelling got its own gremlins, so the same code was counted twice. (#607)

### Fix

- **Gremlins in a file whose import name differed from its path-derived name were always
  reported SURVIVED.** See the upgrade notes above. (#597, #607)
- **Package data was unreadable inside instrumented packages.** `importlib.resources.files()`
  and `pkgutil.get_data()` failed or returned `None` for an instrumented package, so tests that
  read package data failed under every gremlin. (#607)

## v1.11.1 (2026-10-06)

**Scores are more accurate, in both directions.** Some gremlins were killed by tests that
coverage never selected for them, which inflated scores. Gremlins in package `__init__.py` files
were never activated, so they were reported as survivors even when a test killed them, which
deflated scores. Both are fixed. Your score may move either way after upgrading.

### Upgrade notes

- **Your score may drop if your suite uses all-caps parametrize ids or ids that contain a space
  followed by "[".** Tests with ids like `test_x[GET]` or `ids=['x [y]']` were dropped from a
  gremlin's selected tests. When every selected test was dropped, the gremlin ran the whole
  suite, and a test that never covered it could kill it. Those kills no longer count. A gremlin
  with no runnable selected test is now reported as ERROR instead of borrowing a verdict, and
  one line per run on stderr reports how many selected tests were dropped, with an example.
  (#571, #584, #590)
- **Your score may rise if your packages have code in `__init__.py`.** Those gremlins are now
  zapped when a test catches them. (#591, #599)
- **The cache is rebuilt once.** The cache version changed, so the first run after upgrading
  re-runs every gremlin and is slower. Later runs use the cache as before. (#554, #599)
- **The Stryker export (Python API, `StrykerExporter`) now carries pytest-gremlins' own score.**
  It sits at `config.pytestGremlins` (`mutationScore` plus the counts). A Stryker dashboard drops
  `RuntimeError` from its denominator but pytest-gremlins doesn't, so the dashboard's number can
  be higher when ERRORs exist. Treat `mutationScore` as authoritative. See the reports guide.
  (#572, #593)

### Fix

- **Gremlins in a package `__init__.py` were always reported SURVIVED.** The instrumented
  package was registered as `pkg.__init__`, a name nothing imports, so its gremlins never ran.
  It is now registered as `pkg` and stays a real package (`__path__`, relative imports and
  submodule imports all work). When a module such as `pkg.py` shares its name with a package
  `pkg/`, the package wins, as it does in Python's own import system. The shadowed file's
  gremlins are reported SURVIVED, and a log warning names it (shown with
  `--log-cli-level=WARNING`). Previously the shadowed file could be served in the package's
  place and its unreachable gremlins reported as killed. (#591, #599)
- **Instrumented modules had no `__file__`.** Code that reads `__file__` at import, for example
  `Path(__file__).parent / 'data.txt'`, failed under every gremlin. Instrumented modules now
  get their real `__file__` and `__spec__.origin`. Thanks @fwilkerson-cn (#525, #554)
- **Selected tests were silently dropped for all-caps parametrize ids or ids that contain a
  space followed by "[".** See the upgrade notes above. (#571, #584, #590)
- **`StrykerExporter` raised `KeyError` when results contained pardoned gremlins.** Pardoned
  gremlins are now exported as `Ignored`, which Stryker also leaves out of its score. This
  affected only the Python API; the pytest CLI has no Stryker format. (#593)
- **`pytest -p no:xdist` crashed when pytest-xdist was installed.** The xdist hooks are now
  optional. Thanks @kocaemre (#547, #582)

## v1.11.0 (2026-10-05)

**Timeouts no longer inflate the score.** A per-mutant timeout shorter than the tests' own
runtime made every gremlin time out, and each timeout counted as a kill, so a suite that
asserts nothing could score 100%. Timeout kills are now confirmed before they count, and the
timeout is configurable.

### Upgrade notes

- **A too-short timeout now produces ERRORs and a warning instead of an inflated score.** A
  TIMEOUT stays a kill only if the gremlin's tests, run without the mutant, finish within
  half of the timeout. Otherwise it becomes ERROR, which stays in the denominator, and the
  terminal summary prints a warning (the JSON report carries a `timeout_warning` object).
  To raise the limit (default 30 seconds, maximum 86400), set `mutant_timeout` in
  `[tool.pytest-gremlins]` or pass `--gremlin-mutant-timeout=SECONDS`; the CLI flag wins.
  (#565, #575)
- **`--gremlin-parallel` and `--gremlin-batch` may run slower for each genuine hang.** A
  gremlin that times out in the pool is re-run alone before its timeout is confirmed. (#575)
- **Cached results are recomputed once.** The cache version changed so that unconfirmed
  TIMEOUT kills cached by v1.10.1 are not replayed (#575). Cached verdicts are also now keyed
  on the timeout they were reached under (#555).
- **`pytest_gremlins.config.merge_configs` parameters after `file_config` are now
  keyword-only.** Callers that passed the `cli_*` arguments positionally must pass them by
  keyword. (#570, #580)

### Feat

- **Configurable per-mutant timeout:** `mutant_timeout` in `[tool.pytest-gremlins]` or
  `--gremlin-mutant-timeout=SECONDS` (1–86400, default 30). It applies in sequential,
  `--gremlin-parallel` and `--gremlin-batch` runs. Thanks @fwilkerson-cn (#526, #555)

### Fix

- **Timeout kills are confirmed before they count toward the score.** In parallel and batch
  modes, a pooled timeout is re-run alone; if it finishes, the solo result is scored instead.
  In every mode, the gremlin's tests are then run without the mutant, and the timeout stays a
  kill only if that run finishes within half the limit. A confirmation that can't be launched
  is reported as ERROR, never as a kill. (#565, #575)
- **Invalid `[tool.pytest-gremlins]` values crashed pytest with an INTERNALERROR (exit 3).**
  They now exit with a usage error (exit 4) naming the key and value. Thanks @fwilkerson-cn
  (#555)
- **No mutation report when a test ran pytest in-process.** A test using pytester's
  `runpytest_inprocess` or `parseconfigure` replaced the gremlin session, so no report was
  printed. Inner runs could also count against the outer baseline, or hide an outer failure
  from it. Each pytest `Config` now keeps its own session. Thanks @fwilkerson-cn (#556, #559)
- **Gremlins options broke the coverage pre-scan.** A gremlins option in `PYTEST_ADDOPTS` or
  in `addopts` made the pre-scan exit with `unrecognized arguments`, so every gremlin ran the
  full test set. Those options are now stripped from the pre-scan. Thanks @haalfi (#568)
- **Control-run diagnostics showed no collection error.** The control run now uses
  `--tb=short`, so a collection error prints its cause. The `__file__` hint is removed, and
  the parametrize-id hint fires only on pytest's `ERROR: not found:` line, including when
  output is colored. Verdicts are unchanged. (#561, #564)

### Internal

- Release bumps update `uv.lock` in the same commit as the version (commitizen
  `version_provider = "uv"`), and CI runs `uv lock --check` so a stale lockfile fails the
  build. (#562, #578)
- Fixed the ruff 0.16 findings that blocked the ruff bump. (#570, #580)

## v1.10.1 (2026-10-02)

v1.10.0 was tagged but never published: its release gate caught the issue below.

**Mutation verdicts are now trustworthy.** Earlier releases could report scores that no test
actually backed. On v1.9.0, a fully parametrized suite reported a fabricated 321/321 zapped.
This release fixes every known source of fabricated verdicts. The cost is speed, explained
under **Performance** below.

### Upgrade notes

- **Mutation testing now requires a passing test suite.** If any baseline test fails or
  errors, collection fails, or the run stops early, the mutation phase is skipped with a
  one-line explanation on stderr, and pytest's exit code is unchanged. A failing non-test
  check, such as `--cov-fail-under`, doesn't block it. (#534, #540)
- **Per-mutant runs are slower.** Every gremlin now runs through real pytest (see
  **Performance**). Use `--gremlin-targets` to scope large runs while the fast path is
  rebuilt (#538).
- **`--gremlin-executor=fork` and `inprocess` are disabled.** They exit with a usage error
  and a link to #532. Use `subprocess` (the default, and what `auto` resolves to).
- **Cached results are recomputed once.** The incremental cache key changed, so verdicts
  cached by v1.9.x (which may have been fabricated) are not reused.

### Fix

- **Mutants that break import or collection are now kills.** A mutant that made the suite
  fail to load (a conftest import error, a test-module collection error, or a changed
  parametrize id) was reported as ERROR; it's now ZAPPED with killing test `<collection>`.
  Errors from pytest-gremlins' own command still report as ERROR. Each kill is confirmed
  against the gremlin's own selection of tests, and if the unmutated suite can't load in
  the gremlin subprocess, such load failures are reported as errors instead, with a
  diagnostic. (#550)
- **Fabricated verdicts from the lightweight runner.** The per-mutant "lightweight runner"
  (added in 1.7.0) called test functions directly, without pytest. Parametrized tests
  (scored as kills), fixture-taking tests (kills), `async def` tests (survivors), conftest
  state, runtest hooks, and pytest's `sys.path` setup all produced verdicts no test backed.
  The runner is now disabled, and every gremlin runs through the pytest bootstrap. Thanks to
  @scaratozzolo, @ulrichbaur, @nedbat and @ramon-kaixo for the reports, and to
  @fwilkerson-cn for the fidelity-test design and field data (56/88 and 225/873 kills
  fabricated) in PR #522. (#486, #492, #501, #544)
- **fork/inprocess executors never ran the mutated code or the tests.** They toggled the
  active gremlin in a process that never loaded instrumented code, and ran zero tests, so
  every result was SURVIVED. They now exit with a usage error (#532, #544)
- **xdist in `addopts` produced fake survivors.** With `-n` in `addopts` or
  `PYTEST_ADDOPTS`, per-mutant runs started xdist workers that imported unmutated code.
  xdist options are now stripped, and `-n 0` is forced, in per-mutant runs, so every
  spelling (including clustered `-xn 2`) runs in-process (#544)
- **Python 3.14 false survivors.** coverage.py's default `sysmon` core on Python 3.14
  dropped per-test contexts, so selection ran too few tests per gremlin. The pre-scan now
  pins the `ctrace` core and ignores a user-set `COVERAGE_CORE` or `COVERAGE_FILE`. This
  also fixes `filterwarnings = error` crashes with coverage ≥ 7.15.3 (#529, #531, #539)
- **xdist made the coverage pre-scan empty.** `-n auto` in `addopts` ran the pre-scan under
  xdist, the coverage map came back empty, and every gremlin silently ran the whole suite.
  xdist options are now stripped from the pre-scan's `addopts` and `PYTEST_ADDOPTS`, and
  xdist stays loaded so `worker_id` fixtures and conftest xdist hooks work. Thanks @sm373373
  (#502, #542)
- **Collection errors and failing baselines produced scores.** A suite that failed to
  collect, or had a failing test, printed results such as "Zapped: 100%" (#534, #540, #545)
- **`--collect-only` launched the full mutation run.** It now validates configuration and
  skips mutation testing, with a notice on stderr. Thanks @sm373373 (#504, #536)
- **Windows: every mutant reported zapped.** The runner script was written in the locale
  encoding (cp1252), crashed with `SyntaxError`, and every crash was scored as a kill. The
  generated `.coveragerc` is now also written as UTF-8. Thanks @scaratozzolo for the report
  and @fwilkerson-cn for the fix (#484, #523, #539)
- **Non-UTF-8 source files.** `ContentHasher.hash_file` hashes raw bytes instead of
  decoding, fixing `UnicodeDecodeError` on valid PEP 263 (e.g. latin-1) sources. Thanks
  @Sanjays2402 (#455, #465). Source files are now decoded with `tokenize.open` (#382, #456)
- **`--gremlin-explain` output edge cases** polished (#420, #460)
- **`pygments` security bump (PYSEC-2026-2987).** pygments is a runtime dependency of pytest,
  so it ships in every wheel's dependency closure (#471, #473)

### Feat

- **Configurable coverage pre-scan timeout:** `coverage_timeout` in `[tool.pytest-gremlins]`
  or `--gremlin-coverage-timeout=SECONDS` (1–86400, default 120). A timed-out pre-scan now
  gets its own warning instead of the generic "no data" one (#503, #542)
- **Reports:** a selected-test column, plus SonarQube error diagnostics (#458)

### Performance

Every gremlin now pays full pytest startup instead of the lightweight runner's direct call.
On an all-plain 64-gremlin suite, adversarial QA measured **58s → 317s (~5.5×)**, with
identical verdicts. On suites that use fixtures, parametrization, or async tests, v1.9.0
was fast largely because it never actually ran those tests, so the comparison there is
between fast-but-wrong and correct. #538 tracks a fast path that runs tests *through*
pytest rather than imitating it.

### Internal

- Windows CI jobs can now actually fail (a `pwsh` exit-code bug had discarded pytest
  failures) (#468, #473)
- Coverage `addopts` follow-ups from #436 review (#444, #445, #446, #459); "why did my
  mutant survive?" troubleshooting docs (#457); `comparison.md` accuracy pass, thanks to
  Anders Hovmöller (#448)
- Dependencies: pip-audit CVE fixes (mkdocs-material, pip, pymdown-extensions, urllib3,
  virtualenv) and batched dependabot bumps (#470, #472, #476, #477, #524, #530); coverage
  lock 7.16.2

## v1.9.0 (2026-06-29)

### Feat

- **`--gremlin-explain <id>`**: new diagnostic flag that prints why a specific gremlin was
  selected, instrumented, and which test was chosen to run against it — exposing how
  coverage-guided selection reaches its decisions (#397, #398)

### Fix

- **Preserve non-cov `addopts` in subprocess runs**: gremlins' coverage pre-scan and
  mutant-execution runs previously cleared *all* pytest `addopts` via `-o addopts=` to neutralize
  pytest-cov, silently dropping collection-affecting options such as `--import-mode=importlib`.
  This disabled coverage-guided test selection for projects relying on those options. Only the
  `--cov*` / `--no-cov*` family is now stripped; everything else survives into the subprocess
  (#424, #436)
- **Parametrize values containing `|`**: coverage selection now splits on the last pipe so
  parametrized test IDs whose values contain `|` are no longer dropped (#419)

### Internal

- **Cold-run coverage** scoped to gremlin source files, avoiding wasted tracing on unrelated
  modules (#423)
- **Security**: bumped transitive dependencies to clear latent CVEs that `pip-audit` flagged
  against the live advisory DB — 13 CVEs in #418 (idna, pillow, pip, pymdown-extensions, urllib3,
  uv, pytest) and msgpack→1.2.1 + pip→26.1.2 in #442/#443 (GHSA-6v7p-g79w-8964, PYSEC-2026-196)
- **Dependencies**: routine bumps across the dev toolchain — pytest 9.1.1, ruff 0.15.20,
  mypy 2.1.0, tox 4.56.1, coverage 7.14.3, commitizen 4.16.4, pip-audit 2.10.1, playwright 1.61.0,
  codecov-action 7, plus several GitHub Actions group updates

## v1.8.1 (2026-04-02)

### Fix

- **switch_context() guard**: `GremlinContextPlugin` and `_SubprocessContextPlugin` no longer
  call `cov.switch_context()` after coverage has been stopped. Previously, phase 2 (mutation
  testing) triggered `CoverageException: Cannot switch context, coverage is not started` on
  every test — harmless to results but causing exit code 1 and noisy output. Mirrors the
  identical fix in pytest-cov ([PR #686](https://github.com/pytest-dev/pytest-cov/pull/686)).
  (#376, #378)

### Internal

- Add `spec=` to 127 bare `MagicMock()` calls across 25 test files, with AST-based
  enforcement via pre-commit hook and Claude Code PostToolUse hook (#379, #380)

## v1.8.0 (2026-03-30)

Stable release consolidating the v1.8.0 beta series.

### Feat

- **`--gremlin-executor=auto`** is now the default — resolves to `fork` on Unix, `subprocess`
  on Windows (#354)
- **InProcessExecutor + ForkExecutor** for up to 263x faster mutation testing (#349)
- **`selected_tests`** and **`execution_time_ms`** in JSON report, **`--gremlin-no-coverage-filter`**
  bypass flag (#351)

### Fix

- **Coverage-guided test selection**: full node IDs throughout the pipeline, eliminating
  bare-name ambiguity for projects with duplicate test names (attrs, BDD-style naming).
  Coverage subprocess now uses `Coverage.current()` + self-bootstrapping plugin instead
  of `dynamic_context=test_function` (#357, #363, #365, #369)
- **Cache invalidation**: strip `pytest-test-categories` markers from subprocess node IDs
  so test-file modifications correctly invalidate cached results (#369)

### Performance

- **attrs compat**: 44s (was >1200s before coverage selection fix)

## v1.8.0b8 (2026-03-30)

### Fix

- **Coverage subprocess**: record full node IDs via `Coverage.current()` instead of bare function
  names from `dynamic_context=test_function`. Eliminates the 10-20x test over-selection from #365's
  bare-name expansion — attrs compat drops from >1200s back to ~44s. The coverage subprocess now
  loads a self-bootstrapping pytest plugin that calls `switch_context()` with `{nodeid}|{when}`
  format, matching the main session's `GremlinContextPlugin` behavior (#369).
  Closes #368
- **Cache invalidation**: strip `pytest-test-categories` markers (e.g. `[SMALL]`) from coverage
  subprocess node IDs so they match the main session's `test_node_ids`, fixing test-file-modification
  cache invalidation (#369)

## v1.8.0b7 (2026-03-29)

### Fix

- **Coverage map expansion**: bare function names from `dynamic_context=test_function` are now
  expanded to full node IDs at insertion time, eliminating 15.6% error rate on attrs (#365)

## v1.8.0b6 (2026-03-29)

### Fix

- **Coverage selection**: replace O(n) linear suffix-match with O(1) reverse index — fixes attrs
  compat timeout and 15.6% error rate from ambiguous bare-name matches (#363)
- **Attrs compat test**: re-categorized as `large` with 1200s timeout (#360, #362)
- **Release workflow**: attrs compat now runs with `-m "medium or large"` (#361)

## v1.8.0b2 (2026-03-29)

### Fix

- **Coverage selection**: use full pytest node IDs instead of bare function names — fixes silent
  test dropping when multiple files contain functions with the same name (common in BDD-style
  `it_*` naming) (#357)

## v1.8.0b1 (2026-03-28)

### Feat

- **`--gremlin-executor=auto`** is now the default — resolves to `subprocess` (safe, full pipeline)
  with infrastructure in place to switch to `fork` once the fork executor supports coverage-guided
  selection, progress reporting, and cache integration (#354)

## v1.8.0b0 (2026-03-28)

### Feat

- **InProcessExecutor**: toggle `__gremlin_active__` in-process instead of spawning subprocess —
  263x faster per mutation on micro-benchmarks (#349)
- **ForkExecutor**: fork-per-batch isolation wrapping InProcessExecutor — 22x faster with full
  process isolation (#349)
- **`--gremlin-executor`** CLI option: choose `subprocess` (default), `fork`, or `in-process`
  execution strategy (#349)
- **`selected_tests`** field in JSON report: see which tests were selected for each gremlin (#351)
- **`execution_time_ms`** exported in JSON report (#351)
- **`--gremlin-no-coverage-filter`** CLI flag: disable coverage-guided test selection for
  debugging (#351)

### Fix

- Tri-state `_TestOutcome` in `_run_test_spec`: distinguishes test failures from infrastructure
  errors — no more false-positive zaps (#349)
- Use `dataclasses.replace()` for safe `GremlinResult` field attachment (#351)
- Windows: `discover_by_*` functions return `Path` objects instead of `str` — eliminates
  backslash path comparison failures (#349)

## v1.7.0 (2026-03-27)

### Perf

- **parallel**: lightweight test runner bypasses full pytest startup for per-gremlin subprocesses,
  reducing per-gremlin cost from ~950ms to ~200ms; sequential mode 4.8x faster, parallel 3.4x
  faster on the synthetic benchmark; attrs (681 gremlins) drops from ~315s to ~87s (#344)

### Feat

- **reporting**: surface `error_output` in all report formats (console, HTML, JSON) so users can
  see why gremlins errored without re-running with verbose flags (#339)
- **instrumentation**: log the exception before re-raising in the import hook, making instrumentation
  failures diagnosable from logs instead of opaque tracebacks (#338)
- **ci**: add attrs compatibility smoke test to CI matrix — catches real-world regressions on every
  PR (#343)

### Fix

- **parallel**: remove early termination in `_run_gremlin_batch()` that silently skipped gremlins
  after the first zap; batch mode was testing only 17/117 gremlins, producing incorrect mutation
  scores (#344)
- **plugin**: only pass `--no-cov` to per-gremlin subprocesses when pytest-cov is actually
  installed; projects without it received an unknown CLI flag causing pytest exit-code 4 (#341)

## v1.6.0 (2026-03-23)

### Feat

- **config**: `--gremlin-exclude` CLI flag and `exclude` TOML key for glob patterns to skip
  during source file discovery (e.g. `--gremlin-exclude="**/migrations/*"`); repeatable on
  the command line, list in TOML (#322, #324)
- **pragma**: pardon pragmas can now be placed on the line immediately above the code they
  apply to, solving the line-length problem when inline pragmas push past 120 characters;
  both same-line and line-above placements are supported (#327, #328)

### Fix

- **tests**: mock config fixtures now include `gremlin_exclude` attribute, fixing 20 medium
  test failures introduced by #324 (#328)
- **tests**: remove flaky `it_adds_minimal_overhead_for_cold_cache_over_no_cache` — timing
  assertion on subprocess wall-clock was sensitive to CI runner jitter; remaining cache perf
  tests already prove warm < cold speedup (#334)

### Docs

- comprehensive line-by-line documentation audit against the codebase — removed 13 fictional
  CLI flags, 6 fictional TOML keys, fixed env var references, added 5 missing CLI flags to
  the configuration reference, corrected score formula, and updated mutmut comparisons per
  maintainer feedback (#315, #326)

### Dependencies

- bump dorny/paths-filter 3 → 4 (#316)
- bump tox-uv 1.33.1 → 1.33.4 (#319)
- bump tox 4.49.0 → 4.50.3 (#330)
- bump pytest-cov 7.0.0 → 7.1.0 (#331)
- bump coverage 7.13.4 → 7.13.5 (#332)
- bump ruff 0.15.5 → 0.15.7 (#333)

## v1.5.1 (2026-03-15)

### Feat

- **config**: `--gremlin-report` now accepts comma-separated formats (e.g.
  `--gremlin-report=json,html`) to write multiple reports in a single run; TOML config
  accepts both `report = "json,html"` and `report = ["json", "html"]` (#308, #309)
- **reporting**: wire `JsonReporter` into the plugin dispatch — `--gremlin-report=json`
  now writes `coverage/gremlins/gremlins.json` (previously implemented but never called)
- **config**: validate report formats against an allowlist (`console`, `html`, `json`)
  at both CLI and TOML layers with clear error messages for unknown formats

## v1.5.0 (2026-03-14)

### Feat

- **xdist**: two-phase integration — Phase 1 distributes the test suite with `-n auto`; Phase 2 uses xdist's
  resolved worker count for mutation evaluation, making `-n auto` sufficient for both test distribution and
  parallelism without `--gremlin-workers` (#296)
- **pragma**: inline suppression `# gremlin: pardon[reason]` suppresses a mutation with a documented reason;
  valid reasons are `equivalent`, `untestable`, `out_of_scope` (#261, #266, #275)
- **pragma**: `--max-pardons` (absolute) and `--gremlin-max-pardons-pct` (percentage) enforce a ceiling on
  pardoned mutations to prevent silent score inflation (#268, #270)
- **config**: `[tool.pytest-gremlins]` in `pyproject.toml` now accepts `workers`, `cache`, `report`, and
  `batch_size` — all CLI flags have a config-file equivalent (#254)
- **config**: `--gremlin-workers=auto` resolves to `os.cpu_count()` at option parse time (#251)
- **config**: source discovery now supports `project-name`, `setup.cfg`, and `importlib` strategies for
  non-standard project layouts (#273)
- **reporting**: HTML report shows a mutation score trend chart across runs; chart renders after ≥ 2 runs
  (#257, #259)

### Fix

- **instrumentation**: gremlin injection now inserts after `__future__` imports at the AST level, fixing
  `SyntaxError` in files using `from __future__ import annotations` (#238)
- **plugin**: running without `pytest-xdist` installed no longer raises `check_pending()`
  failures — the plugin operates in single-worker mode when xdist is absent (#243)
- **config**: TOML type validation for `batch_size`, `cache`, and `report` with actionable error messages
  (#253, #258)
- **reporting**: HTML report WCAG 2.1 AA accessibility — contrast ratios, keyboard navigation, expand-all
  overflow (#255, #262, #264)

### Changed

- **pragma**: suppression keyword renamed from `survivor` to `pardon`. Update existing pragmas:
  `# gremlin: survivor[equivalent]` → `# gremlin: pardon[equivalent]`. The old keyword no longer works.
  (#275)

## v1.5.0b8 (2026-03-11)

### Feat

- **xdist**: implement two-phase xdist integration (#296) (#301)

### Fix

- **xdist**: strip wip markers from BDD scenarios now that #296 is merged (#303)

## v1.5.0b7 (2026-03-10)

### Fix

- **tests**: prevent TC006 timing violations in test_toml_config.py (#293)
- **ci**: disable hermeticity enforcement for doctest run (#299) (#300)
- **tests**: eliminate importlib package scan from small tests (#291)

## v1.5.0b6 (2026-03-08)

### Fix

- **pragma**: include filename in suppression pragma warning messages (#277)

## v1.5.0b5 (2026-03-08)

### Refactor

- **pragma**: rename survivor keyword to pardon in inline suppression syntax (#275)

## v1.5.0b4 (2026-03-08)

### Feat

- **config**: add project-name, setup.cfg, and importlib source discovery strategies (#273)

## v1.5.0b3 (2026-03-07)

### Feat

- **pragma**: enforce maximum pardon count via --max-pardons / config (#270)

### Refactor

- **tests**: extract _MockOption/_MockConfig into shared make_pytest_config fixture (#269)

## v1.5.0b2 (2026-03-07)

### Feat

- **config**: add --gremlin-max-pardons-pct threshold enforcement (#268)
- **pragma**: inline suppression pragma for equivalent/untestable mutations (#261) (#266)

## v1.5.0b1 (2026-03-07)

### Fix

- **a11y**: resolve WCAG violations in HTML report (#255) (#264)
- **html**: fix light mode contrast and expand-all overflow (#262)

## v1.5.0b0 (2026-03-07)

### Feat

- **reporting**: wire append_history_entry into HtmlReporter.write_report (#257)
- **config**: pyproject.toml config support for workers, cache, report, batch_size (#254)
- **parallel**: add --gremlin-workers=auto support (#251)

### Fix

- **reporting**: load and pass history to to_html() for trend chart rendering (#259)
- **config**: validate TOML types for batch_size, cache, report (#253) (#258)
- **types**: replace cast(Any, node) with _XdistWorkerNode Protocol (#250)
- **plugin**: guard xdist hooks when pytest-xdist is absent (#243)
- **release**: move new_tag to env: block on Summarize release step (#242)
- **tests**: reclassify parallel process pool tests as medium (#241)
- **release**: add explicit tag push as safety net in cut-release.yml (#239)
- **instrumentation**: insert gremlin injection after future imports at AST level (#238)
- **release**: add annotated_tag and fix changelog extraction (#235)

### Refactor

- **types**: define TypedDict hierarchies for reporting export formats (#247)
- **types**: use module.__dict__ for __gremlin_active__ access (#248)
- **types**: define TypedDicts for coverage stats return types (#246)
- **types**: define JsonValue TypeAlias and CachedGremlinResult TypedDict (#245)
- **types**: centralise config.rootdir access via _get_rootdir helper (#244)
- **types**: narrow Gremlin.mutated_node and define ASTLocated Protocol (#249)

## v1.4.0 (2026-03-02)

### Feat

- **demo**: Epic F capstone narrated demo — Rich HTML Reports milestone (#229)
- **demo**: narrated Epic E historical trend tracking demo (#228)
- **demo**: narrated Epic D code diff sections demo (#224)
- **demo**: narrated Epic C chart visualizations demo (#226)
- **demo**: narrated MP4 demo for epic-a report location (#225)
- **reporting**: Epics B–E — theme, charts, diffs, history (#212)
- **reporting**: Epic A — default output path + --gremlins-html-dir option (#211)
- **release**: adopt frequent stable releases (FastAPI/Ruff model) (#210)

### Fix

- **demo**: correct version number in capstone outro to 1.3.0 (#231)
- **reporting**: add logging to silent exception handlers in html.py (#223)
- **reporting**: pin Chart.js to 4.4.4 with SRI hash and remove Google Fonts (#222)
- **reporting**: WCAG 2.2 AA accessibility for HTML report (#219)
- **docs**: add project.optional-dependencies for RTD compatibility (#209)
- **docs**: replace --gremlin-workers=auto with --gremlin-parallel (#195)

### Refactor

- **reporting**: extract history.py and diff.py from html.py (#220)
- **tests**: domain-organized directories, explicit markers, fixture consolidation (#208)

## v1.3.0 (2026-02-21)

### Added

- `--gremlin-workers=N` now implies `--gremlin-parallel` — specifying a worker count
  automatically enables parallel mode. Use `pytest --gremlins --gremlin-workers=auto`
  without needing to also pass `--gremlin-parallel`. (#188)

### Fixed

- `pytest --gremlins --cov` now produces real coverage output alongside mutation results.
  Previously the mutation pre-scan subprocess corrupted the `.coverage` data. (#184)
- Windows: Fixed path separator bug in `WorkerPool` sources.json that caused worker
  failures on Windows. (#185)
- Mutation subprocesses now suppress `addopts` and coverage instrumentation from the
  host environment, preventing subprocess interference. (#128)
- `pytest --gremlins -n N` (combining with pytest-xdist) now raises a clear error
  instead of silently producing incorrect results. (#183)

## v1.2.0 (2026-02-15)

### Feat

- auto-discover source paths from setuptools metadata (#123)

### Fix

- migrate from optional-dependencies to dependency-groups (PEP 735) (#121)
- display all mutation outcome categories in reports (#115) (#120)
- commit .secrets.baseline to fix pre-commit hook blocking (#118)

## v1.1.0 (2026-02-12)

### Feat

- Add export to Stryker Dashboard and SonarQube (#110)

### Fix

- sync __init__.py version with pyproject.toml
- prevent pytest-cov from hijacking coverage subprocess (#114)
- don't count pytest collection/import errors as zapped (#106)
- make gremlin IDs globally unique across files (#90)
- boolean mutations in class defaults falsely survive (#91)
- **docs**: add mylib to spell check dictionary
- **docs**: fix markdown linting issues across all documentation (#81)

## v1.0.0 (2026-01-26)

First stable release of pytest-gremlins with complete mutation testing capabilities.

### Features

- **End-to-end plugin integration** - Full pytest plugin with `--gremlins` flag (#12)
- **Import hooks for mutation switching** - Toggle mutations via environment variable without file I/O (#15)
- **Coverage-guided test selection** - Only run tests that cover mutated code (#17)
- **Incremental analysis cache** - Skip unchanged code/tests on subsequent runs (#21)
- **HTML report generation** - Detailed mutation reports via `--gremlin-report=html` (#28)
- **pyproject.toml configuration** - Configure operators, paths, and thresholds (#29)
- **Parallel execution** - Distribute gremlins across CPU cores with `--gremlin-parallel` (#30)
- **Batch execution mode** - Reduce subprocess overhead with `--gremlin-batch` (#55)
- **Prioritized test selection** - Run most likely-to-kill tests first (#57)
- **Worker pool optimization** - Configurable process start method and warmup (#58)
- **Continuous benchmark CI** - Automated performance regression detection (#59)

### Performance

Benchmarked against mutmut (Python 3.12, Docker):

| Mode                    | vs mutmut                           |
| ----------------------- | ----------------------------------- |
| Sequential              | 0.84x (16% slower, more operators)  |
| Parallel                | **3.73x faster**                    |
| Full (parallel + cache) | **13.82x faster**                   |

### Documentation

- Performance benchmark section in README
- Sequential mode profiling report (#54)
- Docker-based benchmark tooling for reproducible comparisons

### Fixes

- Incremental cache batch writes and key collision fix (#56)
- YAML parsing error in release workflow (#19)

## v0.1.1 (2026-01-21)

### Fix

- **deps**: upgrade packages with security vulnerabilities
- **lint**: add noqa for pytest import in tests/conftest.py
- **tests**: move marker hook to root conftest.py
- **ci**: fix Windows PowerShell and doctest markers
- **tests**: rename coverage dir to avoid conflict with coverage.py
- **tests**: use tryfirst hook to add markers before pytest-test-categories
- **ci**: ignore pytest-test-categories size marker warning
- **ci**: use --extra dev for optional-dependencies format

## v0.1.0 (2026-01-21)

### Feat

- implement coverage-guided test selection (#10)
- Add reporting system for mutation testing results (#9)
- implement mutation operator system (#8)
- implement mutation switching architecture (#7)
- initial project scaffolding
