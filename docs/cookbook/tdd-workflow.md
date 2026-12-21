# TDD with Mutation Testing

Integrate mutation testing into your Test-Driven Development workflow for stronger tests.

## Goal

Extend the classic Red-Green-Refactor cycle with mutation testing to ensure tests are not just
passing, but actually catching bugs.

## Prerequisites

- Understanding of TDD fundamentals
- pytest-gremlins installed
- A project with tests

## The Extended TDD Cycle

Traditional TDD:

```text
RED → GREEN → REFACTOR
```

TDD with Mutation Testing:

```text
RED → GREEN → REFACTOR → MUTATE
```

The **MUTATE** phase uses pytest-gremlins to verify your tests would catch bugs in the code you just wrote.

## Steps

1. Understand the extended cycle
2. Configure for fast feedback
3. Practice the workflow
4. Integrate into your routine

## Configuration

### Fast Feedback Configuration

Create `pyproject.toml` optimized for TDD:

<!-- recipe: tdd file pyproject.toml -->
```toml
[project]
name = "myproject"
version = "1.0.0"

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-gremlins>=1.12",
    "pytest-watcher>=0.4",  # For continuous testing
]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers --tb=short"
pythonpath = ["src"]

[tool.pytest-gremlins]
paths = ["src"]

# TDD-friendly operator selection (these five are the built-in operators)
operators = [
    "comparison",    # Comparison operators: >= to >
    "boundary",      # Off-by-one constants: 18 to 17 or 19
    "arithmetic",    # Math operations
    "boolean",       # Logic conditions
    "return",        # Return values
]
```

The `-x` flag stops at the first failure. Pass it on the command line, as the aliases below do, rather than in
`addopts`, so it does not apply to every pytest run you start.

### Shell Aliases

Add to your `.bashrc` or `.zshrc`:

```bash
# TDD workflow aliases
alias t='pytest -x --tb=short'                    # Quick test run
alias tw='ptw . -x --tb=short'                    # Watch mode
alias tm='pytest --gremlins --gremlin-cache -x'   # Mutate
alias tdd='pytest -x && pytest --gremlins --gremlin-cache -x'  # Full cycle
```

## The Workflow

The examples below come from a real run. Every command and report was captured with pytest-gremlins 1.17.0 on a
project laid out like this, with the configuration shown above:

```text
myproject/
├── pyproject.toml
├── src/myproject/
│   ├── __init__.py
│   ├── calculator.py
│   └── validator.py
└── tests/
    ├── test_calculator.py
    └── test_validator.py
```

The `pyproject.toml` needs `pythonpath = ["src"]` under `[tool.pytest.ini_options]` so the tests can import
`myproject` without installing it. The reports print absolute paths; the examples show them as
`/path/to/myproject/...`.

### Phase 1: RED - Write a Failing Test

Write a test for the behavior you want, in `tests/test_calculator.py`. This first test checks only that adding zero
returns the other number:

<!-- recipe: tdd file tests/test_calculator.py -->
```python
"""Tests for calculator module."""

from myproject.calculator import add


def test_add_zero_returns_other_number() -> None:
    """Adding zero returns the other number."""
    assert add(5, 0) == 5
```

Run the test. It fails because `calculator.py` does not exist yet:

<!-- recipe: tdd run exit=2 -->
```bash
pytest -x --tb=short
```

<!-- recipe: tdd output -->
```text
tests/test_calculator.py:3: in <module>
    from myproject.calculator import add
E   ModuleNotFoundError: No module named 'myproject.calculator'
=========================== short test summary info ============================
ERROR tests/test_calculator.py
!!!!!!!!!!!!!!!!!!!!!!!!!! stopping after 1 failures !!!!!!!!!!!!!!!!!!!!!!!!!!!
```

### Phase 2: GREEN - Make It Pass

Write the minimum code to pass, in `src/myproject/calculator.py`:

<!-- recipe: tdd file src/myproject/calculator.py -->
```python
"""Calculator module."""


def add(a: int | float, b: int | float) -> int | float:
    """Add two numbers."""
    return a + b
```

Run the test again:

<!-- recipe: tdd run -->
```bash
pytest -x --tb=short
```

<!-- recipe: tdd output -->
```text
1 passed in 0.00s
```

### Phase 3: REFACTOR - Improve the Code

If the code needs it, refactor while the tests stay green. In this example the code is already as small as it gets,
so run the tests once more and move on.

