# pytest Plugin Compatibility

Configure pytest-gremlins to work alongside other popular pytest plugins.

## Goal

Integrate pytest-gremlins with pytest-cov, pytest-xdist, and other plugins without conflicts.

## Prerequisites

- pytest-gremlins installed
- One or more additional pytest plugins
- Understanding of each plugin's purpose

## pytest-cov Integration

### Goal

Run coverage collection and mutation testing together, or separately, without conflicts.

### Configuration

Create `pyproject.toml`:

<!-- recipe: pytest-cov file pyproject.toml -->
```toml
[project]
name = "myproject"
version = "1.0.0"

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-cov>=4.1.0",
    "pytest-gremlins>=1.12",
]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"

# Coverage configuration
[tool.coverage.run]
source = ["src"]
branch = true
parallel = true

[tool.coverage.report]
exclude_lines = [
    "pragma: no cover",
    "if TYPE_CHECKING:",
    "raise NotImplementedError",
]
fail_under = 80

# Gremlins configuration
[tool.pytest-gremlins]
paths = ["src"]
```

### Running Both Tools

pytest-cov and `--gremlins` work in the same run. You do not need `--no-cov`.

#### Option 1: Run separately

<!-- recipe: pytest-cov run -->
```bash
# Run coverage first
pytest tests/ --cov=src --cov-report=html --cov-report=term

# Run mutation testing second
pytest --gremlins --gremlin-report=html
```

Separate runs keep the mutation run free of coverage measurement, which makes it faster. They also let CI run
the two jobs in parallel, as the workflow below does.

#### Option 2: Run together

<!-- recipe: pytest-cov run -->
```bash
pytest --gremlins --cov=src --cov-report=term
```

