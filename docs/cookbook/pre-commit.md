# Pre-commit Hook

Configure pytest-gremlins as a pre-commit hook for feedback on test quality during development.

## Goal

Run mutation testing with a small operator set before each commit, so you see surviving gremlins early.
The `--gremlin-cache` flag makes repeat runs skip gremlins whose code and tests did not change. It does not limit the
run to changed files: the baseline test run and the coverage pre-scan still cover the whole suite. To mutate only
the files you staged, use the [staged-files recipe](#advanced-staged-files-only).

!!! note "The hook is advisory"
    Surviving gremlins don't change pytest's exit code, so this hook never fails because gremlins survived. It
    fails when the baseline tests fail, or when a pardon limit or `--gremlin-min-completeness-pct` gate trips.
    pre-commit also hides the output of a hook that passes, unless the hook sets `verbose: true`. See
    [Verification](#verification).

## Prerequisites

- pytest-gremlins installed
- pre-commit installed and initialized
- Existing test suite

## Steps

1. Install pre-commit
2. Create or update `.pre-commit-config.yaml`
3. Configure pytest-gremlins for fast incremental runs
4. Test the hook

## Configuration

### Install pre-commit

```bash
pip install pre-commit
```

Or with uv:

```bash
uv add pre-commit --dev
```

### Create .pre-commit-config.yaml

Create `.pre-commit-config.yaml`:

The `rev` values below are examples. Run `pre-commit autoupdate` to move them to current releases.

```yaml
default_language_version:
  python: python3.12

repos:
  # Standard pre-commit hooks
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v4.5.0
    hooks:
      - id: trailing-whitespace
      - id: end-of-file-fixer
      - id: check-yaml
      - id: check-toml
      - id: check-added-large-files

  # Ruff for linting and formatting
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.1.6
    hooks:
      - id: ruff
        args: [--fix, --exit-non-zero-on-fix]
      - id: ruff-format

  # Type checking
  - repo: https://github.com/pre-commit/mirrors-mypy
    rev: v1.7.1
    hooks:
      - id: mypy
        additional_dependencies:
          - pytest>=7.0.0
        args: [--strict]
        files: ^src/

  # Run the whole test suite on every commit
  - repo: local
    hooks:
      - id: pytest-quick
        name: pytest (quick)
        entry: pytest
        args:
          - tests/
          - -x           # Stop on first failure
          - --tb=short   # Short traceback
          - -q           # Quiet output
        language: system
        pass_filenames: false
        always_run: true
        stages: [pre-commit]

  # Mutation testing (optional, can be slow)
  - repo: local
    hooks:
      - id: gremlins-quick
        name: gremlins (incremental)
        entry: pytest
        args:
          - --gremlins
          - --gremlin-cache
          - --gremlin-operators=comparison,boolean  # Fast subset; the default also runs boundary
          - -x
          - --tb=short
        language: system
        pass_filenames: false
        verbose: true   # Show the report; pre-commit hides output when a hook passes
        stages: [pre-commit]
        # Only run when Python source files change
        files: ^src/.*\.py$

ci:
  # Skip mutation testing in pre-commit.ci (too slow)
  skip: [gremlins-quick, pytest-quick]
```

### pyproject.toml Configuration

Add configuration optimized for pre-commit:

```toml
[tool.pytest-gremlins]
paths = ["src"]
# Use fewer operators for speed during development.
# The default is ["comparison", "boundary"]; this set swaps boundary for boolean.
operators = ["comparison", "boolean"]
```

### Install the Hooks

```bash
pre-commit install
```

For commit-msg hooks (if using commitizen):

```bash
pre-commit install --hook-type commit-msg
```

## Running the Hook

### Automatic on Commit

```bash
git add .
git commit -m "feat: add new feature"
# Hooks run automatically
```

### Manual Run

```bash
# Run all hooks on all files
pre-commit run --all-files

# Run just the gremlins hook
pre-commit run gremlins-quick --all-files

# Run on specific files
pre-commit run gremlins-quick --files src/mymodule.py
```

### Skip Hooks When Needed

```bash
# Skip all hooks
git commit --no-verify -m "wip: work in progress"

# Skip specific hook
SKIP=gremlins-quick git commit -m "feat: quick fix"
```

## Verification

1. Make a change to source code:

   ```bash
   echo "# change" >> src/mymodule.py
   ```

2. Stage and commit:

   ```bash
   git add src/mymodule.py
   git commit -m "test: verify pre-commit hook"
   ```

3. Read the hook's output. With `verbose: true`, pre-commit prints the report even though the hook passed.
   This is a real run on a small project, trimmed to the lines that matter:

   ```text
   gremlins (incremental)...................................................Passed
   - hook id: gremlins-quick
   - duration: 5.6s

   ...
   Zapped: 2 gremlins (67%)
   Survived: 1 gremlins (33%)

   Mutation score: 66.6%
   ...
   Top surviving gremlins:
     /path/to/project/src/shop/pricing.py:2 >= to >              (comparison)

   Run with --gremlin-report=html for detailed report.
   ```

   The hook reports `Passed` although a gremlin survived, because surviving gremlins don't change pytest's exit
   code. Read the survivors list, then add or strengthen a test for each one.

   Without `verbose: true`, the same run prints only the first line, `gremlins (incremental)....Passed`, and none
   of the report.

To make a commit fail on the score, the hook needs a step that reads `summary.percentage` from
`coverage/gremlins/gremlins.json` and exits 1 below your threshold, as the
[GitHub Actions workflow](ci-integration.md#github-actions) does. That file exists only when the run passes
`--gremlin-report=json`. `--gremlin-min-completeness-pct` does not gate the score. It fails a run where too few
gremlins reached a verdict.

## Troubleshooting

### Hook takes too long

Optimize for speed by reducing scope:

```yaml
- id: gremlins-quick
  entry: pytest
  args:
    - --gremlins
    - --gremlin-cache
    - --gremlin-operators=comparison  # Single operator
    - -x
```

Or skip mutation testing in pre-commit entirely and run in CI:

```yaml
- id: gremlins-quick
  stages: [manual]  # Only run when explicitly called
```

### No tests collected error

Ensure tests exist and pytest can find them:

```bash
# Debug test collection
pytest --collect-only tests/
```

Check pytest configuration:

```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
python_files = ["test_*.py"]
```

### Hook doesn't run on file changes

Check the `files` pattern matches your source files:

```yaml
- id: gremlins-quick
  files: ^src/.*\.py$  # Must match your structure
```

Debug with:

```bash
pre-commit run gremlins-quick --files src/mymodule.py --verbose
```

### Different results than CI

Pre-commit uses a subset of operators for speed. CI should run the full suite:

```yaml
# .github/workflows/ci.yml
- name: Full mutation testing
  run: pytest --gremlins --gremlin-report=html  # Full operators
```

## Advanced: Staged Files Only

Run mutation testing only on staged Python files. Put the logic in a script. An empty target list would make
pytest-gremlins mutate the default paths, so the script exits early when nothing under `src/` is staged.

Create `scripts/gremlins-staged.sh` and make it executable with `chmod +x`:

```bash
#!/bin/sh
set -eu

# Staged, added or modified Python files under src/, joined with commas
TARGETS=$(git diff --cached --name-only --diff-filter=AM -- 'src/*.py' | paste -sd, -)

if [ -z "$TARGETS" ]; then
    echo "No staged source files to mutate"
    exit 0
fi

exec pytest --gremlins --gremlin-cache "--gremlin-targets=$TARGETS"
```

Then add the hook:

```yaml
- repo: local
  hooks:
    - id: gremlins-staged
      name: gremlins (staged files)
      entry: scripts/gremlins-staged.sh
      language: system
      pass_filenames: false
      verbose: true
      stages: [pre-commit]
      files: ^src/.*\.py$
```

With nothing staged under `src/`, the hook ends at once:

```text
gremlins (staged files)..................................................Passed
- hook id: gremlins-staged
- duration: 0.07s

No staged source files to mutate
```

## Advanced: Different Hooks for Different Stages

```yaml
repos:
  - repo: local
    hooks:
      # Quick check on commit
      - id: gremlins-commit
        name: gremlins (commit)
        entry: pytest
        args:
          - --gremlins
          - --gremlin-cache
          - --gremlin-operators=comparison
          - -x
        language: system
        pass_filenames: false
        stages: [pre-commit]
        files: ^src/.*\.py$

      # Full check before push
      - id: gremlins-push
        name: gremlins (push)
        entry: pytest
        args:
          - --gremlins
          - --gremlin-cache
          - --gremlin-report=html
        language: system
        pass_filenames: false
        stages: [pre-push]
        files: ^src/.*\.py$
```

Install both:

```bash
pre-commit install
pre-commit install --hook-type pre-push
```

## When to Skip Mutation Testing

Skip mutation testing in pre-commit when:

1. **Work in Progress (WIP) commits**: Use `--no-verify` or `SKIP=gremlins-quick`
2. **Documentation-only changes**: The hook should already skip (no Python files)
3. **Urgent hotfixes**: Skip locally, but ensure CI catches issues
4. **Initial development**: Focus on getting tests green first

Best practice: Run full mutation testing in CI, use pre-commit for quick feedback.

## Integration with CI

Ensure CI runs full mutation testing even if pre-commit uses a subset:

```yaml
# .github/workflows/ci.yml
jobs:
  mutation:
    steps:
      - name: Full mutation testing
        run: |
          pytest --gremlins \
            --gremlin-report=html
```

This catches any mutations that slipped through the faster pre-commit check.
