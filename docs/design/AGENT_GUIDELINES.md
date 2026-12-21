# Agent Guidelines & Development Standards

> "Discipline is the bridge between goals and accomplishment."

This document defines the guardrails, processes, and standards that all agents (and humans) must
follow when developing pytest-gremlins.

> **Status note (2026-12-20, v1.17.0).** `CLAUDE.md` in the repository root is the source of truth for the release
> process, CI details and project structure. Where this page and `CLAUDE.md` or the config files
> (`pyproject.toml`, `.pre-commit-config.yaml`, `.github/workflows/`) disagree, they win. The excerpts and trees
> below are abridged.

---

## Table of Contents

1. [Core Principles](#core-principles)
2. [TDD: The Four Laws](#tdd-the-four-laws)
3. [BDD: Behavior-Driven Development](#bdd-behavior-driven-development)
4. [Development Workflow](#development-workflow)
5. [Git & Branching Strategy](#git--branching-strategy)
6. [Code Quality Standards](#code-quality-standards)
7. [Testing Strategy](#testing-strategy)
8. [Documentation Requirements](#documentation-requirements)
9. [CI/CD Pipeline](#cicd-pipeline)
10. [Release Process](#release-process)
11. [Agent Boundaries](#agent-boundaries)

---

## Core Principles

1. **Tests before code** - A failing test comes before every production change
2. **Documentation is code** - Same lifecycle, same rigor, same CI enforcement
3. **Small, reviewable PRs** - Stack with `gh stack` only when blocked on an unmerged parent PR
4. **Isolated development** - All work happens in git worktrees
5. **Automate everything** - If a human has to remember it, automate it
6. **Dogfood early** - Use pytest-gremlins on pytest-gremlins ASAP

---

## TDD: The Four Laws

These four rules apply to every change under `src/`:

### Law 1: Failing Test First
>
> You may not write any production code unless it is to make a failing test pass.

Before touching `src/`, there must be a failing test in `tests/`. No "I'll add tests later."
No "this is just a small change." No exceptions.

### Law 2: Minimal Test Code
>
> You may only write as much test code as required to make a test fail (and build/compile failures count as test failures).

Don't write a complete test suite upfront. Write ONE assertion that fails. Make it pass. Write the next assertion. Red-green-red-green.

### Law 3: Minimal Production Code
>
> You may only write as much production code as required to make a failing test pass.

Don't gold-plate. Don't add "while I'm here" features. Write the minimum code to go from red to green.

### Law 4: Refactor
>
> Engage in pragmatic refactoring once tests are passing.

Green means you can refactor. Improve structure, extract methods, rename things. But only when green. And stay green.

### The TDD Cycle

```text
┌─────────────────────────────────────────────────────────────┐
│                                                             │
│    ┌─────────┐     ┌─────────┐     ┌─────────────┐         │
│    │  RED    │────►│  GREEN  │────►│  REFACTOR   │         │
│    │         │     │         │     │             │         │
│    │ Write a │     │ Write   │     │ Clean up    │         │
│    │ failing │     │ minimal │     │ while       │         │
│    │ test    │     │ code to │     │ staying     │         │
│    │         │     │ pass    │     │ green       │         │
│    └─────────┘     └─────────┘     └──────┬──────┘         │
│         ▲                                 │                 │
│         │                                 │                 │
│         └─────────────────────────────────┘                 │
│                                                             │
└─────────────────────────────────────────────────────────────┘
```

---

## BDD: Behavior-Driven Development

We use **Gherkin** to define behaviors and **Cucumber** (via pytest-bdd) for automated acceptance testing.

### The BDD Flow

1. **PM Agent** writes Gherkin scenarios based on requirements
2. **QA Agent** reviews scenarios, adds edge cases
3. **Dev Agent** implements step definitions (tests) FIRST
4. **Dev Agent** implements production code to make steps pass
5. **Scenarios become living documentation**

### Gherkin Standards

```gherkin
Feature: Mutation Switching
  As a developer using pytest-gremlins
  I want mutations to be controlled via environment variable
  So that I can run tests against different mutations without reloading code

  Background:
    Given a Python file with a comparison operator
    And the file has been instrumented with gremlins

  Scenario: Default behavior runs original code
    Given no ACTIVE_GREMLIN environment variable is set
    When I execute the instrumented code
    Then the original comparison logic executes

  Scenario: Setting ACTIVE_GREMLIN activates a mutation
    Given ACTIVE_GREMLIN is set to "gremlin_001"
    When I execute the instrumented code
    Then the mutated comparison logic executes

  Scenario Outline: Different gremlins produce different mutations
    Given ACTIVE_GREMLIN is set to "<gremlin_id>"
    When I execute the comparison "age >= 18"
    Then the result matches "<expected_operator>"

    Examples:
      | gremlin_id  | expected_operator |
      | gremlin_001 | age > 18          |
      | gremlin_002 | age < 18          |
      | gremlin_003 | age >= 17         |
```

### Scenario Guidelines

- **Declarative, not imperative** - Describe WHAT, not HOW
- **Business language** - Avoid technical implementation details
- **One behavior per scenario** - Keep them focused
- **Use Background** - For common setup across scenarios
- **Scenario Outlines** - For parameterized testing

### File Organization

Feature files live in `features/` (today: `features/e2e_plugin.feature`). Add a new `.feature` file per
behavior area rather than growing one file without bound.

---

## Development Workflow

### 1. Story Breakdown (PM Agent)

- PM agent breaks epics into stories
- Stories have clear acceptance criteria (Gherkin scenarios)
- Stories are sized for single PRs where possible

### 2. Development (Dev Agent)

```bash
# 1. Create isolated worktree
git worktree add .worktrees/feature-xyz -b feature/xyz

# 2. Navigate to worktree
cd .worktrees/feature-xyz

# 3. Write Gherkin scenarios (if not already done)
# 4. Write step definitions (failing tests)
# 5. Write minimal production code
# 6. Refactor while green
# 7. Commit with conventional commits

# 8. Create stacked PRs with native GitHub stacks (only for work blocked on an unmerged parent PR)
gh stack init issue-1-protocol issue-2-mutations issue-3-tests

# 9. Push the branches and open linked PRs
gh stack submit --auto
```

### 3. Code Review (Reviewer Agent)

- Automated review against standards
- Check TDD compliance (tests exist, coverage adequate)
- Check documentation updates
- Check conventional commit format

### 4. Merge

- All status checks pass
- No conflicts with base branch
- Reviewer agent approves
- Squash merge to maintain linear history

### 5. Cleanup

```bash
# Remove worktree after merge
git worktree remove .worktrees/feature-xyz
```

---

## Git & Branching Strategy

### Branch Naming

```text
feature/short-description    # New features
fix/short-description        # Bug fixes
docs/short-description       # Documentation only
refactor/short-description   # Code refactoring
chore/short-description      # Maintenance tasks
```

### Commit Messages (Conventional Commits)

```text
type(scope): description

[optional body]

[optional footer]
```

**Types:** `feat`, `fix`, `docs`, `style`, `refactor`, `perf`, `test`, `chore`, `ci`

**Examples:**

```text
feat(operators): add comparison operator

Implements the comparison gremlin operator that mutates
<, <=, >, >=, ==, != operators.

Closes #42
```

```text
fix(instrumentation): handle async functions correctly

Async functions were losing their coroutine status after
instrumentation. This preserves the async wrapper.

Fixes #57
```

### Stacked PRs

- **Max PR size:** ~400 lines changed (soft limit)
- **Stack depth:** As needed, but prefer shallow (2-3 PRs)
- **Each PR:** Single logical change, independently reviewable

### Worktree Requirements

**All development happens in isolated git worktrees.** Never commit directly from the main worktree.

```bash
# List active worktrees
git worktree list

# Create worktree for feature (always inside .worktrees/)
git worktree add .worktrees/{branch-name} -b {branch-name}

# Remove when done
git worktree remove .worktrees/{branch-name}
```

---

## Code Quality Standards

### Python Version Support

- Python 3.11, 3.12, 3.13, 3.14
- Test all versions in CI matrix
- Use `from __future__ import annotations` for forward compat

### Project Structure

This tree is abridged. It omits, among others, `control_run.py`, `process_tree.py`, `verdicts.py`,
`rerun_options.py`, `schema/`, `reporting/stryker_export.py`, `reporting/sonarqube_export.py` and
`parallel/persistent_pool.py`, and the test tree omits `integration/`, `small/`, `docs/`, `scripts/` and `fixtures/`.

```text
pytest-gremlins/
├── src/
│   └── pytest_gremlins/
│       ├── __init__.py
│       ├── config.py           # Configuration loading
│       ├── plugin.py           # pytest plugin hooks
│       ├── operators/
│       │   ├── __init__.py
│       │   ├── protocol.py     # GremlinOperator protocol
│       │   ├── registry.py     # OperatorRegistry
│       │   ├── comparison.py
│       │   ├── arithmetic.py
│       │   ├── boolean.py
│       │   ├── boundary.py
│       │   └── return_value.py
│       ├── instrumentation/
│       │   ├── __init__.py
│       │   ├── gremlin.py      # Gremlin dataclass
│       │   ├── transformer.py  # AST transformation
│       │   ├── switcher.py     # Mutation switching logic
│       │   ├── finder.py       # Mutation point finder
│       │   └── pragma.py       # Pardon pragma parsing
│       ├── coverage/
│       │   ├── __init__.py
│       │   ├── mapper.py       # Coverage-guided selection
│       │   ├── collector.py    # Coverage data collection
│       │   ├── context_plugin.py # Coverage.py dynamic context
│       │   ├── selector.py     # Test selection
│       │   └── prioritized_selector.py
│       ├── cache/
│       │   ├── __init__.py
│       │   ├── hasher.py       # Content hashing
│       │   ├── store.py        # SQLite result cache
│       │   └── incremental.py  # Cache coordinator
│       ├── parallel/
│       │   ├── __init__.py
│       │   ├── pool.py         # Worker pool
│       │   ├── batch_executor.py
│       │   ├── aggregator.py
│       │   └── distribution.py
│       └── reporting/
│           ├── __init__.py
│           ├── results.py      # GremlinResult dataclass
│           ├── score.py        # MutationScore
│           ├── console.py
│           ├── html.py
│           ├── json_reporter.py
│           └── history.py      # Run history tracking
├── tests/
│   ├── conftest.py
│   ├── benchmark/              # Benchmark tests
│   ├── cache/                  # Cache domain tests
│   ├── config/                 # Config domain tests
│   ├── coverage_module/        # Coverage domain tests
│   ├── instrumentation/        # Instrumentation domain tests
│   ├── operators/              # Operator domain tests
│   ├── parallel/               # Parallel domain tests
│   ├── plugin/                 # Plugin integration tests
│   └── reporting/              # Reporting domain tests
├── features/                   # Gherkin scenarios
│   └── ...
├── docs/
│   ├── design/
│   │   ├── NORTH_STAR.md
│   │   ├── OPERATORS.md
│   │   ├── AGENT_GUIDELINES.md
│   │   └── XDIST_INTEGRATION.md
│   ├── api/
│   └── changelog.md
├── pyproject.toml
├── tox.ini
├── .pre-commit-config.yaml
├── CLAUDE.md
├── README.md
├── CONTRIBUTING.md
├── CODE_OF_CONDUCT.md
└── LICENSE
```

### Type Checking (ty)

**Strict from day one.** ty is the only type gate, and every rule is an error. No `# ty: ignore[rule]` without a
reason.

```toml
# pyproject.toml
[tool.ty.environment]
python-version = "3.11"

[tool.ty.rules]
all = "error"
```

CI runs `uv run ty check --color never <paths> --python-version 3.11`, then the same at 3.14, over every tracked
Python path (`src`, `tests`, `scripts`, `benchmarks`, `examples`, `demo` and the root `.py` files). Missing
annotations stay a ruff finding (`ANN`), because ty has no rule for them.

### Linting (Ruff)

This is an abridged excerpt. The real config is `[tool.ruff]` in `pyproject.toml`, and it selects many more rule
families: pep8-naming (`N`), mccabe (`C90`), bandit (`S`), pytest-style (`PT`), `PERF`, builtins (`A`),
`TRY`, logging (`LOG`), return (`RET`), future-annotations (`FA`), pie (`PIE`), `FLY`, raise
(`RSE`), pydocstyle (`D`, Google convention) and annotations (`ANN`), on top of the families below.

```toml
# pyproject.toml (excerpt)
[tool.ruff]
line-length = 120
target-version = "py311"

[tool.ruff.lint]
select = [
    "E", "W", "F",   # pycodestyle and Pyflakes
    "B", "C4", "UP", # bugbear, comprehensions, pyupgrade
    "ARG", "SIM", "TCH", "PTH", "ERA", "PL", "RUF",
    # ... and the families listed above
]
ignore = [
    "PLR0913",  # Too many arguments
    "D100", "D104", "D107", "TRY003", "S603", "PT001", "TC003",
]

[tool.ruff.format]
quote-style = "single"
```

Ruff does not select `I`. Import sorting is the separate `isort` pre-commit hook below.

### Import Sorting (isort pre-commit hook)

Vertical hanging indent with force grid wrap:

```python
# Correct
from pytest_gremlins.operators import (
    ArithmeticOperator,
    BooleanOperator,
    ComparisonOperator,
    GremlinOperator,
    OperatorRegistry,
)

# Wrong
from pytest_gremlins.operators import ArithmeticOperator, BooleanOperator, ComparisonOperator
```

### Pre-commit

Ruff and ty run from the uv environment (`uv run --frozen`), so `uv.lock` is the single source of
truth for their versions. There is no `ruff-pre-commit` entry. This is an excerpt;
the full config is `.pre-commit-config.yaml`. It also runs isort, bandit, detect-secrets, markdownlint, cspell,
`check-json`, `check-added-large-files`, a `pyproject.toml` validator and `no-commit-to-branch`, which blocks
commits made directly on `main`.

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/pre-commit/pre-commit-hooks
    rev: v6.0.0
    hooks:
      - id: trailing-whitespace
      - id: end-of-file-fixer
      - id: check-yaml
        args: [--unsafe]
      - id: check-toml
      - id: debug-statements

  - repo: local
    hooks:
      - id: ruff-check-commit
        name: ruff check (staged files)
        entry: uv run --frozen ruff check --force-exclude --fix --exit-non-zero-on-fix
        language: system
        types_or: [python, pyi, jupyter]
        require_serial: true
        stages: [pre-commit]
      - id: ruff-format-commit
        name: ruff format (staged files)
        entry: uv run --frozen ruff format --force-exclude
        language: system
        types_or: [python, pyi, jupyter]
        require_serial: true
        stages: [pre-commit]
      - id: ty-commit
        name: ty check (gated paths, Python 3.11)
        entry: >-
          uv run --frozen ty check --color never
          src tests scripts benchmarks examples demo hermeticity_gate.py conftest.py sitecustomize.py
          --python-version 3.11
        language: system
        files: ^((src|tests|scripts|benchmarks|examples|demo)/|(hermeticity_gate|conftest|sitecustomize)\.py$)
        types_or: [python, pyi]
        pass_filenames: false
        stages: [pre-commit]

  - repo: https://github.com/commitizen-tools/commitizen
    rev: v4.19.3
    hooks:
      - id: commitizen
        stages: [commit-msg]
```

---

## Testing Strategy

### Test Categories (pytest-test-categories)

We dogfood [pytest-test-categories](https://github.com/mikelane/pytest-test-categories) from day one:

| Category   | Characteristics                                         | Timeout | When to Run          |
| ---------- | ------------------------------------------------------- | ------- | -------------------- |
| **Small**  | Pure functions, no I/O, no network, mocked dependencies | < 100ms | Always, every commit |
| **Medium** | Database, filesystem, multiple components               | < 10s   | PR checks, pre-merge |
| **Large**  | End-to-end, real external services, full system         | < 60s   | Nightly, release     |

### Test File Organization

Tests are organized by domain module, not by test size. Test size categories
(small, medium, large) are assigned via pytest markers, not directory nesting:

```text
tests/
├── conftest.py              # Shared fixtures
├── benchmark/               # Benchmark tests
├── cache/                   # Cache domain tests
├── config/                  # Config domain tests
├── coverage_module/         # Coverage domain tests
├── instrumentation/         # Instrumentation domain tests
├── operators/               # Operator domain tests
├── parallel/                # Parallel domain tests
├── plugin/                  # Plugin integration tests
└── reporting/               # Reporting domain tests
```

### Test Naming

**Do NOT use "should" in test names.** Use declarative statements:

```python
# WRONG - "should" is always true whether or not it passes
def test_comparison_operator_should_return_mutations():
    ...

# CORRECT - Statement that can be falsified
def test_comparison_operator_returns_mutations_for_less_than():
    ...

def test_comparison_operator_returns_empty_list_for_non_comparison_node():
    ...
```

### Test Structure

No branching, loops, or complexity in tests. Use parametrization:

```python
# WRONG - Logic in test
def test_comparison_mutations():
    for op in [ast.Lt, ast.LtE, ast.Gt]:
        node = make_comparison(op)
        result = operator.mutate(node)
        if op == ast.Lt:
            assert len(result) == 2
        else:
            assert len(result) == 3

# CORRECT - Parametrized, no logic
@pytest.mark.parametrize(
    ('input_op', 'expected_mutation_count'),
    [
        (ast.Lt, 2),
        (ast.LtE, 2),
        (ast.Gt, 2),
        (ast.Eq, 1),
        (ast.NotEq, 1),
    ],
)
def test_comparison_operator_mutation_count(input_op, expected_mutation_count):
    node = make_comparison(input_op)
    result = operator.mutate(node)
    assert len(result) == expected_mutation_count
```

### Coverage Requirements

- **Coverage (line and branch combined):** ≥ 97% (`fail_under` in `[tool.coverage.report]`, `pyproject.toml`)
- **Mutation score:** pytest-gremlins runs on itself in `.github/workflows/dogfood.yml`; see that
  workflow for the gate it enforces

CI fails if coverage drops below thresholds.

### Running Tests

```bash
# All small tests (fast, always safe)
uv run pytest tests -m small

# Small + medium (PR checks)
uv run pytest tests -m "small or medium"

# All tests including large (nightly/release)
uv run pytest

# Single test file
uv run pytest tests/operators/test_comparison.py

# Single test
uv run pytest tests/operators/test_comparison.py::test_comparison_operator_returns_mutations

# With coverage
uv run pytest --cov=pytest_gremlins --cov-report=html

# Tox for all Python versions
uv run tox
```

---

## Documentation Requirements

### Documentation Is Code

Documentation has the same lifecycle as code:

- Lives in version control
- Reviewed in PRs
- Tested in CI (doctests, link checking)
- Released with code

### Types of Documentation

1. **README.md** - First impression, quick start, badges
2. **User Guide** - How to use pytest-gremlins
3. **API Reference** - Auto-generated from docstrings
4. **Design Docs** - Architecture decisions (this folder)
5. **Changelog** - Written by hand in the CHANGELOG PR before each release (see Release Process)
6. **Contributing Guide** - How to contribute
7. **Code of Conduct** - Community standards

### Docstrings

All public APIs must have docstrings with:

- One-line summary
- Extended description (if needed)
- Args with types and descriptions
- Returns with type and description
- Raises with exception types
- Examples (as doctests)

```python
def mutate(self, node: ast.Compare) -> list[ast.Compare]:
    """Generate mutated variants of a comparison node.

    Takes an AST Compare node and returns all possible mutations
    based on the comparison operator.

    Args:
        node: An AST Compare node (e.g., `a < b`).

    Returns:
        List of mutated Compare nodes, each representing one gremlin.
        Returns empty list if the node cannot be mutated.

    Raises:
        TypeError: If node is not an ast.Compare instance.

    Examples:
        >>> import ast
        >>> node = ast.parse('a < b', mode='eval').body
        >>> operator = ComparisonOperator()
        >>> mutations = operator.mutate(node)
        >>> len(mutations)
        2

    """
```

### Doctests

**Doctests are mandatory for all public API examples.** They serve dual purpose:

1. Living documentation that's always accurate
2. Additional test coverage

CI runs doctests with test-category enforcement disabled (doctests cannot carry size markers):

```bash
uv run pytest --doctest-modules src/pytest_gremlins --override-ini="test_categories_enforcement=disabled"
```

### ReadTheDocs

- Built from Markdown (MkDocs)
- Auto-deployed on merge to main
- API docs generated from docstrings
- Versioned docs for each release

### Documentation Review Checklist

Every PR touching code must address documentation:

- [ ] Docstrings updated for changed functions
- [ ] User guide updated if behavior changes
- [ ] Examples tested (doctests pass)
- [ ] README updated if needed

### Docs Freshness (Review Rule)

A PR whose diff changes user-facing behavior and touches nothing under `docs/` is a review finding of
**MEDIUM** severity, unless the PR description says why no docs change is needed. User-facing behavior means:
options or defaults, verdicts, exit codes, console, report or warning output, or what gets mutated. The PR
template asks the author to state which case applies in its required Docs section. Reviewers, including
pr-reviewer agents, check that section against the diff.

When a PR changes an option, a default, a verdict, an exit code, or console, report or warning output, the reviewer
also searches `docs/` and `README.md` for the option name, the old default value and the old message text. Every
hit the PR leaves unchanged is a **MEDIUM** finding, unless the PR description explains why that page is still
accurate. The PR template asks the author to list the pages that mention the changed behavior, or to say there are none.

---

## CI/CD Pipeline

CI runs from `.github/workflows/ci.yml` and releases from `.github/workflows/release.yml`. The workflow
files are the source of truth for their steps. The jobs include Lint, Type Check, Documentation, Security Audit and
All Checks Passed. Other workflows cover the large test tier (`large-tier.yml`), self-testing (`dogfood.yml`),
benchmarks (`benchmarks.yml`), docs (`docs.yml`) and tagging a release (`tag-release.yml`). The Test jobs run the
suite with `-n auto --dist loadgroup` (see "CI Test Parallelism" in `CLAUDE.md`). The branch protection settings
themselves live on GitHub, not in the repository.

---

## Release Process

The release process (changelog format and docs gate, the cache-marker and wip gates, the CI gate, the release
branch, and the Test PyPI escape hatch) is documented once, in
[CLAUDE.md](https://github.com/mikelane/pytest-gremlins/blob/main/CLAUDE.md) under "Release Process". Do not
duplicate it here. In short, there is one path:

1. Run `scripts/prepare_release.py`. It creates `release/v<version>` with the version bump and a changelog entry.
2. Fill in the changelog entry and open the release PR. The `Release PR Gates` job checks it.
3. Merge the PR. `tag-release.yml` tags the merge commit and dispatches `release.yml`, which publishes to PyPI once
   its gates pass. There is no manual PyPI approval step.

Never run `cz bump` by hand.

### When to Release

- After merging 3-5 PRs (routine)
- After any security fix (immediately)
- After a significant bug fix users are waiting on

### When to Pause and Think First

- **Breaking changes:** Write migration notes in `CHANGELOG.md` before bumping. Users
  need to know what breaks and how to update their code.
- **Major version bumps:** Discuss with the team first. A major bump signals a
  compatibility contract change and should not be accidental.

### MLP Definition (historical)

The v1.0.0 "Minimum Loveable Product" checklist that stood here shipped long ago, and the project is now at v1.17.0.
It is removed so it cannot be read as open work. The current quality gates are the ones in the
[Coverage Requirements](#coverage-requirements) and CI sections.

---

## Agent Boundaries

### What Agents CAN Do Autonomously

- Create branches and worktrees
- Write tests (TDD - tests first!)
- Write production code (to pass tests)
- Run tests and fix failures
- Create commits (conventional format)
- Create PRs (stacked with `gh stack` when needed)
- Respond to review feedback
- Merge PRs (when all checks pass + reviewer approves + no conflicts)
- Update documentation alongside code

### What Agents CANNOT Do Without Human Approval

- Deviate from agreed roadmap/issue ACs
- Make architectural decisions not in design docs
- Change what a release contains or when one is cut (the release PR carries the version bump and changelog, and a
  human decides to merge it; see the release process above)
- Modify CI/CD pipeline
- Change branch protection rules
- Modify agent guidelines (this document)
- Skip tests or reduce coverage
- Add `# type: ignore` without justification
- Bypass pre-commit hooks

### Agent Suggestions

Agents may **suggest** changes to:

- Architecture
- Roadmap priorities
- New features not in backlog
- Process improvements

But humans decide. Agents implement.

### Validation Requirements

Before creating a PR, agents must:

1. Run all small tests (always)
2. Run medium tests (always, unless > 5 min)
3. Run large tests (if touching integration points)
4. Verify type checking passes
5. Verify linting passes
6. Verify doctests pass
7. Verify documentation builds

If small tests ever become "too slow," something is wrong. Fix it.

---

## References

- [pytest-test-categories](https://github.com/mikelane/pytest-test-categories)
- [dioxide](https://github.com/mikelane/dioxide)
- [Open Source Guides](https://opensource.guide/)
- [Conventional Commits](https://www.conventionalcommits.org/)
- [GitHub Stacks (`gh stack`)](https://github.com/github/gh-stack)
- [Commitizen](https://commitizen-tools.github.io/commitizen/)
