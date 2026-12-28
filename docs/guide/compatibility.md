# Compatibility Policy

This page says what a patch, minor and major release of pytest-gremlins may change, surface by surface. It also says
which automated gate enforces each rule, and which rules only review enforces.

Read it before you pin a version, or before you jump across several releases at once.

## Version numbers

pytest-gremlins uses `MAJOR.MINOR.PATCH` versions. The sections below define what each part may change. The changelog
(`CHANGELOG.md`) is the record of what each release did change.

| Release | What it may contain |
|---------|---------------------|
| Patch (`1.16.0` to `1.16.1`) | Backward-compatible fixes. No removed or renamed surface. |
| Minor (`1.16.1` to `1.17.0`) | Additive or opt-in changes. Any bump of a cache marker. |
| Major (`1.x` to `2.0.0`) | Incompatible changes, announced first where practical. |

## Contract surfaces

Each surface below is tracked on its own. A release can change one without touching the others.

| Surface | What it covers |
|---------|----------------|
| CLI and config options | `--gremlin*` flags, `[tool.pytest-gremlins]` keys, their names, values and defaults. See [Configuration](configuration.md). |
| Exit codes | The process exit code of each kind of `--gremlins` run. See [Exit Codes](exit-codes.md). |
| JSON report schema | The shape of the JSON report and its `schema_version`. See [JSON Report Schema](report-schema.md). |
| Score meaning | How a gremlin gets a verdict, and how verdicts become the score. See [Verdicts](verdicts.md). |
| Set of mutations | Which operators exist, which gremlins they produce for a given source file, and the gremlin IDs. See [Operators](operators.md). |
| Cache format | What `.gremlins_cache/` holds and when an entry is valid. Versioned by `CACHE_VERSION`. |
| Runner fidelity | How tests run and how an outcome becomes a verdict. Versioned by `RUNNER_FIDELITY_VERSION`. |
| Programmatic API | The names in `pytest_gremlins.api`. See below and [Python API](api.md). |

### Programmatic API

`pytest_gremlins.api` is the supported Python API. It is the only public module: `run`, the frozen dataclasses it
takes and returns (`GremlinInfo`, `SkippedFile`, `Inventory`, `GremlinPlan`, `Failure`, `GremlinOutcome`,
`RunResult`, `Commit`, `Reject`), the `Verdict`, `FailurePhase` and `Decision` types and the errors (`ApiError`,
`PlanError`, `ReviewError`, `AbortRun`). See
[Python API](api.md) for what each one does.