### Phase 4: MUTATE - Verify Test Strength

Now run mutation testing to see whether your test would catch a bug in `add`:

<!-- recipe: tdd run -->
```bash
pytest --gremlins --gremlin-cache -x
```

One gremlin survives:

<!-- recipe: tdd output -->
```text
======================= pytest-gremlins mutation report ========================

Zapped: 1 gremlins (50%)
Survived: 1 gremlins (50%)

Mutation score: 50.0%

Top surviving gremlins:
  /path/to/myproject/src/myproject/calculator.py:6 + to -               (arithmetic)

Run with --gremlin-report=html for detailed report.
```

The survivor shows that if someone changed `a + b` to `a - b`, your test would still pass. That is true:
`5 - 0` and `5 + 0` are both 5. Adding zero cannot tell addition from subtraction.

### Back to RED - Strengthen Tests

Add a test with two non-zero numbers to `tests/test_calculator.py`:

<!-- recipe: tdd file tests/test_calculator.py -->
```python
"""Tests for calculator module."""

from myproject.calculator import add


def test_add_zero_returns_other_number() -> None:
    """Adding zero returns the other number."""
    assert add(5, 0) == 5


def test_add_two_positive_numbers() -> None:
    """Adding two positive numbers returns their sum."""
    assert add(2, 3) == 5
```

`2 - 3` is `-1`, not `5`, so the mutated code fails this test. Run mutation testing again:

<!-- recipe: tdd run -->
```bash
pytest --gremlins --gremlin-cache -x
```

<!-- recipe: tdd output -->
```text
======================= pytest-gremlins mutation report ========================

Zapped: 2 gremlins (100%)
Survived: 0 gremlins (0%)

Mutation score: 100.0%

Run with --gremlin-report=html for detailed report.
```

All gremlins are zapped. The new test is the one that did it.

## Complete Example: Boundary Conditions

A comparison like `age >= 18` has a different kind of weak spot: the boundary.

### RED - Write the Test

In `tests/test_validator.py`:

<!-- recipe: tdd file tests/test_validator.py -->
```python
"""Tests for age validator."""

from myproject.validator import is_adult


def test_eighteen_is_adult() -> None:
    """Age 18 is an adult."""
    assert is_adult(18) is True
```

### GREEN - Make It Pass

In `src/myproject/validator.py`:

<!-- recipe: tdd file src/myproject/validator.py -->
```python
"""Age validation module."""


def is_adult(age: int) -> bool:
    """Return True when age is 18 or older."""
    return age >= 18
```

### MUTATE - Find Gaps

<!-- recipe: tdd run -->
```bash
pytest --gremlins --gremlin-cache -x
```

The report now covers both modules, 7 gremlins in all. `add` is fully covered, and one gremlin survives in
`is_adult`:

<!-- recipe: tdd output -->
```text
======================= pytest-gremlins mutation report ========================

Zapped: 6 gremlins (86%)
Survived: 1 gremlins (14%)

Mutation score: 85.7%

Top surviving gremlins:
  /path/to/myproject/src/myproject/validator.py:6 boundary shift +/-1  (boundary)

Run with --gremlin-report=html for detailed report.
```

The survivor comes from the `boundary` operator. It shifts the constant `18` by one. When it shifts 18 up to 19, the
test for age 18 fails and the gremlin is zapped. When it shifts 18 down to 17, `18 >= 17` is still true, so the test
still passes. The `>=` to `>` gremlin is zapped already: `18 > 18` is false, so the age 18 test catches it.

!!! note
    The `boundary` operator is on by default. If you list operators in `pyproject.toml` and leave `boundary` out,
    you never see this survivor. That is why the configuration above lists it.

### RED Again - Test the Boundary

Add the test for the value just below the boundary to `tests/test_validator.py`:

<!-- recipe: tdd file tests/test_validator.py -->
```python
"""Tests for age validator."""

from myproject.validator import is_adult


def test_eighteen_is_adult() -> None:
    """Age 18 is an adult."""
    assert is_adult(18) is True


def test_seventeen_is_not_adult() -> None:
    """Age 17 is not an adult."""
    assert is_adult(17) is False
```

### MUTATE - Verify

<!-- recipe: tdd run -->
```bash
pytest --gremlins --gremlin-cache -x
```

<!-- recipe: tdd output -->
```text
======================= pytest-gremlins mutation report ========================

Zapped: 7 gremlins (100%)
Survived: 0 gremlins (0%)

Mutation score: 100.0%

Run with --gremlin-report=html for detailed report.
```

