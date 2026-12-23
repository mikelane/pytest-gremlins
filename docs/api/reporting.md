# Reporting Module

The reporting module provides data structures and reporters for presenting mutation testing results
in various formats: console, HTML, and JSON.

## Overview

After mutation testing completes, results need to be presented clearly:

- **Console**: Quick summary during development
- **HTML**: Detailed visual report for review
- **JSON**: Machine-readable for CI integration

## Module Exports

```python
from pytest_gremlins.reporting import (
    GremlinResult,       # Individual mutation test result
    GremlinResultStatus, # Status enum (ZAPPED, SURVIVED, PARDONED, etc.)
    MutationScore,       # Aggregated statistics
    ConsoleReporter,     # Terminal output
    HtmlReporter,        # HTML file output
    JsonReporter,        # JSON file output
    SonarQubeExporter,   # SonarQube generic issue format
    StrykerExporter,     # Stryker Dashboard compatible format
)
```

---

## GremlinResult

Represents the outcome of testing a single gremlin (mutation).

::: pytest_gremlins.reporting.results.GremlinResult
    options:
      show_root_heading: true
      show_source: true

### GremlinResult Attributes

| Attribute | Type | Description |
|-----------|------|-------------|
| `gremlin` | `Gremlin` | The tested gremlin |
| `status` | `GremlinResultStatus` | Test outcome |
| `killing_test` | `str \| None` | Node id of the first test that failed, `'unknown'` when none was recorded |
| `execution_time_ms` | `float \| None` | Execution time |
| `error_output` | `str` | Captured stderr or exception message when the status is `ERROR` (default `''`) |
| `selected_tests` | `list[str]` | Test ids the run selected for this gremlin (default empty) |
| `failure_phase` | `str \| None` | Phase of the killing failure: `setup`, `call`, `teardown` or `collection`; `None` when not recorded. Not written to the JSON report |

### GremlinResult Properties

| Property | Type | Description |
|----------|------|-------------|
| `is_zapped` | `bool` | `True` if caught by tests |
| `is_survived` | `bool` | `True` if escaped tests |

### Usage Example

```python
from pytest_gremlins.instrumentation import transform_source
from pytest_gremlins.reporting import GremlinResult, GremlinResultStatus

# Get a gremlin to report on
gremlins, _ = transform_source('ok = age >= 18\n', 'age.py')

# Create a result
result = GremlinResult(
    gremlin=gremlins[0],
    status=GremlinResultStatus.ZAPPED,
    killing_test='test_boundary_check',
    execution_time_ms=45.2,
)

if result.is_zapped:
    print(f'Caught by {result.killing_test}')
elif result.is_survived:
    print(f'TEST GAP: {result.gremlin.description}')
```

---

## GremlinResultStatus

Enum of possible mutation test outcomes.

::: pytest_gremlins.reporting.results.GremlinResultStatus
    options:
      show_root_heading: true
      show_source: true

### Status Values

| Value | Meaning | Good/Bad |
|-------|---------|----------|
| `ZAPPED` | Test caught the mutation | Good - tests working |
| `SURVIVED` | Mutation not caught | Bad - test gap found |
| `TIMEOUT` | Test execution timed out, and the same tests finish within half the timeout without the mutant | Good - the mutant hung the tests (for example an infinite loop) |
| `ERROR` | Error during execution, or a timeout whose unmutated tests do not finish within half the timeout | Neutral - investigate |
| `PARDONED` | Explicitly suppressed via pragma | Neutral - excluded from scoring |

### Usage Example

```python
from pytest_gremlins.reporting import GremlinResultStatus

status = GremlinResultStatus.ZAPPED
print(status.value)  # 'zapped'

# Compare statuses
if result.status == GremlinResultStatus.SURVIVED:
    print('Test gap found!')
```

---

## MutationScore

Aggregated mutation testing statistics.

::: pytest_gremlins.reporting.score.MutationScore
    options:
      show_root_heading: true
      show_source: true

### MutationScore Attributes