This prints the coverage table, then the mutation report. The table is built from the data of the pre-scan, which
pytest-gremlins reloads into pytest-cov before reporting. pytest-gremlins does not use your `--cov` run to pick tests:
it runs its own coverage pre-scan in a subprocess and strips the `--cov*` options from that subprocess and from the
gremlin runs. The run takes longer than gremlins alone, because the main pass also measures coverage. See
[Using pytest-cov with gremlins](../guide/troubleshooting.md#using-pytest-cov-with-gremlins)
for details.

### CI Workflow

Create `.github/workflows/quality.yml`:

```yaml
name: Code Quality

on:
  push:
    branches: [main]
  pull_request:
    branches: [main]

jobs:
  coverage:
    name: Coverage
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install dependencies
        run: pip install -e ".[dev]"

      - name: Run tests with coverage
        run: pytest tests/ --cov=src --cov-report=xml --cov-report=term

      - name: Upload coverage
        uses: codecov/codecov-action@v4
        with:
          files: coverage.xml

  mutation:
    name: Mutation Testing
    runs-on: ubuntu-latest
    needs: coverage  # Run after coverage passes
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install dependencies
        run: pip install -e ".[dev]"

      - name: Run mutation testing
        run: pytest --gremlins --gremlin-report=html

      - name: Upload mutation report
        uses: actions/upload-artifact@v4
        with:
          name: mutation-report
          path: coverage/gremlins/
```

### Verification

1. Run coverage and verify report:

   <!-- recipe: pytest-cov run -->
   ```bash
   pytest tests/ --cov=src --cov-report=html
   ```

   ```bash
   open htmlcov/index.html
   ```

2. Run mutation testing:

   <!-- recipe: pytest-cov run -->
   ```bash
   pytest --gremlins --gremlin-report=html
   ```

   ```bash
   open coverage/gremlins/index.html
   ```

3. Both should complete without errors

### Troubleshooting

#### Coverage reports are empty when running with gremlins

pytest-cov and pytest-gremlins work in the same run, so an empty report points to a coverage setup problem
such as the `source` path below. If the numbers look wrong only in runs with `--gremlins`, check
[Using pytest-cov with gremlins](../guide/troubleshooting.md#using-pytest-cov-with-gremlins) and open an issue.
To rule gremlins out, run the two separately:

<!-- recipe: pytest-cov run -->
```bash
# Coverage only
pytest tests/ --cov=src

# Gremlins only
pytest --gremlins
```

#### CoverageWarning: No data was collected

Ensure source paths match:

```toml
[tool.coverage.run]
source = ["src"]  # Must match your package location

[tool.pytest-gremlins]
paths = ["src"]   # Same path
```

---

## pytest-xdist Integration

### Goal

Use `-n` from pytest-xdist to control parallel mutation testing.

### How It Works

pytest-gremlins reads xdist's `-n` flag and uses it as the worker count for its
mutation subprocess pool. Pass `-n auto` to use all CPU cores, or `-n 4` for
an explicit count.

### Configuration

<!-- recipe: pytest-xdist file pyproject.toml -->
```toml
[project]
name = "myproject"
version = "1.0.0"

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-xdist>=3.5.0",
    "pytest-gremlins>=1.12",
]

[tool.pytest.ini_options]
testpaths = ["tests"]
addopts = "-ra --strict-markers"

[tool.pytest-gremlins]
paths = ["src"]
```

### Running Tests

**Mutation testing with automatic worker count:**

<!-- recipe: pytest-xdist run -->
```bash
pytest --gremlins -n auto
```

**Mutation testing with explicit worker count:**

<!-- recipe: pytest-xdist run -->
```bash
pytest --gremlins -n 4
```

**In CI:**

```yaml
jobs:
  mutation:
    steps:
      - name: Run mutation testing
        run: pytest --gremlins -n auto --gremlin-cache --gremlin-report=html
```

### Verification

<!-- recipe: pytest-xdist run -->
```bash
pytest --gremlins -n 4 -v
```

The output includes this line:

<!-- recipe: pytest-xdist output -->
```text
Starting parallel execution with 4 workers
```

### Troubleshooting

#### Worker processes crash

Reduce the worker count:

<!-- recipe: pytest-xdist run -->
```bash
pytest --gremlins -n 2
```

---

## pytest-bdd Integration

### Goal

Run mutation testing alongside BDD-style tests written with pytest-bdd.

### Configuration

<!-- recipe: pytest-bdd file pyproject.toml -->
```toml
[project]
name = "myproject"
version = "1.0.0"

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-bdd>=7.0.0",
    "pytest-gremlins>=1.12",
]

[tool.pytest.ini_options]
testpaths = ["tests"]
bdd_features_base_dir = "tests/features"

[tool.pytest-gremlins]
paths = ["src"]
```

`paths = ["src"]` already keeps the step definitions out of mutation, because they live under `tests/`.

### Project Structure

```text
myproject/
├── src/
│   └── myapp/
│       └── calculator.py
├── tests/
│   ├── features/
│   │   └── calculator.feature
│   ├── steps/
│   │   └── test_calculator_steps.py
│   └── conftest.py
└── pyproject.toml
```

### Example Feature

Create `tests/features/calculator.feature`:

<!-- recipe: pytest-bdd file tests/features/calculator.feature -->
```gherkin
Feature: Calculator
    As a user
    I want to perform calculations
    So that I get accurate results

    Scenario: Add two numbers
        Given I have a calculator
        When I add 2 and 3
        Then the result is 5

    Scenario: Subtract two numbers
        Given I have a calculator
        When I subtract 3 from 10
        Then the result is 7

    Scenario: Divide by zero
        Given I have a calculator
        When I divide 10 by 0
        Then I get a division error
```

### Example Steps

Create `tests/steps/test_calculator_steps.py`:

<!-- recipe: pytest-bdd file tests/steps/test_calculator_steps.py -->
```python
"""Step definitions for calculator feature."""

import pytest
from pytest_bdd import scenarios, given, when, then, parsers

from myapp.calculator import Calculator


scenarios('../features/calculator.feature')


@pytest.fixture
def calculator():
    """Create a calculator instance."""
    return Calculator()


@pytest.fixture
def result():
    """Container for calculation result."""
    return {'value': None, 'error': None}


@given('I have a calculator')
def have_calculator(calculator):
    """Calculator is available."""
    assert calculator is not None


@when(parsers.parse('I add {a:d} and {b:d}'))
def add_numbers(calculator, result, a, b):
    """Add two numbers."""
    result['value'] = calculator.add(a, b)


@when(parsers.parse('I subtract {b:d} from {a:d}'))
def subtract_numbers(calculator, result, a, b):
    """Subtract b from a."""
    result['value'] = calculator.subtract(a, b)


@when(parsers.parse('I divide {a:d} by {b:d}'))
def divide_numbers(calculator, result, a, b):
    """Divide a by b."""
    try:
        result['value'] = calculator.divide(a, b)
    except ZeroDivisionError as e:
        result['error'] = e


@then(parsers.parse('the result is {expected:d}'))
def check_result(result, expected):
    """Verify the calculation result."""
    assert result['value'] == expected


@then('I get a division error')
def check_division_error(result):
    """Verify division error occurred."""
    assert result['error'] is not None
    assert isinstance(result['error'], ZeroDivisionError)
```

### Verification

1. Run BDD tests:

   <!-- recipe: pytest-bdd run -->
   ```bash
   pytest tests/ -v
   ```

2. Run mutation testing:

   <!-- recipe: pytest-bdd run -->
   ```bash
   pytest --gremlins
   ```

### Troubleshooting

#### Step definitions are being mutated

pytest-gremlins mutates only the directories in `paths`. If step definitions show up in the report, your `paths`
includes the test tree (for example `paths = ["."]`). Narrow `paths` to the source directory, or exclude the steps:

```toml
[tool.pytest-gremlins]
exclude = [
    "**/steps/*",
    "**/step_defs/*",
]
```

#### Editing a feature file does not change the mutation results

Feature files are not Python code, so pytest-gremlins does not mutate them. It mutates only the files under
`paths`. The scenarios still decide which gremlins get zapped, because they are your tests.

---

## pytest-mock Integration

### Goal

Use pytest-mock alongside pytest-gremlins for mocking external dependencies.

### Configuration

<!-- recipe: pytest-mock file pyproject.toml -->
```toml
[project]
name = "myproject"
version = "1.0.0"

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-mock>=3.12.0",
    "pytest-gremlins>=1.12",
]

[tool.pytest-gremlins]
paths = ["src"]
```

### Example Tests with Mocking

Create `tests/test_email.py`:

<!-- recipe: pytest-mock file tests/test_email.py -->
```python
"""Tests using pytest-mock alongside mutation testing."""

import pytest


class TestEmailService:
    """Tests for email service with mocked SMTP."""

    def test_send_email_calls_smtp(self, mocker):
        """Email service calls SMTP client."""
        mock_smtp = mocker.patch('myapp.email.SMTPClient')

        from myapp.email import EmailService
        service = EmailService()

        service.send('test@example.com', 'Subject', 'Body')

        mock_smtp.return_value.send.assert_called_once()

    def test_send_email_includes_recipient(self, mocker):
        """SMTP receives correct recipient."""
        mock_smtp = mocker.patch('myapp.email.SMTPClient')

        from myapp.email import EmailService
        service = EmailService()

        service.send('user@example.com', 'Hello', 'World')

        call_args = mock_smtp.return_value.send.call_args
        assert 'user@example.com' in str(call_args)

    def test_send_email_handles_smtp_error(self, mocker):
        """SMTP errors are handled gracefully."""
        mock_smtp = mocker.patch('myapp.email.SMTPClient')
        mock_smtp.return_value.send.side_effect = ConnectionError('SMTP down')

        from myapp.email import EmailService
        service = EmailService()

        result = service.send('test@example.com', 'Subject', 'Body')

        assert result is False
```

### Verification

1. Tests with mocks pass:

   <!-- recipe: pytest-mock run -->
   ```bash
   pytest tests/ -v
   ```

2. Mutation testing runs correctly:

   <!-- recipe: pytest-mock run -->
   ```bash
   pytest --gremlins
   ```

### Troubleshooting

#### Mocked code is being mutated

pytest-gremlins mutates only the files under `paths`, not your tests or the mock objects. But a mock can hide
source code from your tests: if a test patches out a function, the real function body never runs, so its gremlins
survive. Test that code with a test that does not patch it.

#### Mutations in mock setup code

If you have mock factories in `src/`, exclude them:

```toml
[tool.pytest-gremlins]
exclude = [
    "**/testing/*",
    "**/mocks/*",
]
```

---

## pytest-asyncio Integration

### Goal

Run mutation testing on async code with pytest-asyncio.

### Configuration

<!-- recipe: pytest-asyncio file pyproject.toml -->
```toml
[project]
name = "myproject"
version = "1.0.0"

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-asyncio>=0.23.0",
    "pytest-gremlins>=1.12",
]

[tool.pytest.ini_options]
asyncio_mode = "auto"

[tool.pytest-gremlins]
paths = ["src"]
```

### Example Async Tests

Create `tests/test_async_service.py`:

<!-- recipe: pytest-asyncio file tests/test_async_service.py -->
```python
"""Tests for async code with mutation testing."""

import pytest


class TestAsyncService:
    """Tests for async service."""

    async def test_fetch_data_returns_result(self):
        """Async fetch returns data."""
        from myapp.async_service import fetch_data

        result = await fetch_data('resource-id')

        assert result is not None
        assert 'data' in result

    async def test_fetch_data_with_invalid_id_raises(self):
        """Invalid ID raises ValueError."""
        from myapp.async_service import fetch_data

        with pytest.raises(ValueError, match='Invalid resource ID'):
            await fetch_data('')

    async def test_batch_fetch_returns_all_results(self):
        """Batch fetch returns result for each ID."""
        from myapp.async_service import batch_fetch

        results = await batch_fetch(['a', 'b', 'c'])

        assert len(results) == 3
```

### Verification

1. Async tests pass:

   <!-- recipe: pytest-asyncio run -->
   ```bash
   pytest tests/ -v
   ```

2. Mutation testing works with async code:

   <!-- recipe: pytest-asyncio run -->
   ```bash
   pytest --gremlins
   ```

### Troubleshooting

#### RuntimeError: Event loop is closed

Use `asyncio_mode = "auto"` in pytest config:

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
```

#### Async fixtures not working

Ensure fixtures are marked as async:

```python
@pytest.fixture
async def async_client():
    async with AsyncClient() as client:
        yield client
```

---

## Multiple Plugins Together

### Complete Configuration

<!-- Not a recipe: no fixture project installs all four plugins at once. The per-plugin recipes above run each
     plugin's own configuration. -->
```toml
[project]
name = "myproject"
version = "1.0.0"

[project.optional-dependencies]
dev = [
    "pytest>=7.0.0",
    "pytest-cov>=4.1.0",
    "pytest-xdist>=3.5.0",
    "pytest-asyncio>=0.23.0",
    "pytest-mock>=3.12.0",
    "pytest-gremlins>=1.12",
]

[tool.pytest.ini_options]
testpaths = ["tests"]
asyncio_mode = "auto"
addopts = "-ra --strict-markers"

[tool.coverage.run]
source = ["src"]
branch = true

[tool.coverage.report]
fail_under = 80

[tool.pytest-gremlins]
paths = ["src"]
```

### CI Workflow with All Plugins

```yaml
name: Full Quality Pipeline

jobs:
  test:
    name: Tests with Coverage
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - run: pip install -e ".[dev]"

      # Parallel tests with coverage
      - run: pytest tests/ -n auto --cov=src --cov-report=xml

      - uses: codecov/codecov-action@v4
        with:
          files: coverage.xml

  mutation:
    name: Mutation Testing
    runs-on: ubuntu-latest
    needs: test
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - run: pip install -e ".[dev]"

      # Mutation testing with the plugin's own parallelism.
      # `pytest --gremlins -n 4` (pytest-xdist) sets the same worker count.
      - run: pytest --gremlins --gremlin-parallel --gremlin-workers=4 --gremlin-report=html

      - uses: actions/upload-artifact@v4
        with:
          name: mutation-report
          path: coverage/gremlins/
```