This records decision A on [#1211](https://github.com/mikelane/pytest-gremlins/issues/1211): a small supported API,
rather than no API or a documented set of internals.

Everything else is private and can change in any release, patch releases included. That covers every other module
under `pytest_gremlins`, every name that starts with an underscore, and the worker pools (`WorkerPool` and
`PersistentWorkerPool`), which stay private.

`Verdict` is a closed set today, but a minor release may add a value. Code that reads a verdict treats a value it does
not know as "not zapped", so a new value never turns a green run red by surprise.

### Cache markers

Two values in the source mark when a stored cache entry can no longer be trusted:

- `CACHE_VERSION` (`src/pytest_gremlins/cache/versions.py`) covers what gets mutated: which gremlins exist.
- `RUNNER_FIDELITY_VERSION` (`src/pytest_gremlins/cache/incremental.py`) covers test execution and how an outcome
  becomes a verdict.

Raising either one discards every user's warm cache, so the first run after the upgrade is cold. That is why a bump
needs a minor release.

## What each release type may change

A cell says what that release type may do to the surface. "Fix only" means the release may correct a defect to match
documented behavior, and nothing else.

| Surface | Patch | Minor | Major |
|---------|-------|-------|-------|
| CLI and config options | Fix only. | Add options. Add values to an existing option. Defaults stay unless the changelog says otherwise. | Remove or rename options, change defaults or meanings. |
| Exit codes | Fix only. | Add a code for a new path. Existing paths keep their code. | Change the code of an existing path. |
| JSON report schema | Fix only. `schema_version` does not change. | Additive changes. `schema_version` goes up whenever the shape changes, and the changelog says so under `### Upgrade notes`. | Remove or rename fields, change types. `schema_version` goes up. |
| Score meaning | Verdict corrections allowed. The changelog must state them. | New opt-in scoring. Verdict corrections, stated in the changelog. | Change what the score means by default. |
| Set of mutations | Fix only. | Add operators. Opt-in operators stay off by default. A change to which gremlins exist raises `CACHE_VERSION`. | Remove operators or change default operator sets. |
| Cache format | No marker bump. | Marker bump allowed. The changelog says the first run after upgrading rebuilds the cache. | Marker bump allowed. |
| Runner fidelity | No marker bump. | Marker bump allowed, with the same changelog note. | Marker bump allowed. |
| Programmatic API | Fix only. | Add functions, keyword-only parameters, dataclass fields with defaults and `Verdict` values. | Remove or rename names, change signatures or meanings. |

### Patch releases

A patch release holds backward-compatible fixes. It does not remove, rename or change the meaning of a documented
surface.

A patch release may correct a verdict that was wrong, for example a gremlin that survived but should have been zapped.
Your score can change when that happens. The changelog entry must say so with a `(verdicts changed: <reason>)` line.
Put the line in the entry's prose before its first `###` heading; the gate accepts it nowhere else. The verdict-parity
gate fails a release whose verdicts differ from the previous release without that line.

A patch release does not bump `CACHE_VERSION` or `RUNNER_FIDELITY_VERSION`. A change that needs a bump ships in a
minor release, and the cache-bump gate enforces that.

### Minor releases

A minor release adds things. New options, new operators, new report fields and new exit paths are all minor changes.
Existing behavior keeps working. A change that is not additive is opt-in.

Any bump of `CACHE_VERSION` or `RUNNER_FIDELITY_VERSION` needs at least a minor release, and the changelog entry must
tell users that the first run after upgrading rebuilds the cache.

A JSON report shape change raises `schema_version`. It is announced under `### Upgrade notes` in the changelog.

### Major releases

A major release may make incompatible changes. Where practical, the change is deprecated for at least one minor
release first. The deprecation shows up in the changelog and, where the surface can carry it, as a warning at run time.

Some changes cannot be deprecated first, for example a removed pytest version or a security fix. The changelog says why
when a major release skips the deprecation period.

## Which gate enforces each rule

A gate is a script or test that fails a pull request or a release. Some rules have no gate. They are listed after the
table.

| Rule | Gate | Where it runs |
|------|------|---------------|
| Every user-facing change in a release entry has a docs link or a `(no docs: <reason>)` exemption. | `scripts/check_release_docs.py` | `ci.yml` (`docs` job, on a `CHANGELOG.md` change, with `--newest`), the `release-pr` job of `ci.yml`, and `verify-tag` in `release.yml`. |
| A release that changes guarded code raises a cache marker, or says `(cache kept: <reason>)`. | `scripts/check_cache_kept.py` | The same three places as the docs gate. |
| A cache marker bump ships in a minor release or later, with an `### Upgrade notes` bullet about the cache rebuild. | `scripts/check_cache_bump.py` | The `release-pr` job of `ci.yml`, and `verify-tag` in `release.yml`. |
| A pull request that changes verdicts raises the right marker. | `scripts/check_verdict_change.py` | The `verdict-change` job of `ci.yml`, on pull requests that change guarded code. |
| A change to what gets mutated or to a verdict forces a marker decision. | `tests/cache/test_cache_version_guard.py` | The test suite. |
| The JSON report, its TypedDicts and `report.schema.json` stay in step, and a schema edit raises `x-schema-version`. | `tests/reporting/test_report_schema_contract.py`, with digests pinned in `PINNED_SCHEMA_DIGESTS` | The test suite. |
| Each kind of `--gremlins` run exits with its documented code. | `tests/plugin/test_exit_code_contract.py` | The test suite. |
| Verdicts are the same across a warm cache, an old cache and the previous release, unless the release says they changed. | `scripts/check_verdict_parity.py`, with the `(verdicts changed: <reason>)` line | The `release-pr` job of `ci.yml`, and the `verdict-parity` job of `release.yml`. |

What each gate checks:

- **Changelog docs gate.** Each bullet under `### Upgrade notes`, `### Feature` and `### Fix` must end with a docs
  link or a `(no docs: <reason>)` exemption. It does not decide which release type a change belongs to. A docs link
  points at a page and, when the change has a section, an anchor in the built site, for example
  `[docs](https://pytest-gremlins.readthedocs.io/en/latest/guide/configuration/#completeness-gate)`. Only these
  `###` headings are allowed in an entry: `Upgrade notes`, `Feature`, `Fix`, `Internal` and `Documentation`.
  `scripts/check_release_docs.py` runs the check, and the [Contributing](../contributing.md) page covers the
  release process.
- **Cache-kept gate.** It compares the guarded code at the previous release tag with the code being released. It
  passes when no guarded file changed, when a marker differs, or when the entry has a `(cache kept: <reason>)` line. See
  [Release Cache Check](../contributing.md#release-cache-check).
- **Cache-bump gate.** It compares both markers with their values at the previous release tag. When either differs,
  the version must be at least a minor bump, and the entry needs an `### Upgrade notes` bullet that mentions the cache
  rebuild.
- **Verdict-change check.** It runs a sample project on the base and on the pull request and compares verdicts. A
  pull request that changes a verdict must raise `RUNNER_FIDELITY_VERSION`, or `CACHE_VERSION` when what gets mutated
  changed. See [Verdict Change Check](../contributing.md#verdict-change-check).
- **Report schema contract tests.** They fail when the schema, the reporter or the TypedDicts disagree, and when the
  schema changes without a new `x-schema-version` and a new pinned digest. See
  [Changing the report](report-schema.md#changing-the-report).
- **Exit-code contract tests.** They run a real `pytest --gremlins` for each path, with the terminal reporter on and
  off, serially and under xdist, and assert the exact exit code. A new path or a changed code fails a row. See
  [Contract tests](exit-codes.md#contract-tests).
- **Verdict-parity gate.** It runs a sample project four ways and fails when the release disagrees with itself across
  warm and old caches, or disagrees with the previous release without a `(verdicts changed: <reason>)` line. See
  [Release Verdict Parity](../contributing.md#release-verdict-parity).

### Framework recipes are not a release gate

The cookbook recipes that need a framework from PyPI (Django, FastAPI, pytest-bdd and similar) run nightly in
`large-tier.yml`, so a break fails that night's run (an issue is not opened automatically yet; see #1263).
`release.yml` deselects them from its `large-tests` job (`-m "large and not framework_recipe"`). An upstream framework
release or a PyPI outage must not block a pytest-gremlins release, and the cookbook pages are served from the latest
docs, not tied to a release.

### Rules no gate enforces

These rules are enforced by review only. A reviewer reads the diff and the changelog, and no script fails when the rule
is broken.

- **CLI and config options.** Nothing checks that an option keeps its name, accepted values or default across
  releases. Docs tests under `tests/docs` check that each flag and key is documented. They do not check that it was not
  removed or changed.
- **Gremlin IDs.** Nothing checks that the ID of a gremlin stays the same across releases. A change to which gremlins
  exist raises `CACHE_VERSION` through the cache gates, but the IDs themselves are not pinned. Do not store gremlin IDs
  across versions without checking them.
- **Which release type a change belongs to.** The docs gate checks that a change is documented. No script decides
  whether a change is a patch, a minor or a major one. The release PR author and its reviewer decide.
- **The deprecation period for a major release.** Nothing checks that a removed surface was deprecated first.
- **Verdict corrections in a patch release.** The parity gate requires the `(verdicts changed: <reason>)` line when
  verdicts change. It does not know the release type, so a changed verdict with that line can ship in a patch release.
  Review decides whether the change is a correction.
- **The programmatic API.** Nothing checks that a name in `pytest_gremlins.api` keeps its signature or meaning
  across releases. The tests under `tests/api` pin today's behavior, but no release gate compares the API with the
  previous release. Review applies the [Programmatic API](#programmatic-api) rules and the table above.

## Pinning

Most users do not need an exact pin. Pin to a patch series (`pytest-gremlins~=1.16.1`) to take patch fixes only. That
skips every release that bumps a cache marker.

If you pin an exact version and jump across several releases, read the changelog entries between the two. Look for
`### Upgrade notes` first, then for `(verdicts changed: ...)` and `(cache kept: ...)` lines. A cache rebuild makes the
first run after the jump cold.
