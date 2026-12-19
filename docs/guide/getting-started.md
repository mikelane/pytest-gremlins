# Getting Started

This guide will help you get pytest-gremlins up and running with your project in under five minutes.

## What is Mutation Testing?

Mutation testing measures test suite quality by injecting small bugs (mutations) into your code
and checking if your tests catch them. If a mutation survives (tests still pass), you have a gap
in your test coverage.

pytest-gremlins calls these mutations "gremlins" - and your job is to zap them with good tests.

## Requirements

Before you begin, ensure you have:

- Python 3.11 or later
- pytest 8.4.2 or later
- A project with existing tests

## Installation

### Using pip

```bash
pip install pytest-gremlins
```

### Using uv (recommended)

[uv](https://github.com/astral-sh/uv) is a fast Python package manager. Install pytest-gremlins as a development dependency:

```bash
uv add --dev pytest-gremlins
```

### Using poetry

```bash
poetry add --group dev pytest-gremlins
```

### Using pipx (for CLI tools)

If you want to run pytest-gremlins across multiple projects without installing it in each:

```bash
pipx install pytest-gremlins
```

### Verifying Installation

Verify the installation by checking pytest's help:

```bash
pytest --help | grep gremlins
```

You should see the `--gremlins` option listed.

## First Mutation Test Walkthrough

Let's walk through mutation testing with a simple example project.

### Step 1: Create a Sample Project

Create a file `calculator.py`:

```python
# calculator.py
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b

def is_positive(n: int) -> bool:
    """Check if a number is positive."""
    return n > 0

def divide(a: int, b: int) -> float:
    """Divide a by b."""
    if b == 0:
        raise ValueError("Cannot divide by zero")
    return a / b
```

### Step 2: Create Tests

Create a file `test_calculator.py`:

```python
# test_calculator.py
import pytest
from calculator import add, is_positive, divide

def test_add_positive_numbers():
    assert add(2, 3) == 5

def test_add_negative_numbers():
    assert add(-1, -1) == -2

def test_is_positive_returns_true():
    assert is_positive(5) is True

def test_is_positive_returns_false():
    assert is_positive(-5) is False

def test_divide_basic():
    assert divide(10, 2) == 5.0

def test_divide_by_zero_raises():
    with pytest.raises(ValueError):
        divide(10, 0)
```

### Step 3: Run Normal Tests First

Ensure your tests pass before running mutation testing. pytest-gremlins only runs the mutation phase
when every test in this baseline run passes (failing non-test checks such as coverage thresholds do
not block it):

```bash
pytest test_calculator.py -v
```

Expected output:

```text
test_calculator.py::test_add_positive_numbers PASSED
test_calculator.py::test_add_negative_numbers PASSED
test_calculator.py::test_is_positive_returns_true PASSED
test_calculator.py::test_is_positive_returns_false PASSED
test_calculator.py::test_divide_basic PASSED
test_calculator.py::test_divide_by_zero_raises PASSED

6 passed
```

### Step 4: Run Mutation Testing

Now unleash the gremlins:

```bash
pytest --gremlins --gremlin-targets=calculator.py test_calculator.py
```

pytest-gremlins will:

1. **Instrument your code** - Parse source files and embed all possible mutations
2. **Build coverage map** - Run tests once to determine which tests cover which code
3. **Feed the gremlins** - Activate each mutation and run relevant tests
4. **Report results** - Show which gremlins survived (test gaps) and which were zapped

### Step 5: Understand the Output

The mutation report at the end of the run looks like this (from a real run of this example,
with the project directory shortened to `/home/you/calc`):

```text
======================= pytest-gremlins mutation report ========================

Zapped: 9 gremlins (75%)
Survived: 3 gremlins (25%)

Mutation score: 75.0%

Top surviving gremlins:
  /home/you/calc/calculator.py:8 > to >=              (comparison)
  /home/you/calc/calculator.py:8 boundary shift +/-1  (boundary)
  /home/you/calc/calculator.py:8 boundary shift +/-1  (boundary)

Run with --gremlin-report=html for detailed report.
=======================================  =======================================
```

Each survivor line shows the location, what the gremlin changed, and the operator that made it.

**Understanding the results:**

| Term | Meaning |
|------|---------|
| **Zapped** | Your tests caught these mutations - good! |
| **Survived** | Your tests missed these mutations - these are test gaps |
| **Mutation Score** | `(zapped + timeout) / (total - pardoned)`, as a percentage (higher is better). The console prints it as `Mutation score:` after the counts (rounded down, so a run with a survivor never shows `100.0%`); the `Zapped` percentage is `zapped / total`. The JSON report's `summary.percentage` holds the same score. |

In this example, all three survivors are on line 8, `return n > 0` in `is_positive()`:

1. **`> to >=`** - Changing `n > 0` to `n >= 0` was not caught, because no test checks `n = 0`.
2. **`boundary shift +/-1`, twice** - Changing the `0` to `1` (`n > 1`) and to `-1` (`n > -1`)
   was not caught either. The tests use only `5` and `-5`, which are far from the boundary.

The other nine gremlins, including the ones in `add()` and `divide()`, were zapped.

### Step 6: Fix the Test Gaps

Add tests at the boundary to catch the surviving gremlins:

```python
def test_is_positive_zero():
    """Zero is not positive - catches the >= and n > -1 mutations."""
    assert is_positive(0) is False

def test_is_positive_one():
    """One is positive - catches the n > 1 mutation."""
    assert is_positive(1) is True
```

### Step 7: Re-run Mutation Testing

```bash
pytest --gremlins --gremlin-targets=calculator.py test_calculator.py
```

Now you should see:

```text
======================= pytest-gremlins mutation report ========================

Zapped: 12 gremlins (100%)
Survived: 0 gremlins (0%)

Mutation score: 100.0%

Run with --gremlin-report=html for detailed report.
=======================================  =======================================
```

All gremlins zapped - your tests are now more robust.

## Understanding the Workflow

pytest-gremlins follows this workflow for speed:

```text
1. Instrument Code
   - Parse Python AST
   - Embed all mutations with switches
   - No file I/O during test runs

2. Build Coverage Map
   - Run tests once with coverage tracking
   - Map tests to lines they cover
   - 10-100x reduction in test runs

3. Test Gremlins
   - For each gremlin, run ONLY relevant tests
   - Stop on first test failure (early exit)
   - Parallel execution available

4. Report Results
   - Console summary (default)
   - HTML reports for detailed analysis
   - JSON for CI integration
```

Common questions about run time, scores and CI are in the [FAQ](faq.md).

## Next Steps

Now that you understand the basics:

- [Configuration](configuration.md) - Customize behavior via `pyproject.toml` or CLI
- [Operators](operators.md) - Learn about available mutation types
- [Reports](reports.md) - Generate HTML and JSON reports for detailed analysis

## Quick Reference

| Task | Command |
|------|---------|
| Basic mutation testing | `pytest --gremlins` |
| Target specific files | `pytest --gremlins --gremlin-targets=src/mymodule.py` |
| Generate HTML report | `pytest --gremlins --gremlin-report=html` |
| Use caching | `pytest --gremlins --gremlin-cache` |
| Parallel execution (xdist) | `pytest --gremlins -n auto` |
| Parallel execution (built-in) | `pytest --gremlins --gremlin-parallel` |
| Use specific operators | `pytest --gremlins --gremlin-operators=comparison,boolean` |
