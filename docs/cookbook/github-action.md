# GitHub Action

The [`pytest-gremlins-action`](https://github.com/marketplace/actions/pytest-gremlins)
is a composite GitHub Action that runs mutation testing, ratchets the mutation score so it
can only go up, comments on pull requests, and builds a badge URL. This page describes
`mikelane/pytest-gremlins-action@v1`, as released at v1.3.0.

The action does not check out your code, set up Python, or install your project. Run
`actions/checkout`, `actions/setup-python` and your own install step before it. It also needs `jq`, which
GitHub-hosted runners include. On a self-hosted runner, install `jq` first.

## What It Does

1. Restores `.gremlins_cache/` from the Actions cache, if `cache` is `'true'` (see [Caching](#caching))
2. Warns if you set the deprecated `python-version` input
3. Runs `pip install "pytest-gremlins>=1.14.0,<2"`, unless `skip-install` is `'true'`. With `skip-install: 'true'`
   it checks the installed version instead (see [Using with uv](#using-with-uv))
4. Runs `pytest --gremlins --gremlin-report=json`, plus flags built from the inputs
   (`--gremlin-parallel`, `--gremlin-workers=N`, `--gremlin-cache`, `--gremlin-targets=...`
   and `extra-args`), prefixed with `command-prefix` if you set one
5. Reads the summary from `coverage/gremlins/gremlins.json` and fails if the report cannot give a score
   (see [Failure Modes](#failure-modes))
6. Compares `.summary.percentage` to the score stored in the ratchet file, and fails the
   step if the score is lower (see [Score Ratchet](#score-ratchet))
7. On `pull_request` events, posts or updates a PR comment with the results, if
   `pr-comment` is `'true'`
8. Builds a Shields.io badge URL for the score, if a score was computed
9. Saves `.gremlins_cache/`, even when an earlier step failed

## Action Inputs

| Input | Default | Description |
|-------|---------|-------------|
| `python-version` | `''` | Deprecated. It does nothing and will be removed in v2. Setting it logs a warning. Use `actions/setup-python` to choose the Python version. |
| `parallel` | `'true'` | Adds `--gremlin-parallel`. |
| `workers` | `''` | Adds `--gremlin-workers=N`. Must be a positive integer. Empty means one worker per CPU core. |
| `cache` | `'true'` | Adds `--gremlin-cache` and turns on the action's cache steps. |
| `targets` | `''` | Adds `--gremlin-targets=<value>` (comma-separated source paths to mutate). |
| `extra-args` | `''` | Extra arguments appended to the pytest command, split on whitespace. |
| `ratchet-file` | `'.gremlins-score'` | File that stores the score threshold for the ratchet. |
| `command-prefix` | `''` | Command to put in front of `pytest`, for example `uv run`, `poetry run` or `pdm run`. With no prefix, the `python` on `PATH` must be the interpreter that runs pytest. |
| `skip-install` | `'false'` | Set to `'true'` to skip `pip install pytest-gremlins` when your environment already provides it. The action then fails if the installed version is older than 1.14.0. |
| `pr-comment` | `'true'` | Post the mutation report as a PR comment on `pull_request` events. |

## Action Outputs

| Output | Description |
|--------|-------------|
| `score` | Mutation score percentage (`.summary.percentage` from `gremlins.json`). Not set when no gremlin was eligible. |
| `zapped` | Number of zapped gremlins |
| `survived` | Number of surviving gremlins |
| `timeout` | Number of gremlins caught by a timeout |
| `error` | Number of gremlins that errored and were not evaluated |
| `total` | Total number of gremlins |
| `pardoned` | Number of pardoned gremlins |
| `passed` | `'true'` if the score is at or above the ratchet threshold, or if no gremlin was eligible |
| `badge-url` | Shields.io badge URL for the score. Not set when no gremlin was eligible. |

## Failure Modes

The action never reports a score it could not compute. It fails the step, with an `::error::` that names the likely
causes, and leaves the ratchet file alone, when:

- `coverage/gremlins/gremlins.json` is missing or empty. This happens when pytest-gremlins is older than 1.14.0,
  `--gremlin-report` in `extra-args` leaves out `json`, pytest crashes, or the baseline test run was not green.
- The report is not valid JSON, or its `summary` is missing or has a missing or non-numeric field.
- Gremlins were eligible but none reached a verdict. Every one of them errored.
- `summary.evaluation_status` is `failed`, is a value the action does not know, or contradicts the counts.

A report with no eligible gremlins (`total - pardoned` is 0) passes, but it has no score. The `score` and `badge-url`
outputs are not set, the ratchet file is not touched and no badge is generated.

## Basic Usage

```yaml
name: Mutation Testing

on:
  push:
    branches: [main]

jobs:
  gremlins:
    runs-on: ubuntu-latest
    permissions:
      contents: write   # the ratchet commits .gremlins-score
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'

      - name: Install project
        run: pip install -e ".[dev]"

      - uses: mikelane/pytest-gremlins-action@v1
        id: gremlins

      - name: Show score
        run: |
          echo "Mutation score: ${{ steps.gremlins.outputs.score }}%"
```

## Full Usage (All Inputs)

```yaml
      - uses: mikelane/pytest-gremlins-action@v1
        with:
          parallel: 'true'
          workers: '4'
          cache: 'true'
          targets: 'src/my_package'
          extra-args: '--gremlin-operators=comparison,boundary'
          ratchet-file: '.gremlins-score'
          command-prefix: ''
          skip-install: 'false'
          pr-comment: 'true'
```

## Score Ratchet

The action reads `.summary.percentage` from `coverage/gremlins/gremlins.json`. That value
is the mutation score, `(zapped + timeout) / (total - pardoned) * 100`; see
[Understanding Mutation Score](../guide/reports.md#understanding-mutation-score). It is not
the `Zapped: N gremlins (X%)` percentage on the console, which is `zapped / total`.

The threshold comes from the file named by `ratchet-file`:

- If the file doesn't exist, the threshold is `0`.
- If the score is below the threshold, the step fails with
  `Mutation score <score>% is below ratchet threshold <threshold>%`.
- If the score is above the threshold and the run is on a branch (a `push` event), the action writes the new score
  to the file, commits it as `github-actions[bot]` with the message `chore: update mutation score to <score>%`,
  and runs `git push origin HEAD`. The job needs `contents: write` for that push.
- If the score is above the threshold on a `pull_request` run, the step passes and logs a notice. See
  [Pull Request Runs](#pull-request-runs).
- If the score equals the threshold, nothing changes.

There is no input for a fixed threshold. To start from a minimum score, commit a ratchet file
that holds it, for example a `.gremlins-score` file containing `80`.

pytest-gremlins itself doesn't fail the run because gremlins survived. The ratchet is the
only score gate.

### Pull Request Runs

On `pull_request` events, `actions/checkout` checks out the PR's merge commit as a detached `HEAD`. The ratchet only
moves on a branch push, so on a pull request run it only compares. A lower score fails the step. A higher score
passes with a notice, and the action does not write, commit or push the ratchet file. The ratchet file then
changes only when a `push` run on your main branch scores higher.

You can run the action on both events. Use a `push` run on `main` to move the ratchet, and a `pull_request` run to
gate PRs against it:

```yaml
on:
  push:
    branches: [main]
  pull_request:

permissions:
  contents: write
  pull-requests: write
```

## Caching

With `cache: 'true'`, the action passes `--gremlin-cache` and caches the directory pytest-gremlins writes,
`.gremlins_cache/`. It uses split restore and save steps, so the save runs even when the score check fails:

- **Key:** `gremlins-` plus `hashFiles('src/**/*.py', 'tests/**/*.py', 'pyproject.toml')`.
- **Restore keys:** `gremlins-`. After a source or test change, the run starts from the most recently saved cache
  instead of from nothing.
- **Save:** `if: always()`, so a failing score gate does not throw the cache away.

These are the rules in [CI/CD Integration](ci-integration.md#how-caching-works-in-ci), built in. Two limits matter for
some layouts. The key has no `runner.os` prefix and no Python version, so a matrix over operating systems or Python
versions shares one key. Only one job's cache is kept under it, so the others start cold, which is correct but slow: the
inner cache never reads verdicts another interpreter or platform wrote. The key also hashes `src/` and `tests/` at the
repository root only, so a monorepo with `packages/*/src` gets one key that never changes when a package changes. For
either layout, set `cache: 'false'` and use the manual workflow in
[CI/CD Integration](ci-integration.md#how-caching-works-in-ci), with the Python version in the key
([matrix builds](ci-integration.md#matrix-builds-put-the-python-version-in-the-outer-key)), or the
[Monorepo](monorepo.md) recipe, which keys the cache per package.

Releases before v1.2.1 cached `.gremlin-cache.db`, a file pytest-gremlins never writes, so those runs started cold.
The first run after you move to a newer release builds the cache once.

## PR Comment

On `pull_request` events with `pr-comment: 'true'`, the action posts a comment headed
**Mutation Testing Report**. It shows the score, the ratchet threshold, a count table with the zapped, survived,
timeout, pardoned and errored counts, and up to 20 surviving gremlins. It adds a note when gremlins errored, because
errored gremlins produced no verdict and count against the score as not zapped. When no gremlin was eligible, the
comment says no score was computed. Later runs update the same comment instead of adding a new one. The
job needs `pull-requests: write`.

The comment step runs after the ratchet step. When the ratchet step fails because the score fell below the
threshold, the comment isn't posted.

## Combining with Other Steps

The action asks only for the JSON report. To get the HTML report too, add it with
`extra-args` and upload the directory as an artifact:

```yaml
      - uses: mikelane/pytest-gremlins-action@v1
        with:
          extra-args: '--gremlin-report=html,json'

      - name: Upload mutation report
        uses: actions/upload-artifact@v4
        if: always()
        with:
          name: mutation-report
          path: coverage/gremlins/
          retention-days: 30
```

Keep `json` in the list. The action needs `gremlins.json`, and the run fails without it.

## Using with uv

If your project uses [uv](https://github.com/astral-sh/uv), install it, sync your project
(with `pytest-gremlins>=1.14.0` in its dev dependencies), and run pytest through `uv run`:

```yaml
      - uses: astral-sh/setup-uv@v10.4.2

      - name: Install project
        run: uv sync

      - uses: mikelane/pytest-gremlins-action@v1
        with:
          command-prefix: 'uv run'
          skip-install: 'true'
```

`skip-install: 'true'` stops the action from running `pip install` outside your uv environment. The action still
checks the installed version, through `command-prefix`. It fails, naming the version it found, if pytest-gremlins is
older than 1.14.0 or missing. A version at or above 2 logs a warning and the run continues.

## Manual Workflow Alternative

If you cannot use the action (self-hosted runners, restricted marketplace access, etc.),
see [CI/CD Integration](ci-integration.md) for manual workflow configurations covering
GitHub Actions, GitLab CI, CircleCI, and Dagger.
