# Contributing to pytest-gremlins

Thank you for your interest in contributing to pytest-gremlins! This document provides guidelines and instructions for contributing.

## Code of Conduct

This project adheres to a [Code of Conduct](CODE_OF_CONDUCT.md). By participating, you are expected to uphold this code.

## How to Contribute

### Reporting Bugs

Before creating a bug report, please check existing issues to avoid duplicates. When creating a bug report, include:

- A clear, descriptive title
- Steps to reproduce the behavior
- Expected behavior
- Actual behavior
- Python version and OS
- pytest-gremlins version
- Minimal code example if possible

### Suggesting Features

Feature requests are welcome! Please:

- Check existing issues and discussions first
- Describe the problem you're trying to solve
- Explain your proposed solution
- Consider alternatives you've thought about

### Pull Requests

We love pull requests! Here's how to contribute code:

1. Fork the repository
2. Create a feature branch from `main`
3. Follow our development workflow (see below)
4. Submit a pull request

## Development Setup

### Prerequisites

- Python 3.11+
- [uv](https://docs.astral.sh/uv/) for package management
- [GitHub CLI](https://cli.github.com/) with the [gh stack](https://github.com/github/gh-stack) extension for
  stacked PRs (optional)
- Git

### Initial Setup

```bash
# Clone your fork
git clone https://github.com/YOUR_USERNAME/pytest-gremlins.git
cd pytest-gremlins

# Install dependencies
uv sync --dev

# Install pre-commit hooks
uv run pre-commit install
uv run pre-commit install --hook-type commit-msg

# Verify setup
uv run pytest tests/small
```

The ruff and mypy pre-commit hooks run through `uv run --frozen`, so `uv.lock` pins the same
versions CI uses. They need `uv` on your PATH; re-run `uv sync --dev` after pulling changes to
`uv.lock`.

## Development Workflow

### The Golden Rule: TDD

We follow **strict Test-Driven Development**. This is non-negotiable:

1. **Write a failing test first** - Before any production code
2. **Write minimal code to pass** - No more, no less
3. **Refactor while green** - Clean up only when tests pass

### BDD with Gherkin

For features, we write Gherkin scenarios first:

```gherkin
# features/my_feature.feature
Feature: Description of the feature

  Scenario: Specific behavior
    Given some precondition
    When I take some action
    Then I expect some outcome
```

Then implement step definitions in `tests/` before writing production code.

### Working in Isolated Worktrees

All development happens in git worktrees:

```bash
# Create a worktree for your feature
git worktree add ../pytest-gremlins-my-feature feature/my-feature

# Work in the worktree
cd ../pytest-gremlins-my-feature

# When done, clean up
git worktree remove ../pytest-gremlins-my-feature
```

### Commit Messages

We use [Conventional Commits](https://www.conventionalcommits.org/):

```text
type(scope): description

[optional body]

[optional footer]
```

**Types:** `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `chore`, `ci`

**Examples:**

```text
feat(operators): add string mutation operator
fix(instrumentation): handle async functions correctly
docs(readme): add installation instructions
test(operators): add tests for boundary mutations
```

### Running Tests

```bash
# Run small (unit) tests - always fast
uv run pytest tests/small

# Run small + medium tests
uv run pytest tests/small tests/medium

# Run all tests
uv run pytest

# Run with coverage
uv run pytest --cov=pytest_gremlins --cov-report=html

# Run specific test file
uv run pytest tests/small/pytest_gremlins/test_operators.py

# Run specific test
uv run pytest tests/small/pytest_gremlins/test_operators.py::test_comparison_mutation
```

### Code Coverage

We target **69% code coverage**, which may seem low for a TDD project. This is intentional due to
inherent limitations of measuring coverage for pytest plugins.

#### Why pytest plugins have coverage gaps

When pytest loads a plugin, it imports the entire module tree *before* coverage.py starts
instrumenting code. This creates unavoidable measurement gaps:

1. **Import-time code isn't measured** - Module-level imports, constants, and function definitions
   execute during plugin loading, before coverage starts
2. **Multiprocessing code is difficult to measure** - Worker pool code runs in subprocesses where
   coverage collection is complex
3. **Integration tests run in subprocesses** - pytester (our integration test fixture) runs pytest
   in isolated subprocesses

#### What this means in practice

- Files like `switcher.py`, `results.py`, and `score.py` show 0% coverage even though they have
  comprehensive test suites
- Function *bodies* are measured when tests call them, but function *definitions* aren't
- The 69% threshold reflects what's actually measurable, not test quality

#### Our coverage configuration

We exclude from measurement files that can't be properly measured:

- `__init__.py` files (re-exports only)
- `protocol.py` (type definitions)
- `gremlin.py` (pure dataclass)
- Files affected by import timing (`switcher.py`, `results.py`, `score.py`)

See `pyproject.toml` `[tool.coverage]` for full configuration.

#### For contributors

- **Don't skip tests** to improve coverage numbers
- **Do write tests** for all new code (TDD is still mandatory)
- If coverage drops significantly, investigate whether it's a measurement issue or missing tests

### Code Quality Checks

```bash
# Linting
uv run ruff check src tests
uv run ruff format --check src tests

# Type checking
uv run mypy

# ty is blocking on src, tests, scripts, benchmarks, examples and the root .py files (demo/ is not checked yet, #1150):
# CI's `typecheck` job runs it at Python 3.11 and 3.14 with every rule at error
uv run ty check src tests scripts benchmarks examples hermeticity_gate.py conftest.py sitecustomize.py --python-version 3.11
uv run ty check src tests scripts benchmarks examples hermeticity_gate.py conftest.py sitecustomize.py --python-version 3.14

# Non-blocking ty report (CI runs it as `type-report` until mypy and the report are removed in #1150; it does not gate merges)
uv run ty check src tests scripts benchmarks examples

# Run all checks (pre-commit runs these)
uv run pre-commit run --all-files
```

Every typing suppression in `src/` carries a reason of at least 15 characters: `# ty: ignore[<rule>]  # <reason>`,
`# cast: <reason>` on or above a `cast(...)`, and `# any: <reason>` on each line that refers to `Any` outside an import.
`tests/config/test_typing_suppressions.py` enforces this and compares the counts with
`tests/config/typing_suppressions_baseline.json`. The check fails when a count goes up or down, so update the
baseline file in the same pull request.

### Test Categories

We use [pytest-test-categories](https://github.com/mikelane/pytest-test-categories):

| Category | Marker                 | Characteristics                                | Timeout |
| -------- | ---------------------- | ---------------------------------------------- | ------- |
| Small    | `@pytest.mark.small`   | Pure functions, no I/O, no subprocess          | < 100ms |
| Medium   | `@pytest.mark.medium`  | Real filesystem, subprocess, localhost only    | < 10s   |
| Large    | `@pytest.mark.large`   | End-to-end, external services                  | < 60s   |

Tests are organized by **domain** (`tests/cache/`, `tests/config/`, `tests/plugin/`, etc.),
not by size. All sizes coexist within each domain directory, distinguished only by their marker.

### Documentation

- All public APIs need docstrings (Google style)
- Include doctests for examples
- Update user guide for behavior changes
- Run doctests: `uv run pytest --doctest-modules src/pytest_gremlins`

## Pull Request Checklist

Before submitting a PR, ensure:

- [ ] Tests written FIRST (TDD)
- [ ] All tests pass (`uv run pytest`)
- [ ] Type checking passes (`uv run mypy`)
- [ ] Linting passes (`uv run ruff check .`)
- [ ] Formatting correct (`uv run ruff format --check .`)
- [ ] Docstrings added/updated for public APIs
- [ ] Doctests pass (`uv run pytest --doctest-modules src/pytest_gremlins`)
- [ ] Documentation updated if behavior changed
- [ ] Commit messages follow conventional commits
- [ ] PR description explains the change

## Code Style

- **Quotes:** Single quotes for strings
- **Line length:** 120 characters
- **Imports:** Sorted with vertical hanging indent
- **Type hints:** Required for all public functions
- **Docstrings:** Google style, required for public APIs

Example:

```python
from __future__ import annotations

from typing import TYPE_CHECKING

from pytest_gremlins.operators import (
    ArithmeticOperator,
    BooleanOperator,
    ComparisonOperator,
)

if TYPE_CHECKING:
    from collections.abc import Sequence


def process_gremlins(
    operators: Sequence[str],
    *,
    parallel: bool = True,
) -> list[str]:
    """Process gremlins using the specified operators.

    Args:
        operators: Names of operators to use.
        parallel: Whether to run in parallel.

    Returns:
        List of gremlin IDs that were processed.

    Raises:
        ValueError: If no operators are specified.

    Examples:
        >>> process_gremlins(['comparison', 'boolean'])
        ['gremlin_001', 'gremlin_002', ...]

    """
    if not operators:
        raise ValueError('At least one operator must be specified')
    # Implementation...
```

## Getting Help

- Open an issue for bugs or feature requests
- Start a discussion for questions
- Check existing issues and discussions first

## Recognition

Contributors are recognized in our release notes. Thank you for helping make pytest-gremlins better!