The boundary is now tested from both sides. Run the same command a second time and the cache answers every gremlin:

<!-- recipe: tdd output rerun -->
```text
Cache: 7 hits, 0 misses (100% hit rate)
```

## Quick Feedback Loop

### Using pytest-watcher

Install pytest-watcher for continuous testing. It replaces pytest-watch, which has had no release since 2018:

```bash
pip install pytest-watcher
```

Run in watch mode. The first argument is the path to watch; pytest-watcher passes the rest to pytest:

```bash
ptw . -x --tb=short
```

Now every time you save a file, tests run automatically.

### Periodic Mutation Checks

While pytest-watcher handles the RED-GREEN-REFACTOR cycle, periodically run mutation testing:

```bash
# In another terminal, or after completing a feature
tm
```

Or use a keyboard shortcut in your IDE to run the full TDD cycle:

```bash
tdd  # alias for: pytest -x && pytest --gremlins --gremlin-cache -x
```

## IDE Integration

### VS Code

Create `.vscode/tasks.json`:

```json
{
  "version": "2.0.0",
  "tasks": [
    {
      "label": "TDD: Run Tests",
      "type": "shell",
      "command": "pytest -x --tb=short",
      "group": "test",
      "problemMatcher": []
    },
    {
      "label": "TDD: Mutate",
      "type": "shell",
      "command": "pytest --gremlins --gremlin-cache -x",
      "group": "test",
      "problemMatcher": []
    },
    {
      "label": "TDD: Full Cycle",
      "type": "shell",
      "command": "pytest -x && pytest --gremlins --gremlin-cache -x",
      "group": "test",
      "problemMatcher": []
    }
  ]
}
```

Use `Cmd+Shift+B` (Mac) or `Ctrl+Shift+B` (Windows/Linux) to run tasks.

### PyCharm

Create run configurations:

1. **TDD: Tests** - `pytest -x --tb=short`
2. **TDD: Mutate** - `pytest --gremlins --gremlin-cache -x`
3. **TDD: Full** - Compound configuration running both

## Verification

1. Practice the cycle on a new feature:
   - Write failing test
   - Make it pass
   - Refactor
   - Run mutation testing
   - Strengthen tests if needed

2. Check that mutation scores stay high:

   <!-- recipe: tdd run -->
   ```bash
   pytest --gremlins --gremlin-report=console
   ```

3. Over time, mutation scores should improve or stay stable

## Troubleshooting

### Mutation testing is too slow for TDD

Use caching and operator subsets:

<!-- recipe: tdd run -->
```bash
# Fast check during development
pytest --gremlins --gremlin-cache --gremlin-operators=comparison -x

# Full check before committing
pytest --gremlins
```

### Too many surviving gremlins to address

Focus on one at a time:

```bash
# See detailed report
pytest --gremlins --gremlin-report=html

# Address the most critical (e.g., boundary conditions) first
```

Prioritize:

1. Boundary condition mutations (`>=` to `>`)
2. Return value mutations (returning wrong value)
3. Boolean mutations (logic errors)
4. Arithmetic mutations (calculation errors)

### Some gremlins are false positives

Not all surviving gremlins indicate test gaps. Some mutations are equivalent (produce the same
behavior). Use pragmatic judgment:

```python
# This gremlin might survive: x = x + 0  →  x = x - 0
# Both produce the same result - not a real test gap
```

Mark intentional exclusions with the pardon pragma:

```python
def calculate_discount(price):
    return price * 0  # gremlin: pardon[equivalent] always zero by design
```

Valid reason codes are `equivalent`, `untestable`, and `out_of_scope`.

## Best Practices

1. **Run mutation testing after each feature, not each commit**
   - TDD cycle: seconds
   - Mutation check: tens of seconds to minutes

2. **Start with high-value mutations**
   - Comparison operators catch boundary bugs
   - Boolean operators catch logic errors

3. **Don't chase 100% mutation score**
   - Some equivalent mutations are unavoidable
   - Pick a target that fits your project and check it in CI, as the [CI recipe](ci-integration.md) does

4. **Use mutation testing to learn**
   - Surviving gremlins teach you about edge cases
   - Over time, you'll write stronger tests naturally

5. **Integrate with code review**
   - Share mutation reports in PRs
   - Discuss surviving gremlins with teammates
