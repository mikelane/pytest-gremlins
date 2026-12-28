# Contributing

See the [CONTRIBUTING.md](https://github.com/mikelane/pytest-gremlins/blob/main/CONTRIBUTING.md) file in
the repository for detailed contribution guidelines.

## Quick Summary

1. Fork the repository
2. Create a feature branch (a git worktree keeps your main checkout clean)
3. Follow TDD (write tests first!)
4. Use conventional commits
5. Submit a pull request

## Development Setup

```bash
git clone https://github.com/YOUR_USERNAME/pytest-gremlins.git
cd pytest-gremlins
uv sync --dev
uv run pre-commit install
```

## Running Tests

```bash
uv run pytest tests -m small  # Fast unit tests
uv run pytest              # All tests
```

What each release type may change, and which gate enforces it, is in the
[Compatibility Policy](guide/compatibility.md).

## Runnable Cookbook Recipes

The recipes on the TDD, Django, FastAPI and pytest-plugins cookbook pages are run by the test suite
(`tests/docs/test_cookbook_recipes.py`), so a recipe that stops working fails the suite. A code block takes part when the
line just above its opening fence is a recipe marker. The marker is an HTML comment, so the page does not show it:

````markdown
<!-- recipe: tdd file tests/test_calculator.py -->
```python
from myproject.calculator import add
```
````

The marker names the recipe (`tdd`) and an action:

| Action | What the test does with the block |
| --- | --- |
| `file <path>` | Writes the block to `<path>` in the recipe project, replacing the file. |
| `append <path>` | Adds the block to the end of `<path>`. |
| `run` | Runs each line as a command in the project and fails unless every one exits 0. |
| `run exit=<code>` | The same, but every command must exit with `<code>`, for a step that shows a failing run. |
| `output` | Fails unless the last `run` printed each non-blank line of the block, in order. |
| `output rerun` | Repeats the last `run` first, for output such as a second run's cache hits. |

Rules for the blocks:

- A `run` block holds `pytest` or `python` commands, one per line, without `&&`, pipes or redirection. `#` comments
  are skipped. The commands run with `COLUMNS=80`, under the interpreter of the test suite or, for a recipe with
  `recipe-requires.txt` (below), of its own virtual environment. Variables an outer pytest-gremlins or coverage run
  sets, such as `ACTIVE_GREMLIN` and `COVERAGE_PROCESS_START`, and `PYTHONPATH` do not reach them.
- An `output` block may leave lines out, and a shown line may be part of a longer printed line, so
  `1 passed in 0.00s` matches the pytest summary bar. It must not be part of a longer word or number:
  `1 passed` does not match `11 passed`. Write the project directory as `/path/to/<name>` and any duration as you
  like: both are normalized before the comparison.
- A `run` block without a command, an `output` block without a line, and a comment that starts with `<!-- recipe`
  but is not a whole marker on one line fail the suite, so a step cannot drop out of a recipe unnoticed.
- A recipe with no `run` block on its pages fails the suite, because it would check nothing. A comment that starts
  with `<!-- recipe` in any letter case, or `<!-- recipes`, but is not a lowercase
  `<!-- recipe: <name> <action> -->` marker fails too.
- A recipe whose last step is a `file` or `append` fails the suite, because nothing checks what it writes. End it
  with a `run` or an `output`.
- A recipe marker on a cookbook page that the test does not list (`COOKBOOK_RECIPE_PAGES` in
  `tests/docs/recipe_markers.py`) fails the suite, because the recipe would never run. Add the page to the list.
- A command that prints `No gremlins found`, `No gremlins tested.` or `N file(s) skipped and not mutation tested`
  fails the suite, because the example mutates nothing. Each command of a `run` block is checked on its own. Show
  the line in the `output` block right after the `run` if the page means to demonstrate it.
- A `file` or `append` path is relative to the recipe project and stays inside it: an absolute path or a `..`
  part fails the suite.
- A block nested in a list item keeps the list's indentation, and the marker takes the same indentation.
- Steps run in page order, so a later `file` step can rewrite a file to show the next stage of a tutorial.

Each recipe runs in a copy of its fixture project, `tests/fixtures/recipes/<name>/`. The fixture holds only the
files the page does not show, such as an empty `__init__.py`. Everything the page shows comes from the page, so the
page cannot drift from what runs. A recipe without a fixture project, or a fixture project without a recipe, fails
the suite. Fixture projects are not shared between recipes, because the harness maps a recipe name to the directory of
the same name; the `pytest-cov` and `pytest-xdist` fixtures are identical for that reason.

A fixture's `conftest.py` may hold a `sys.path` shim. A shim stands in for an install step that the page shows or
implies, such as `pip install -e .`, and its docstring says which one. It must not hide a gap in the page's own
configuration: if the recipe only passes because of the shim, fix the page.

A recipe that needs packages this repository does not install, such as Django or pytest-bdd, lists them in
`recipe-requires.txt` in its fixture project, one requirement per line. That file is not copied into the project. The
recipe then runs in the `large` tier, in a fresh virtual environment with those packages and the checkout of
pytest-gremlins under test. The large tier runs nightly (`.github/workflows/large-tier.yml`), not on every PR, so a
broken framework recipe fails that night's run (an issue is not opened automatically yet; see #1263). These recipes
carry the `framework_recipe` marker, and `release.yml` deselects them (`-m "large and not framework_recipe"`). They are
not a release gate: an upstream framework release or a PyPI outage must not block a release.
Recipes without the file run in the `medium` tier on every PR.

YAML blocks on the recipe pages are not run, but each must parse as a YAML mapping.

Leave illustration blocks unmarked: abridged snippets, commands for other tools (`pip install`, `open`) and
output that is not captured from a real run.

## Verdict Change Check

The incremental cache keeps each gremlin's verdict until `CACHE_VERSION`
(`src/pytest_gremlins/cache/versions.py`) or `RUNNER_FIDELITY_VERSION`
(`src/pytest_gremlins/cache/incremental.py`) changes, or the run's interpreter or platform differs. A PR that changes
a verdict without raising one of them leaves every user with a warm cache on the old verdict.

**When it runs.** The `Verdict Change Check` CI job runs on a PR or merge group that changes a
file the cache-version guard covers: every `.py` file under `src/pytest_gremlins/` except the
ones listed in `EXCLUDED_FROM_GUARD` in `tests/cache/test_cache_version_guard.py`. Deleting a
package module counts too, and so does editing the guard test itself. For any other change the job
is skipped, and `All Checks Passed` does not wait for it.

The job runs pytest-gremlins, with the cache off, on the fixed sample project in
`tests/fixtures/verdict_sample/`, once with the base branch's package and once with the PR's,
and compares the verdict of every gremlin. The sample has at least one gremlin per built-in
operator and covers the zapped, survived, timeout, collection-kill and rerun paths. It only
catches verdict changes the sample exercises.

**When it fails.** The log names each gremlin that was added, removed or changed verdict, and
the marker to raise:

- Gremlins were added or removed: your change alters what gets mutated. Raise `CACHE_VERSION`.
- Only verdicts changed: your change alters test execution or how an outcome becomes a verdict.
  Raise `RUNNER_FIDELITY_VERSION`, or `CACHE_VERSION` if it alters what gets mutated instead.

Raise the marker, update `RECORDED_CACHE_VERSION` or `RECORDED_RUNNER_FIDELITY_VERSION` and
`RECORDED_DIGESTS` in the guard test, and push. The job passes once a marker is raised above the
base branch's. Markers only go up: lowering one fails the job, with one exception. A marker that landed after
the latest release was never written to a user's cache, so it may go back down to the value at the newest release tag
reachable from the base, as long as no sample verdict changed. Lowering below the released value always fails, and
so does lowering when no release tag can be found. If the verdict change is a bug,
fix the code instead. A change that alters no verdict, such as a refactor or a docstring edit,
passes without a bump, so users keep a warm cache.

To run the check locally against `main`:

```bash
uv run python scripts/check_verdict_change.py guarded-changes "$(git merge-base origin/main HEAD)"
uv run python scripts/check_verdict_change.py run --out head.json
# Install the base package (uv pip install --no-deps --reinstall <checkout of main>), then:
uv run --no-sync python scripts/check_verdict_change.py run --out base.json
uv run --no-sync python scripts/check_verdict_change.py compare base.json head.json \
  --released-ref "$(git merge-base origin/main HEAD)"
```

## Release Cache Check

The per-PR check above only sees verdict changes that its sample project exercises. At release time a second check
covers the rest: `scripts/check_cache_kept.py` compares the guarded code (the same file set as above, computed by the
guard test's own function) at the previous release with the code being released. The previous release is the newest
`v*` tag reachable from the commit being released, not counting the tag being released. In the `CHANGELOG.md` check
of a PR (`--newest`), a topmost entry that is already released passes: the release gates checked it when it shipped,
and later changes are checked once the next entry is added.

The release passes when any of these holds:

- No guarded file changed since the previous release.
- `CACHE_VERSION` or `RUNNER_FIDELITY_VERSION` differs from its value at the previous release.
- The release's `CHANGELOG.md` entry has a `(cache kept: <reason>)` line.

Otherwise the check exits 1 and names the changed files. Use the line when guarded code changed but no cached verdict
can be wrong, for example `(cache kept: only log wording and type hints changed)`. The reason must not be empty. It is
public and is reviewed in the changelog PR, so keeping the cache across a change to verdict code is one visible
decision per release. If a verdict could change, raise a marker instead.

Put the line in the entry's prose, before its first `###` heading. It counts nowhere else, because the release docs
gate allows only list items under `### Upgrade notes`, `### Feature` and `### Fix`. A line in an HTML comment,
a code fence or a code span does not count.

```markdown
## vX.Y.Z (YYYY-MM-DD)

**One sentence on what changes for users.**

(cache kept: only log wording and type hints changed)

### Fix
```

The check runs in the same three places as the release docs gate: the `CHANGELOG.md` check in `ci.yml`, the
`Release PR Gates` job on the release PR, and the `verify-tag` job of `release.yml`. There is no bypass: no flag,
environment variable or workflow input skips it. To run it locally, fetch the tags and run
`uv run python scripts/check_cache_kept.py --newest`. A lowered marker is rejected by the per-PR check, not by this one.

## Release Verdict Parity

Projects that keep `.gremlins_cache/` between CI runs gate merges on the score, so a release that changes verdicts, or
returns a cached verdict that is no longer right, changes their results. The cache-marker checks above only prove a
marker was raised. `scripts/check_verdict_parity.py` checks the verdicts themselves. It runs pytest-gremlins with
`--gremlin-cache` on the sample project in `tests/fixtures/verdict_sample/` four ways, always in the same directory
because the cache keys include the path:

1. the previous release (the newest `v*` tag reachable from the release, not counting its own tag), cold cache
2. the release, cold cache
3. the release, on the cache that run 2 wrote
4. the release, on the cache that run 1 wrote

The release fails when:

- Runs 2 and 3 differ for any gremlin, or run 3 did not read every gremlin from the cache. A warm run that re-executes
  everything would match trivially, so the check reads the `Cache: N hits, M misses` line of the run.
- Run 4 differs from run 2 for any gremlin, or the old cache was neither reused nor discarded as the markers say. With
  `CACHE_VERSION` and `RUNNER_FIDELITY_VERSION` unchanged since the previous release, every gremlin must come from the
  old cache. With either raised, none may. Anything in between mixes in verdicts of the old release.
- Runs 1 and 2 differ for any gremlin, unless the release's `CHANGELOG.md` entry has a `(verdicts changed: <reason>)`
  line.

Write the line like the `(cache kept: <reason>)` line above: in the entry's prose before its first `###` heading,
spelled in lowercase with a non-empty reason, and not in a code span, code block, HTML comment or code fence. The
reason is public and is reviewed in the changelog PR.

```markdown
(verdicts changed: a flaky test that passed on rerun now counts as a survivor)
```

The sample has to give every built-in operator family something to mutate; a test fails when a family has no gremlin
in it. The job prints the wall time of each run and the speedup of run 3 over run 2 to its log and job summary, so a
lost warm-cache speedup is visible.

The check runs in the `Release PR Gates` job on the release PR and in the `verdict-parity` job of `release.yml`, which
`build` needs. It takes about two minutes and does not run in the `CHANGELOG.md` check of an ordinary PR. It exits 1
and names each changed gremlin, and exits 2 when it could not run (no earlier tag, a run wrote no report, or a run
printed no cache summary). Run 1 has to prove it is the previous release: its interpreter must report the tag's version,
its cache must have been empty (every gremlin a miss), and it must leave cache files behind, or the gate exits 2.
There is no bypass: no workflow input or variable skips it, and the `--previous-python`, `--sample` and `--workdir`
options exist for tests and local runs while the workflows pass none of them. The gate needs network access, because
it builds the previous release from its tag with `uv`, which fetches that release's build backend and dependencies from
PyPI. To run it locally, fetch the tags and run `uv run python scripts/check_verdict_parity.py <version>`.

## Release CI Gate and wip Tests

A release does not rerun the OS and Python test matrix. Main CI already ran it on the commit the tag points at, so the
`ci-gate` job of `release.yml` asks GitHub whether that run passed. `scripts/check_ci_passed.py` looks up the `ci.yml`
`push` run by the commit SHA, not by branch, and passes only when

- the run concluded `success`, and
- every `Test (Python ..., ...)` and `Test (pytest ...)` job in it concluded `success`.

`ci.yml` skips its test jobs when no source file changed, and a skipped job leaves the run green. So a skipped or
missing test job fails the gate, even when `All Checks Passed` is green. If the run is still in progress, the gate
waits for it for up to four hours. If no run exists at all, for example because the tag is on a branch other than
main, it waits 10 minutes and then fails saying the SHA has no main CI run. If no passing run exists, it fails and
names the SHA. There is no bypass: no flag, environment variable or workflow input skips it. To release a commit
with no passing main CI run, get CI to pass for that commit first.

The expected job names live in `scripts/check_ci_passed.py` and are pinned to the matrices in `ci.yml` by a test.
When you change a matrix in `ci.yml`, update `EXPECTED_TEST_JOBS` in the same PR.

The large tier does not run in `ci.yml`, so the release still runs it (`large-tests`), along with `benchmark` and
`attrs-compat`. The framework recipe tests (`framework_recipe` marker) are the exception: they run nightly in
`large-tier.yml` and are not a release gate, so an upstream framework release or a PyPI outage cannot block a release.

**A release fails if any `wip` test exists.** Pull requests may carry `wip` tests: they mark BDD scenarios for a
feature that is not finished, and CI deselects them. A release must not ship an unfinished feature. The first checks
of the `verify-tag` job run `pytest -m wip --collect-only -q` on the tagged commit, which runs no tests and takes
seconds, and fails the release on any test that carries a `wip` marker. It also reads `features/**/*.feature`
directly for a `@wip` tag on a Feature, Rule, Scenario or Examples. That direct scan is what catches `@wip`
scenarios, including ones that nothing runs yet; it does not depend on pytest collecting them and needs no
pytest-bdd. Comments and text that is not a tag do not count. If it finds any test or tag, the release fails and
lists the test IDs and the `file:line` of each tag. There is no bypass. To ship an urgent fix while a feature is
unfinished, release from a branch off the previous release tag, not from main. That path depends on #1015 (`ci.yml`
must run for that branch); until then the CI gate fails such a tag after its 10-minute grace. Re-dispatching
`release.yml` for a tag cut before this change fails closed, because the gate scripts do not exist at that tag. To
run the check locally, run `uv run python scripts/check_no_wip_tests.py`.

## Release Blockers

A release fails while any open issue or pull request carries the `release-blocker` label. Put the label on an issue
that must be fixed before the next release. `scripts/check_no_release_blockers.py` checks it in `tag-release.yml`,
before the tag is created, and in the `verify-tag` job of `release.yml`. The second run also covers a re-dispatch of
`release.yml` that would finish a half-published release. The check prints each open blocker as `#N title` and fails.
If the label has been deleted or renamed, or GitHub cannot be reached, the check fails too (it never passes without
looking). There is no bypass: no flag, environment variable or workflow input skips it. To clear it, fix the issue, or
remove the `release-blocker` label from it if it should not block the release. The label change stays visible on the
issue. Ordinary pull requests are not affected. To run the check locally, run
`GITHUB_TOKEN=$(gh auth token) uv run python scripts/check_no_release_blockers.py --repo mikelane/pytest-gremlins`.

## Code of Conduct

Please read and follow our [Code of Conduct](https://github.com/mikelane/pytest-gremlins/blob/main/CODE_OF_CONDUCT.md).