| Attribute | Type | Description |
|-----------|------|-------------|
| `total` | `int` | Total gremlins tested |
| `zapped` | `int` | Gremlins caught by tests |
| `survived` | `int` | Gremlins that escaped |
| `timeout` | `int` | Gremlins that timed out |
| `error` | `int` | Gremlins with errors |
| `pardoned` | `int` | Gremlins explicitly pardoned (excluded from scoring) |
| `results` | `tuple[GremlinResult, ...]` | All results |
| `eligible` | `int` | Gremlins that count toward the score: every one except the pardoned |
| `evaluated` | `int` | Gremlins that reached a verdict: zapped, survived or confirmed timeout (errors have none) |
| `completeness` | `float \| None` | Percentage of eligible gremlins that reached a verdict, or `None` when none were eligible |
| `evaluated_score` | `float \| None` | Score among gremlins that reached a verdict, or `None` when none did; shown next to `percentage`, never in its place |
| `evaluation_status` | `EvaluationStatus` | Classification of the run (see below) |
| `reported_score` | `float \| None` | The score the reports show: `percentage`, or `None` when no gremlin was eligible or none reached a verdict |
| `mutant_timeout` | `int \| None` | Per-gremlin timeout in seconds the run used, named in the timeout warning (default `None`) |
| `mutant_attempt_timeout` | `int \| None` | The configured limit before rerun scaling (default `None`) |

