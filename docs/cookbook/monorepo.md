# Monorepo Setup

Configure pytest-gremlins for multi-package monorepos with selective testing.

## Goal

Run mutation testing on specific packages in a monorepo, only testing code that changed
or belongs to the package being tested.

## Prerequisites

- Monorepo with multiple Python packages
- Shared test infrastructure
- Build tool that supports workspaces (e.g., uv workspaces, pip-tools)

## Repository Structure

This recipe assumes a structure like:

```text
my-monorepo/
├── packages/
│   ├── core/
│   │   ├── src/
│   │   │   └── core/
│   │   ├── tests/
│   │   └── pyproject.toml
│   ├── api/
│   │   ├── src/
│   │   │   └── api/
│   │   ├── tests/
│   │   └── pyproject.toml
│   └── cli/
│       ├── src/
│       │   └── cli/
│       ├── tests/
│       └── pyproject.toml
├── pyproject.toml  # Root workspace config
└── .github/
    └── workflows/
        └── mutation.yml
```

## Steps

1. Configure each package with pytest-gremlins
2. Declare the workspace at the repository root
3. Set up CI to run mutation testing per package
4. Configure path-based filtering

## Configuration

### How Settings Are Found

pytest-gremlins reads one file: the `pyproject.toml` in pytest's rootdir. It merges nothing. When you run
pytest from `packages/core`, pytest's rootdir is `packages/core`, so pytest-gremlins reads
`packages/core/pyproject.toml` and ignores a `[tool.pytest-gremlins]` table at the repository root. A package
table is not layered over a root table. It replaces it, so a package without its own table gets the defaults.

Two ways to share settings:

- Repeat the shared keys, such as `exclude`, in each package's `[tool.pytest-gremlins]` table. This recipe does that.
- Run pytest from the repository root and point `--gremlin-targets` at the package. The root table then applies to
  every package, and no package table is read.

### Root Configuration

Create `pyproject.toml` at the repository root. It declares the workspace and holds no pytest-gremlins settings,
because a run from a package directory would not read them:

```toml
[project]
name = "my-monorepo"
version = "0.0.0"
description = "Monorepo root"

[tool.uv.workspace]
members = ["packages/*"]
```

### Package Configuration

Create `packages/core/pyproject.toml`:

```toml
[project]
name = "core"
version = "1.0.0"
description = "Core library"
dependencies = []

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-gremlins>=1.12",
]

[tool.pytest-gremlins]
paths = ["src/core"]

exclude = [
    "**/migrations/*",
    "**/__pycache__/*",
    "src/core/generated/*",
]

# An example set. The default is comparison and boundary.
operators = [
    "comparison",
    "arithmetic",
    "boolean",
    "return",
]
```

Create `packages/api/pyproject.toml`:

```toml
[project]
name = "api"
version = "1.0.0"
description = "API service"
dependencies = ["core"]

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-gremlins>=1.12",
]

# Resolve core from the workspace, not from PyPI
[tool.uv.sources]
core = { workspace = true }

[tool.pytest-gremlins]
paths = ["src/api"]

exclude = [
    "**/migrations/*",
    "**/__pycache__/*",
]

operators = [
    "comparison",
    "arithmetic",
    "boolean",
    "return",
]
```

Create `packages/cli/pyproject.toml`:

```toml
[project]
name = "cli"
version = "1.0.0"
description = "CLI tool"
dependencies = ["core"]

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-gremlins>=1.12",
]

# Resolve core from the workspace, not from PyPI
[tool.uv.sources]
core = { workspace = true }

[tool.pytest-gremlins]
paths = ["src/cli"]

exclude = [
    "**/migrations/*",
    "**/__pycache__/*",
    "src/cli/main.py",  # Mostly argparse boilerplate
]

operators = [
    "comparison",
    "arithmetic",
    "boolean",
    "return",
]
```

### CI Configuration

Create `.github/workflows/mutation.yml`:

```yaml
name: Mutation Testing

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

env:
  FORCE_COLOR: "1"

jobs:
  # Detect which packages changed
  detect-changes:
    runs-on: ubuntu-latest
    outputs:
      packages: ${{ steps.filter.outputs.changes }}
    steps:
      - uses: actions/checkout@v4

      - uses: dorny/paths-filter@v3
        id: filter
        with:
          filters: |
            core:
              - 'packages/core/**'
            api:
              - 'packages/api/**'
              - 'packages/core/**'  # API depends on core
            cli:
              - 'packages/cli/**'
              - 'packages/core/**'  # CLI depends on core

  # Run mutation testing for changed packages
  mutation:
    needs: detect-changes
    if: needs.detect-changes.outputs.packages != '[]'
    runs-on: ubuntu-latest
    strategy:
      fail-fast: false
      matrix:
        package: ${{ fromJson(needs.detect-changes.outputs.packages) }}
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install uv
        uses: astral-sh/setup-uv@v10.4.2
        with:
          enable-cache: true

      - name: Install dependencies
        run: |
          cd packages/${{ matrix.package }}
          uv sync --extra dev

      - name: Restore mutation cache
        uses: actions/cache/restore@v4
        with:
          path: packages/${{ matrix.package }}/.gremlins_cache
          key: >-
            ${{ runner.os }}-gremlins-${{ matrix.package }}-${{
            hashFiles(
            format('packages/{0}/src/**/*.py', matrix.package),
            format('packages/{0}/tests/**/*.py', matrix.package),
            format('packages/{0}/pyproject.toml', matrix.package)
            ) }}
          restore-keys: |
            ${{ runner.os }}-gremlins-${{ matrix.package }}-

      - name: Run mutation testing
        working-directory: packages/${{ matrix.package }}
        run: |
          uv run pytest --gremlins \
            --gremlin-report=html \
            --gremlin-cache

      - name: Save mutation cache
        uses: actions/cache/save@v4
        if: always()   # Save even if an earlier step fails
        with:
          path: packages/${{ matrix.package }}/.gremlins_cache
          key: >-
            ${{ runner.os }}-gremlins-${{ matrix.package }}-${{
            hashFiles(
            format('packages/{0}/src/**/*.py', matrix.package),
            format('packages/{0}/tests/**/*.py', matrix.package),
            format('packages/{0}/pyproject.toml', matrix.package)
            ) }}

      - name: Upload report
        uses: actions/upload-artifact@v4
        if: always()
        with:
          name: mutation-report-${{ matrix.package }}
          path: packages/${{ matrix.package }}/coverage/gremlins/
          retention-days: 14

  # Summary job
  mutation-summary:
    needs: [detect-changes, mutation]
    if: always()
    runs-on: ubuntu-latest
    steps:
      - name: Check results
        run: |
          if [ "${{ needs.mutation.result }}" == "failure" ]; then
            echo "Mutation testing failed for one or more packages"
            exit 1
          fi
          echo "All mutation tests passed"
```

This workflow fails a package's job when pytest exits non-zero, for example when the baseline tests fail. It does
not fail on a low mutation score, because surviving gremlins never change pytest's exit code. To gate on the score,
add a step that reads `summary.percentage` from each package's `coverage/gremlins/gremlins.json`, as the
[GitHub Actions workflow](ci-integration.md#github-actions) does. That file exists only when the run passes
`--gremlin-report=html,json` (the workflow above passes `html` alone).
Set `--gremlin-min-completeness-pct` as well, so a package whose gremlins errored fails as a run.

### Running Locally

Create a script `scripts/mutate.sh`:

```bash
#!/bin/bash
# Run mutation testing for a specific package or all packages

set -e

PACKAGE=${1:-all}

run_mutation() {
    local pkg=$1
    echo "Running mutation testing for $pkg..."
    cd "packages/$pkg"
    uv run pytest --gremlins --gremlin-cache
    cd ../..
}

if [ "$PACKAGE" == "all" ]; then
    for dir in packages/*/; do
        pkg=$(basename "$dir")
        run_mutation "$pkg"
    done
else
    run_mutation "$PACKAGE"
fi
```

Make it executable:

```bash
chmod +x scripts/mutate.sh
```

## Verification

1. Run mutation testing for a single package:

   ```bash
   ./scripts/mutate.sh core
   ```

2. Run for all packages:

   ```bash
   ./scripts/mutate.sh all
   ```

3. Push changes and verify CI runs only for affected packages

4. Check that reports are generated per package

## Troubleshooting

### Tests from one package run against another package's code

Ensure each package has proper pytest configuration:

```toml
# packages/core/pyproject.toml
[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["src"]
```

And run pytest from the package directory:

```bash
cd packages/core && uv run pytest --gremlins
```

### Shared dependencies not found during mutation testing

Install dependencies in development mode from the root:

```bash
# From repository root
uv sync --all-packages
```

Or explicitly install dependencies:

```bash
cd packages/api
uv sync --extra dev
uv pip install -e ../core  # Install core as editable
```

### Cache not shared between packages

pytest-gremlins writes the cache to `.gremlins_cache/` in pytest's rootdir. The workflow above runs pytest from
each package directory, so each package has its own `packages/<package>/.gremlins_cache/`, and the cache steps
use that path. A `.gremlins_cache` path at the repository root would stay empty.

If you run pytest from the repository root instead, the cache lives in `.gremlins_cache/` at the root, and one
cache covers every package. Key it on the files of all packages and keep a `restore-keys` fallback:

```yaml
- name: Restore shared cache
  uses: actions/cache/restore@v4
  with:
    path: .gremlins_cache
    key: >-
      ${{ runner.os }}-gremlins-monorepo-${{
      hashFiles('packages/*/src/**/*.py', 'packages/*/tests/**/*.py', 'packages/*/pyproject.toml') }}
    restore-keys: |
      ${{ runner.os }}-gremlins-monorepo-
```

Pair it with a `actions/cache/save` step that has `if: always()` and the same key, as in the workflow above.

## Dependent Packages

The `detect-changes` job already handles dependencies. Its `api` and `cli` filters include `packages/core/**`,
so a change to `core` selects all three packages. Add a filter entry for each new dependency edge there. A separate
job that computes the affected packages is not needed.