`eligible`, `evaluated`, `completeness`, `evaluated_score`, `evaluation_status` and `reported_score` are properties
computed from the counts above. See [Evaluation completeness](../guide/reports.md#evaluation-completeness) for how to
read them.

### EvaluationStatus

`EvaluationStatus` is a `StrEnum` that says how much of the eligible gremlins reached a verdict:

| Value | Meaning |
|-------|---------|
| `no_eligible_gremlins` | Nothing was eligible (no gremlins, or all pardoned) |
| `failed` | Gremlins were eligible, but none reached a verdict |
| `partial` | Some, but not all, eligible gremlins reached a verdict |
| `complete` | Every eligible gremlin reached a verdict |

### MutationScore Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `from_results(results)` | `MutationScore` | Create from result list |
| `by_file()` | `dict[str, MutationScore]` | Breakdown by file |
| `top_survivors(limit)` | `list[GremlinResult]` | Top N survivors (default `limit=10`) |
| `top_errors(limit)` | `list[GremlinResult]` | Top N errored gremlins (default `limit=5`) |
| `meets_completeness(minimum)` | `bool \| None` | Whether `completeness` reaches `minimum`, or `None` when nothing was eligible |

`percentage` is a property, not a method: read `score.percentage`.

### Score Calculation

The mutation score represents test effectiveness:

```text
score = (zapped + timeout) / (total - pardoned) * 100
```

A timeout counts as "caught" only when it is confirmed:

1. In parallel and batch mode, pytest-gremlins first re-runs the timed-out gremlin alone with the mutant
   active, since the timeout may be contention with other workers. If that run finishes, it is scored
   normally.
2. If the gremlin times out alone, pytest-gremlins reruns its tests without the mutant under the same
   timeout, once per distinct selection of tests.
3. If those tests finish within half the timeout, the mutant is what hung them, and the timeout is a kill.
   If they take longer, or time out, the timeout says nothing reliable about the mutant, so the gremlin is
   reported as `ERROR`, which stays in the denominator.

A timeout that is too short can therefore only lower the score, never raise it.

`MutationScore.downgraded_timeouts` counts those gremlins, and `MutationScore.timeout_warning` holds the
one-line explanation (or `None`).

### Usage Example

```python
from pytest_gremlins.reporting import MutationScore

# Create score from results
score = MutationScore.from_results(results)

print(f'Mutation Score: {score.percentage:.1f}%')
print(f'Total: {score.total}')
print(f'Zapped: {score.zapped}')
print(f'Survived: {score.survived}')

# Breakdown by file
by_file = score.by_file()
for file_path, file_score in by_file.items():
    print(f'{file_path}: {file_score.percentage:.1f}%')

# Show top surviving gremlins
print('\nTop survivors:')
for result in score.top_survivors(limit=5):
    g = result.gremlin
    print(f'  {g.file_path}:{g.line_number} - {g.description}')
```

---

## Reporters

### ConsoleReporter

Writes human-readable output to the terminal.

::: pytest_gremlins.reporting.console.ConsoleReporter
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - write_report

### Console Output Format

This is the section from a real run with `--gremlin-report=json`. Paths are absolute, and the sample shortens the
project path to `/home/you/proj`:

```text
======================= pytest-gremlins mutation report ========================
Zapped: 5 gremlins (62%)
Survived: 3 gremlins (38%)
Mutation score: 62.5%
Top surviving gremlins:
  /home/you/proj/src/shop/pricing.py:2 >= to >              (comparison)
  /home/you/proj/src/shop/pricing.py:2 boundary shift +/-1  (boundary)
  /home/you/proj/src/shop/pricing.py:2 boundary shift +/-1  (boundary)
Run with --gremlin-report=html for detailed report.
```

The last line appears only when HTML is not already one of the selected formats.

### Usage Example

```python
from pytest_gremlins.reporting import ConsoleReporter, MutationScore

reporter = ConsoleReporter()
score = MutationScore.from_results(results)
reporter.write_report(score)

# Write to file instead of stdout
with open('report.txt', 'w') as f:
    reporter = ConsoleReporter(output=f)
    reporter.write_report(score)
```

---

### HtmlReporter

Generates standalone HTML reports with embedded CSS.

::: pytest_gremlins.reporting.html.HtmlReporter
    options:
      show_root_heading: true
      show_source: true
      members:
        - to_html
        - write_report

### HTML Report Features

- **Summary cards**: Total, zapped, survived, score percentage
- **Results table**: All gremlins with status, file, line, operator
- **Color coding**: Green for zapped, red for survived
- **Responsive design**: Works on desktop and mobile
- **Self-contained**: No external dependencies

### HtmlReporter Example

```python
from pathlib import Path
from pytest_gremlins.reporting import HtmlReporter, MutationScore

reporter = HtmlReporter()
score = MutationScore.from_results(results)

# Write to file
reporter.write_report(score, Path('mutation_report.html'))

# Or get HTML string
html = reporter.to_html(score)
```

### HTML Structure

```html
<!DOCTYPE html>
<html lang="en">
<head>
    <title>pytest-gremlins Mutation Report</title>
    <style>/* Embedded CSS */</style>
</head>
<body>
    <div class="container">
        <h1>pytest-gremlins Mutation Report</h1>
        <div class="summary">
            <!-- Summary cards -->
        </div>
        <table>
            <!-- Results table -->
        </table>
    </div>
</body>
</html>
```

---

### JsonReporter

Produces machine-readable JSON for CI integration.

::: pytest_gremlins.reporting.json_reporter.JsonReporter
    options:
      show_root_heading: true
      show_source: true
      members:
        - to_json
        - write_report

### JSON Schema

This is a real report from `pytest --gremlins --gremlin-report=json`, trimmed to two results and with the
project path shortened to `/home/you/proj`:

```json
{
    "schema_version": 1,
    "summary": {
        "total": 8,
        "zapped": 5,
        "survived": 3,
        "timeout": 0,
        "error": 0,
        "pardoned": 0,
        "percentage": 62.5,
        "eligible": 8,
        "evaluated": 8,
        "completeness": 100.0,
        "evaluated_score": 62.5,
        "evaluation_status": "complete"
    },
    "files": {
        "/home/you/proj/src/shop/pricing.py": {
            "total": 8,
            "zapped": 5,
            "survived": 3,
            "timeout": 0,
            "error": 0,
            "pardoned": 0,
            "percentage": 62.5,
            "eligible": 8,
            "evaluated": 8,
            "completeness": 100.0,
            "evaluated_score": 62.5,
            "evaluation_status": "complete"
        }
    },
    "results": [
        {
            "gremlin_id": "pricing_1a63_g001",
            "file_path": "/home/you/proj/src/shop/pricing.py",
            "line_number": 2,
            "status": "survived",
            "operator": "comparison",
            "description": ">= to >",
            "execution_time_ms": 607.2432920336723,
            "selected_tests": [
                "tests/test_pricing.py::test_member_discount",
                "tests/test_pricing.py::test_non_member"
            ]
        },
        {
            "gremlin_id": "pricing_1a63_g002",
            "file_path": "/home/you/proj/src/shop/pricing.py",
            "line_number": 2,
            "status": "zapped",
            "operator": "comparison",
            "description": ">= to <",
            "killing_test": "tests/test_pricing.py::test_member_discount",
            "execution_time_ms": 634.5092079136521,
            "selected_tests": [
                "tests/test_pricing.py::test_member_discount",
                "tests/test_pricing.py::test_non_member"
            ]
        }
    ]
}
```

Top-level keys:

| Key | Description |
|-----|-------------|
| `schema_version` | Integer version of this layout (currently `1`) |
| `summary` | Totals and score for the whole run |
| `files` | The same counts per file, keyed by the absolute path of the file |
| `results` | One entry per gremlin |
| `timeout_warning` | Optional. Present only when a timeout was downgraded to an error: `downgraded` (count), `mutant_timeout` (seconds, may be `null`) and `message` |
| `skipped_files` | Optional. Present only when a file could not be instrumented: a map of file path to the reason it was skipped |

Each entry in `results` has `gremlin_id` (`<file stem>_<4 hex chars>_g<NNN>`), an absolute `file_path`, `line_number`,
`status`, `operator` and `description`. It adds `killing_test` for a zapped gremlin (the node id of the first test that
failed, or `"unknown"` when the run recorded none), `execution_time_ms` when the run measured it, and `selected_tests`,
the tests the run chose for that gremlin. A `JsonReporter` you build from your own results has no `selected_tests` or
`execution_time_ms` unless the results carry them.

When errors leave gremlins without a verdict, `completeness` drops below 100 and `evaluation_status` becomes
`partial` or `failed`; `completeness` and `evaluated_score` are `null` when nothing was eligible or evaluated. See
[Evaluation completeness](../guide/reports.md#evaluation-completeness).

### JsonReporter Example

```python
import json
import sys
from pathlib import Path

from pytest_gremlins.instrumentation import transform_source
from pytest_gremlins.reporting import GremlinResult, GremlinResultStatus, JsonReporter, MutationScore

# Build two results by hand; a real run gets them from the plugin
source = 'def discount(total, is_member):\n    return total >= 100\n'
gremlins, _ = transform_source(source, 'pricing.py')
results = [
    GremlinResult(gremlin=gremlins[0], status=GremlinResultStatus.SURVIVED),
    GremlinResult(gremlin=gremlins[1], status=GremlinResultStatus.ZAPPED, killing_test='test_member_discount'),
]
score = MutationScore.from_results(results)

reporter = JsonReporter()

# Write to file
reporter.write_report(score, Path('mutation_report.json'))

# Or get a JSON string
data = json.loads(reporter.to_json(score))
print(data['summary']['percentage'])

# CI integration example
if data['summary']['percentage'] < 80:
    print('FAIL: Mutation score below 80%')
    sys.exit(1)
```

Output (the script exits with status 1):

```text
50.0
FAIL: Mutation score below 80%
```

The four hex characters in each gremlin id depend on the file path you pass to `transform_source`.

### SonarQubeExporter

Converts a `MutationScore` to SonarQube generic issue JSON. Surviving gremlins become issues, and so do errored
gremlins that captured output.

::: pytest_gremlins.reporting.sonarqube_export.SonarQubeExporter
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - to_json

### StrykerExporter

Converts a `MutationScore` to the Stryker mutation-testing report schema, which Stryker Dashboard accepts.

::: pytest_gremlins.reporting.stryker_export.StrykerExporter
    options:
      show_root_heading: true
      show_source: true
      members:
        - "__init__"
        - to_json

Both exporters are library classes: you call `to_json(score)` yourself. See
[Stryker Dashboard Export](../guide/reports.md#stryker-dashboard-export) and
[SonarQube Export](../guide/reports.md#sonarqube-export) for how to produce and use the files.

---

## CLI Integration

Choose report format via command line:

```bash
# Console output (default)
pytest --gremlins

# HTML report
pytest --gremlins --gremlin-report=html

# JSON report
pytest --gremlins --gremlin-report=json

# Stryker Dashboard report
pytest --gremlins --gremlin-report=stryker

# SonarQube external issues report
pytest --gremlins --gremlin-report=sonarqube

# All formats
pytest --gremlins --gremlin-report=console,html,json,stryker,sonarqube
```

### Output Locations

| Format | Default Location |
|--------|------------------|
| Console | stdout |
| HTML | `coverage/gremlins/index.html` (customizable via `--gremlins-html-dir`) |
| JSON | `coverage/gremlins/gremlins.json` |
| Stryker | `coverage/gremlins/stryker-mutation-report.json` |
| SonarQube | `coverage/gremlins/sonarqube-issues.json` |

---

## Interpreting Results

### Good Score (>80%)

Your tests effectively catch most mutations. Focus on:

- Reviewing surviving gremlins
- Adding tests for uncovered edge cases
- Monitoring for regression

### Moderate Score (50-80%)

Tests catch many mutations but gaps exist. Actions:

- Review `top_survivors()` for patterns
- Check boundary conditions
- Add negative test cases
- Verify return value assertions

### Low Score (<50%)

Significant test gaps. Consider:

- Are tests actually running?
- Do assertions check the right things?
- Is code coverage actually high?
- Focus on the "survived" gremlins

### Common Survivor Patterns

| Pattern | Likely Cause | Fix |
|---------|--------------|-----|
| Boundary mutations | Missing edge case tests | Add tests for `n-1`, `n+1` |
| Return value mutations | Not asserting return values | Add explicit assertions |
| Boolean mutations | Not testing both branches | Add inverse condition test |
| Arithmetic mutations | Not verifying calculations | Add calculation validation |
