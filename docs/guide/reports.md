# Reports

pytest-gremlins generates reports in multiple formats to help you understand mutation testing
results and take action on surviving gremlins.

## Report Formats Overview

| Format | Use Case | Output |
|--------|----------|--------|
| `console` | Quick feedback, local development | Terminal output |
| `html` | Detailed analysis, code review | `coverage/gremlins/index.html` |
| `json` | CI integration, custom tooling | `coverage/gremlins/gremlins.json` |
| `stryker` | Stryker Dashboard, mutation-testing-elements | `coverage/gremlins/mutation-report.json` |
| `sonarqube` | SonarQube external issues | `coverage/gremlins/sonarqube-issues.json` |

## Console Report (Default)

The console report provides a quick summary directly in your terminal.

### Enabling Console Report

Console is the default format:

```bash
pytest --gremlins
```

Or explicitly:

```bash
pytest --gremlins --gremlin-report=console
```

### Example Output

The layout below is the plugin's; the counts and paths are illustrative. File paths are printed
as the plugin resolved them, which is usually absolute. Up to ten survivors are listed.

```text
======================= pytest-gremlins mutation report ========================

Zapped: 142 gremlins (93%)
Survived: 3 gremlins (2%)
Timeout: 5 gremlins (3%)
Error: 2 gremlins (1%)

Warning: incomplete run: 2 of 152 gremlins errored and have no verdict.
Mutation score: 96.7% (conservative: errored gremlins count as not killed)
Score among evaluated gremlins: 98.0%
Completeness: 150 / 152 gremlins (98%)

Top surviving gremlins:
  /home/you/project/src/auth.py:42 > to >=              (comparison)
  /home/you/project/src/utils.py:17 + to -               (arithmetic)
  /home/you/project/src/api.py:88 return value to None (return)

Top errored gremlins:
  /home/you/project/src/db.py:12           ImportError: cannot import name 'connect'
... and 1 more errored gremlin not listed.
Full error output: run with --gremlin-report=json (error_output field) or --gremlin-report=html.

Run with --gremlin-report=html for detailed report.
=======================================  =======================================
```

Timeout, Error, and Pardoned lines only appear when their count is greater than zero. The
`Run with --gremlin-report=html` hint is left out when `html` is one of the report formats.

The percentages on these lines are shares of all gremlins (`zapped / total` for the Zapped
line). They are not the mutation score, which counts timeouts as kills and leaves pardoned
gremlins out: `(zapped + timeout) / (total - pardoned)`. In this example the mutation score is
(142 + 5) / 152 = 96.7%, not 93%. The JSON report's `summary.percentage` holds the mutation
score; see [Understanding Mutation Score](#understanding-mutation-score).

### Console Output Sections

**Summary Section:**

| Field | Description |
|-------|-------------|
| Zapped | Number of gremlins caught by tests, and their share of all gremlins (not the mutation score) |
| Survived | Number and percentage of gremlins that escaped tests |
| Timeout | Number and percentage of gremlins that caused test timeouts and whose tests finish in time without the mutant (shown when > 0); these count as kills |
| Error | Number and percentage of gremlins that caused errors, including timeouts whose unmutated tests do not finish within half the timeout (shown when > 0) |
| Warning | One line giving how many timeouts were counted as errors because the unmutated tests did not finish within half the timeout, and what to do about it (shown when > 0) |
| Pardoned | Number of gremlins pardoned via inline pragma, excluded from score (shown when > 0) |

**Top Surviving Gremlins:**

Shows the most important surviving gremlins to fix. Each line contains:

- **Location** - File path and line number
- **Mutation** - What changed (e.g., `> to >=`)
- **Operator** - Which operator created this gremlin, in parentheses

**Run Status and Mutation Score:**

After the counts, the summary states how much of the run reached a verdict. A gremlin reaches a verdict when
it is zapped, survives or times out (confirmed); errored gremlins have none, and pardoned gremlins are not
eligible. The same numbers are in the JSON report's `summary` (`percentage`, `evaluated_score`,
`completeness`, `evaluation_status`), and the terminal and JSON figures agree.
Percentages printed in the console are rounded down, never to the nearest value: to one decimal place for the
scores and to a whole percent for completeness. A run with a survivor therefore never prints `100.0%`, and an
incomplete run never prints `100%`.

| Status | When | Output |
|--------|------|--------|
| `complete` | Every eligible gremlin reached a verdict | `Mutation score: 82.0%` |
| `partial` | Some, not all, reached a verdict | A warning that the run is incomplete, the conservative score, the score among evaluated gremlins and the completeness |
| `failed` | No eligible gremlin reached a verdict | `No gremlin reached a verdict: N of N errored. ...` and no score |
| `no_eligible_gremlins` | Every gremlin was pardoned | `No eligible gremlins: every gremlin was pardoned, so there is no mutation score.` and no score |

A `partial` run prints:

```text
Warning: incomplete run: 2 of 10 gremlins errored and have no verdict.
Mutation score: 70.0% (conservative: errored gremlins count as not killed)
Score among evaluated gremlins: 87.5%
Completeness: 8 / 10 gremlins (80%)
```

The conservative score is `percentage`: errored gremlins stay in the denominator. The score among evaluated
gremlins leaves them out, so read it next to the completeness: the gremlins that errored may differ from the
ones that ran.

A `failed` run prints no score, because it says nothing about your tests:

```text
Zapped: 0 gremlins (0%)
Survived: 0 gremlins (0%)
Error: 12 gremlins (100%)

No gremlin reached a verdict: 12 of 12 errored. The score says nothing about the tests; fix the errors below first.

Top errored gremlins:
  /home/you/project/src/auth.py:42         RuntimeError: the gremlin run cannot continue
... and 11 more errored gremlins not listed.
Full error output: run with --gremlin-report=json (error_output field) or --gremlin-report=html.
```

**Errored Gremlins:**

Whenever any gremlin errored, the summary adds a `Top errored gremlins:` section. It lists up to ten
errored gremlins, each with its location and the last line of its error output (up to 120 characters), then
points to the JSON report's `error_output` field and the HTML report's "Errored Gremlins" table for the
full output. A gremlin that errored without printing anything is counted on the `Error` line but not listed;
when any gremlin goes unlisted, a line after the list says how many (`... and N more errored gremlins not listed.`).
The Python API's `ConsoleReporter` (`pytest_gremlins.reporting.console`) prints the same section.

**Cache Statistics (when caching enabled):**

```text
Cache: 85 hits, 15 misses (85% hit rate)
```

### When to Use Console Report

- During local development for quick feedback
- In CI logs for basic pass/fail information
- When you need immediate visibility without file output

## HTML Report

The HTML report provides a detailed, visual representation of mutation testing results.

![The pytest-gremlins HTML report in the light theme. A row of summary cards shows 27 total gremlins,
27 zapped, 0 survived and a 100% mutation score. Below them are a score gauge, an outcomes pie chart,
a per-file score bar chart and an operator distribution bar chart. At the bottom, the Historical Trend
line chart shows the mutation score rising from 48% to 78% to 100% across three runs.](../assets/html-report.png)

A file with no score (every eligible gremlin errored, or none was eligible) gets no bar, because a 0% bar would
pass for a result. The report lists those files under the per-file chart as `n/a`, with the number of gremlins
that errored, sorted by path. Files with a score stay in the chart, lowest score first.

The screenshot comes from a small sample project after three runs. The per-gremlin results table that
follows the charts in a real report is left out.

### Enabling HTML Report

```bash
pytest --gremlins --gremlin-report=html
```

### Output Location

By default, the HTML report is written to:

```text
coverage/gremlins/index.html
```

The location is shown in the console output:

```text
HTML report written to: /path/to/project/coverage/gremlins/index.html
```

To write the report somewhere else, pass `--gremlins-html-dir`. The report becomes `<dir>/index.html`, and a relative
directory is anchored at the pytest root directory:

```bash
pytest --gremlins --gremlin-report=html --gremlins-html-dir=build/mutation
```

The option applies to the HTML report only. The JSON report is always written to `coverage/gremlins/gremlins.json`.

### Report Contents

The HTML report includes:

**Summary Dashboard:**

- Total gremlins tested
- Zapped count (with percentage)
- Survived count (with percentage)
- Timeout count (with percentage), shown only when a gremlin timed out
- Error count (with percentage), shown only when a gremlin errored
- Pardoned count, shown only when a gremlin is pardoned
- Overall mutation score

**Results Table:**

Each row has a collapsible diff panel. The "Expand all diffs" and "Collapse all diffs" buttons above the table open and
close every panel at once.

| Column | Description |
|--------|-------------|
| File | Source file path |
| Line | Line number in source |
| Operator | Operator that created the gremlin |
| Description | Human-readable mutation description |
| Status | `zapped`, `survived`, `timeout`, or `error` |
| Selected test | The test that killed the gremlin, or every test the coverage-based selector ran, or `—` if none |

**Pardoned Gremlins Table:**

Shown only when at least one gremlin is pardoned. It lists each pardoned gremlin's file, line,
operator, description and the reason given in its pragma.

**Errored Gremlins Table:**

Shown only when an errored gremlin has error output. It lists each one's file, line and
operator, with its captured stderr in a collapsed "Show stderr" block.

**Skipped Files:**

Shown only when a source file could not be instrumented, under "Files skipped and not mutation
tested", with the reason for each file.

**Runs with no gremlins:**

A run that finds no gremlins still writes the requested HTML and JSON reports, with a total of 0. This covers
every target being skipped, nothing found in the searched paths, and no source paths being discovered.
A stale report from an earlier run is replaced, never left behind to look current.

**Status Color Coding:**

| Status | Color | Meaning |
|--------|-------|---------|
| zapped | Green | Test caught the mutation |
| survived | Red | Test missed the mutation |
| timeout | Orange | Mutation caused test timeout |
| error | Purple | Mutation caused an error |

### Example HTML Report Structure

A simplified outline. The real report has more cards, a table caption and per-gremlin diff panels.

```html
<!DOCTYPE html>
<html>
<head>
    <title>pytest-gremlins Mutation Report</title>
    <!-- Embedded CSS for standalone viewing -->
</head>
<body>
    <div class="container">
        <h1>pytest-gremlins Mutation Report</h1>

        <!-- Summary cards -->
        <div class="summary">
            <div class="stat-card">
                <div class="stat-value">160</div>
                <div class="stat-label">Total Gremlins</div>
            </div>
            <div class="stat-card stat-zapped">
                <div class="stat-value">142</div>
                <div class="stat-label">Zapped</div>
            </div>
            <div class="stat-card stat-survived">
                <div class="stat-value">18</div>
                <div class="stat-label">Survived</div>
            </div>
            <div class="stat-card">
                <div class="stat-value">89%</div>
                <div class="stat-label">Mutation Score</div>
            </div>
        </div>

        <!-- Results table -->
        <table>
            <thead>
                <tr>
                    <th>File</th>
                    <th>Line</th>
                    <th>Operator</th>
                    <th>Description</th>
                    <th>Status</th>
                    <th>Selected test</th>
                </tr>
            </thead>
            <tbody>
                <tr>
                    <td>src/auth.py</td>
                    <td>42</td>
                    <td>comparison</td>
                    <td>>= to ></td>
                    <td class="status-survived">survived</td>
                    <td>tests/test_auth.py::test_login_validates_age</td>
                </tr>
                <!-- More rows... -->
            </tbody>
        </table>
    </div>
</body>
</html>
```

### Viewing the HTML Report

The HTML report is self-contained with embedded CSS. Open it directly in any web browser:

```bash
# macOS
open coverage/gremlins/index.html

# Linux
xdg-open coverage/gremlins/index.html

# Windows
start coverage/gremlins/index.html
```

### Failed and partial runs

The summary does not show a run with no score as 0%. When every eligible gremlin errored (a failed run), the
Mutation Score card and the gauge read `n/a`, the gauge ring stays empty and a line under the summary says no gremlin
reached a verdict. When no gremlin was eligible (all pardoned, or none generated), they read `n/a` too and the line
says so. When only some errored (a partial run), the card keeps the conservative score (errors stay in the
denominator) and the line says how many eligible gremlins reached a verdict and shows the score among the evaluated
gremlins. For a failed or partial run the line also says how many gremlins errored and points to the Errored Gremlins
section. A complete run shows no line.

The report rounds every percentage it displays down, so a run with one survivor among 200 gremlins reads 99%, never
100%. The history file, the JSON report and the Stryker report keep the unrounded numbers.

### Trend Chart

When you run mutation testing more than once with `--gremlin-report=html`, the HTML report
includes a line chart showing your mutation score over time. The chart renders after two or
more runs.

Behind the scenes, `append_history_entry` writes a timestamped score record to a history
file each time you generate one. The file is `history.json` in the same directory as the HTML report
(`coverage/gremlins/history.json` by default). It keeps the newest 30 entries and drops the oldest, so the trend
chart covers at most your last 30 runs. On the next run, `load_history`
reads previous entries and passes them to the chart renderer. If the history file is missing
or corrupted, the report still generates -- you just won't see the chart until the next run
rebuilds the file.

This is useful for tracking whether your mutation score is trending up or down as your
project evolves, without needing an external dashboard.

A run that tested no gremlins, because there were none to test (every target skipped, nothing found, or
no paths discovered) or every gremlin was pardoned, adds no history entry, so it cannot plot a 0% point.
The trend chart still draws from the existing entries.

Each history entry also records how much of the run reached a verdict:

| Field | Meaning |
| --- | --- |
| `evaluation_status` | `complete`, `partial`, `failed` or `no_eligible_gremlins` (the same field and values as the JSON report) |
| `eligible` | Gremlins that count toward the score (everything except pardoned) |
| `evaluated` | Eligible gremlins that were zapped, survived or timed out |
| `error` | Gremlins that errored (the JSON report's `error` count) |
| `completeness` | `evaluated / eligible` as a percentage |
| `score` | The conservative score, or `null` for a `failed` or `no_eligible_gremlins` run |
| `by_file` | Each file's score by path. A file whose eligible gremlins all errored, or that had none, is `null`, never `0.0`. Entries written by older versions hold floats, and nothing in the report reads this field |

How the trend treats each kind of run:

- A **complete** run is plotted by its score.
- A **partial** run is plotted by its conservative score (errored gremlins stay in the denominator), drawn as an
  orange point whose tooltip names its completeness. The run list shows its completeness too.
- A **failed** run, where every eligible gremlin errored, has no score, so the trend does not plot it as 0%. The
  report says how many failed runs it left out ("2 failed runs are not plotted: no gremlin reached a verdict. They
  stay in the run list below."). The run stays on record with its timestamp, status, counts and completeness.
- Any other entry with no numeric score, such as one edited by hand, is not plotted either. A separate note counts
  them ("1 history entry has no readable score and is not plotted.").
- An entry in `history.json` that is not a JSON object is ignored. The report says so ("1 history entry is not a
  JSON object and is ignored.") and logs a warning. A `history.json` that is valid JSON but not a list is treated as
  empty, and the warning names the file.

When the chart plots partial runs, a note counts them ("2 partial runs are plotted with provisional scores
(orange).").

The **Run details** list under the chart shows every run in the history file, scored or not, with its date and time.
Entries written before these fields existed have a score but no `evaluation_status`; they are plotted as before and
listed with the status `unknown`, never `complete`.

!!! note "Known limitation"
    History entries do not record skipped files. A run that skipped a file can
    plot a higher score than it would have with that file included, so check the skipped
    files list above the charts before reading a rise in the trend as an improvement.

### Accessibility

The HTML report meets WCAG 2.1 AA standards:

- **Contrast ratios** pass for all status colors against both light and dark backgrounds
- **Keyboard navigation** works for expanding file sections and navigating the results table
- **Expand-all** handles overflow gracefully so the page remains usable with many files

### When to Use HTML Report

- Detailed analysis of mutation testing results
- Code review discussions
- Sharing results with team members
- Tracking mutation score trends across runs

## Reports Without the Terminal Reporter

The HTML and JSON report files are written when the session finishes, not by the terminal summary, so
`pytest --gremlins --gremlin-report=html,json -p no:terminal` writes both files to the usual locations. With the
terminal reporter loaded the summary prints where each file went. Without it, those lines go to stderr. A failing
completeness gate then leaves out the pointer to the `Top errored gremlins` section, which the terminal
summary prints, and mentions the `error_output` field only when a JSON report was written.

## JSON Report

The JSON report provides machine-readable output for CI/CD integration and custom tooling.

### Enabling JSON Report

```bash
pytest --gremlins --gremlin-report=json
```

### Output Location

The JSON report is written to:

```text
coverage/gremlins/gremlins.json
```

The directory is created automatically if it does not exist.

### JSON Schema

The report follows a published, versioned JSON Schema; see [JSON Report Schema](report-schema.md) for where it
lives and what it guarantees.

An example report, trimmed to three of its eight results. `file_path` and the keys of `files` are the absolute paths
the plugin resolved, not paths relative to the project root, so match on a suffix when you filter by file. The
`skipped_files` key appears only when a file could not be instrumented; the example adds one:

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
    "/home/dev/shop/src/shop/pricing.py": {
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
      "gremlin_id": "pricing_cc90_g001",
      "file_path": "/home/dev/shop/src/shop/pricing.py",
      "line_number": 2,
      "status": "survived",
      "operator": "comparison",
      "description": ">= to >",
      "execution_time_ms": 607.2,
      "selected_tests": [
        "tests/test_pricing.py::test_member_discount",
        "tests/test_pricing.py::test_non_member"
      ]
    },
    {
      "gremlin_id": "pricing_cc90_g002",
      "file_path": "/home/dev/shop/src/shop/pricing.py",
      "line_number": 2,
      "status": "zapped",
      "operator": "comparison",
      "description": ">= to <",
      "killing_test": "unknown",
      "execution_time_ms": 634.5,
      "selected_tests": [
        "tests/test_pricing.py::test_member_discount",
        "tests/test_pricing.py::test_non_member"
      ]
    },
    {
      "gremlin_id": "pricing_cc90_g007",
      "file_path": "/home/dev/shop/src/shop/pricing.py",
      "line_number": 3,
      "status": "zapped",
      "operator": "return",
      "description": "return value to None",
      "killing_test": "unknown",
      "execution_time_ms": 574.6,
      "selected_tests": [
        "tests/test_pricing.py::test_member_discount"
      ]
    }
  ],
  "skipped_files": {
    "/home/dev/shop/src/shop/broken.py": "RecursionError: maximum recursion depth exceeded"
  }
}
```

### Field Reference

**Schema Version (`schema_version`):**

A top-level integer, currently `1`. It equals the `x-schema-version` of the schema the report follows; read it to pick
the schema, see [JSON Report Schema](report-schema.md#schema-version).

**Summary Object:**

| Field | Type | Description |
|-------|------|-------------|
| `total` | integer | Total number of gremlins tested |
| `zapped` | integer | Number of gremlins caught by tests |
| `survived` | integer | Number of gremlins that escaped |
| `timeout` | integer | Number of gremlins that caused timeouts |
| `error` | integer | Number of gremlins that caused errors |
| `pardoned` | integer | Number of gremlins pardoned via inline pragma |
| `percentage` | float | Mutation score percentage (0-100); the conservative score, see [Evaluation completeness](#evaluation-completeness) |
| `eligible` | integer | `total - pardoned`: the gremlins that count toward the score |
| `evaluated` | integer | `zapped + survived + timeout`: the gremlins that reached a verdict |
| `completeness` | float or null | `evaluated / eligible * 100`; `null` when nothing was eligible |
| `evaluated_score` | float or null | `(zapped + timeout) / evaluated * 100`; `null` when nothing was evaluated |
| `evaluation_status` | string | `no_eligible_gremlins`, `failed`, `partial` or `complete` |

#### Evaluation completeness

`percentage` is the conservative score: errored gremlins stay in the denominator and never in the numerator, so
an error can never make a score look better. The cost is that different runs can report the same `0.0`. The evaluation
fields tell them apart:

| Run | zapped | survived | error | `percentage` | `completeness` | `evaluated_score` | `evaluation_status` |
|-----|--------|----------|-------|--------------|----------------|-------------------|---------------------|
| Tests catch nothing | 0 | 100 | 0 | 0.0 | 100.0 | 0.0 | `complete` |
| Every gremlin errored | 0 | 0 | 100 | 0.0 | 0.0 | `null` | `failed` |
| Nothing eligible (all pardoned, or none) | 0 | 0 | 0 | 0.0 | `null` | `null` | `no_eligible_gremlins` |

The first run needs better tests. The second needs someone to fix the run: rewriting tests would be wasted work.
A run where half the gremlins errored and 90% of the rest were zapped has `percentage` 45.0, `completeness` 50.0,
`evaluated_score` 90.0 and status `partial`.

- A confirmed timeout counts as evaluated and as a detection. A timeout downgraded to an error is an error.
- Pardoned gremlins are outside `eligible`, so pardons change neither `completeness` nor the status.
- `evaluated_score` is the score among gremlins that reached a verdict. Read it next to `percentage`, never in its
  place: the gremlins that errored may not be like the ones that ran.
- No threshold is built in. Whether a given `completeness` is good enough is your policy.

**Timeout Warning Object (`timeout_warning`):**

Present at the top level only when one or more timeouts were downgraded to `error` because the
unmutated tests did not finish within half the timeout.

| Field | Type | Description |
|-------|------|-------------|
| `downgraded` | integer | Number of timeouts counted as errors instead of kills |
| `mutant_timeout` | integer | The effective per-gremlin timeout in seconds, scaled up by the rerun budget when pytest-rerunfailures is active |
| `message` | string | The explanation, including what to do about it (the option to raise the timeout, unless it is at the 86400-second cap) |

**Files Object:**

A mapping of file paths to per-file statistics:

| Field | Type | Description |
|-------|------|-------------|
| `total` | integer | Total gremlins in this file |
| `zapped` | integer | Gremlins caught in this file |
| `survived` | integer | Gremlins that escaped in this file |
| `timeout` | integer | Gremlins that caused confirmed timeouts in this file |
| `error` | integer | Gremlins that errored in this file |
| `pardoned` | integer | Gremlins pardoned in this file |
| `percentage` | float | Mutation score for this file (0-100) |
| `eligible`, `evaluated`, `completeness`, `evaluated_score`, `evaluation_status` | | The same fields as in the summary, computed for this file |

**Skipped Files Object (`skipped_files`):**

Present only when a source file could not be instrumented. It maps each skipped path to the
reason in the form `ExceptionType: message`; these files are not counted in `summary` or `files`.
The HTML report also lists them above the charts, so a high mutation score is not mistaken
for full source coverage. When every target was skipped, `summary.total` is 0 and `skipped_files` lists them all.
When the JSON report is requested, a run with no gremlins at all writes it with `summary.total` of 0 and no
`skipped_files`.

**Results Array (Gremlin Objects):**

| Field | Type | Description |
|-------|------|-------------|
| `gremlin_id` | string | Unique identifier for this gremlin |
| `file_path` | string | Source file path |
| `line_number` | integer | Line number in source |
| `status` | string | One of: `zapped`, `survived`, `timeout`, `error`, `pardoned` |
| `operator` | string | Operator that created this gremlin |
| `description` | string | Human-readable mutation description |
| `killing_test` | string | Present when a killing test was recorded (normally on zapped gremlins). The test that caught the mutation when it is known; `unknown` when the gremlin run failed without naming a test. `<collection>` means the mutant stopped the suite from loading, so no test ran. If the unmutated suite cannot load in the gremlin subprocess, such load failures are reported with status `error` instead |
| `error_output` | string | Present only when the run produced error output: for status `error`, the captured stderr or error message (stderr longer than 2000 characters keeps its start and its end, so the closing exception line survives, with `[...]` where the middle was cut), such as a timeout that was downgraded or a crash outside a test; for status `timeout`, the last 1000 characters each of stdout and stderr that the run printed before it was killed |
| `execution_time_ms` | float | Wall-clock milliseconds for this gremlin's test run, including any pytest-rerunfailures attempts inside it. Sequential, `--gremlin-parallel` and `--gremlin-batch` runs all record it. A verdict reused from the incremental cache carries the time stored with it. Absent when no time is known: a pardoned gremlin, a gremlin that errored before its run started, or a cached verdict stored without a time |
| `selected_tests` | list[string] | Present only when tests were selected: the pytest node ids run against this gremlin |

### Processing JSON Reports

**Using jq to extract information:**

```bash
# Get mutation score
jq '.summary.percentage' coverage/gremlins/gremlins.json

# List surviving gremlins
jq '.results[] | select(.status == "survived") | "\(.file_path):\(.line_number) - \(.description)"' coverage/gremlins/gremlins.json

# Count gremlins by operator
jq '.results | group_by(.operator) | map({operator: .[0].operator, count: length})' coverage/gremlins/gremlins.json

# Get per-file breakdown
jq '.files | to_entries[] | "\(.key): \(.value.percentage)%"' coverage/gremlins/gremlins.json
```

**Python script example:**

```python
import json

with open('coverage/gremlins/gremlins.json') as f:
    report = json.load(f)

print(f"Mutation Score: {report['summary']['percentage']:.1f}%")

survivors = [g for g in report['results'] if g['status'] == 'survived']
print(f"\nSurviving gremlins ({len(survivors)}):")
for g in survivors:
    print(f"  {g['file_path']}:{g['line_number']} - {g['description']}")
```

### When to Use JSON Report

- CI/CD pipeline integration
- Custom reporting tools
- Historical trend analysis
- Automated quality gates

## Multiple Report Formats

Generate multiple formats in a single run using either syntax:

**Comma-separated (v1.5.1+):**

```bash
pytest --gremlins --gremlin-report=json,html
```

**Repeated flags:**

```bash
pytest --gremlins --gremlin-report=json --gremlin-report=html
```

**pyproject.toml:**

```toml
[tool.pytest-gremlins]
# List syntax
report = ["json", "html"]

# Or comma-separated string
# report = "json,html"
```

Console output always renders regardless of which formats you specify -- you do not need
to include `console` in the list.

Duplicate formats are deduplicated automatically, and trailing commas are ignored.

## Interpreting Results

### Understanding Mutation Score

The mutation score is calculated as:

```text
score = (zapped + timeout) / (total - pardoned) * 100
```

Pardoned gremlins are excluded from the denominator because they represent accepted
exceptions (equivalent mutants, untestable paths, or out-of-scope code). This means
pardoning a gremlin does not artificially inflate your score -- it removes the gremlin
from the scoring pool entirely.

Timeouts count as "zapped" because the mutation was detected (it caused the test to hang).

**Score Guidelines:**

| Score | Interpretation | Action |
|-------|----------------|--------|
| < 50% | Poor coverage | Focus on adding basic tests |
| 50-70% | Below average | Add tests for surviving gremlins |
| 70-85% | Good | Target specific gaps |
| 85-95% | Very good | Diminishing returns territory |
| > 95% | Excellent | May have equivalent mutants |

### Prioritizing Survivors

Not all surviving gremlins are equally important. Prioritize by:

1. **Security-critical code** - Authentication, authorization, validation
2. **Business-critical code** - Payments, data integrity
3. **Operator type** - `boolean` and `comparison` often catch real bugs
4. **Code complexity** - More complex functions need better coverage

### Analyzing Patterns

Look for patterns in surviving gremlins:

**Pattern: Many boundary survivors**

```text
src/validation.py:12   >= to >   (comparison)
src/validation.py:15   <= to <   (comparison)
src/validation.py:23   >= to >   (comparison)
```

Action: Add boundary value tests for validation functions.

**Pattern: Many return survivors**

```text
src/service.py:45   return value to None   (return)
src/service.py:67   return value to None   (return)
```

Action: Tests are not asserting on return values.

**Pattern: Boolean logic survivors**

```text
/home/dev/app/src/auth.py:30 and to or   (boolean)
```

Action: Test all condition combinations in authorization.

## CI Integration Examples

The score threshold in these examples checks the mutation score. It does not check that the run finished: a run where
many gremlins errored (a `partial` run) can still show a score above the threshold, because errored gremlins stay
in the denominator but the score only counts what it can see. Pair the score check with
`--gremlin-min-completeness-pct`, which exits 1 when fewer than the given share of eligible gremlins reached a
verdict (see [Completeness gate](configuration.md#completeness-gate) and [Exit Codes](exit-codes.md)). A plain
`pytest --gremlins` run exits 0 whatever the score, so the `jq` check is what fails the build on a low score.

### GitHub Actions with Score Threshold

```yaml
name: Mutation Testing

on: [push, pull_request]

jobs:
  mutation:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Install uv
        uses: astral-sh/setup-uv@v10.4.2

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install dependencies
        run: uv sync

      - name: Run mutation testing
        run: |
          uv run pytest --gremlins --gremlin-report=json --gremlin-min-completeness-pct=95

      - name: Check mutation score
        run: |
          SCORE=$(jq '.summary.percentage' coverage/gremlins/gremlins.json)
          echo "Mutation score: $SCORE%"
          if (( $(echo "$SCORE < 80" | bc -l) )); then
            echo "::error::Mutation score $SCORE% is below threshold 80%"
            exit 1
          fi

      - name: Upload mutation report
        uses: actions/upload-artifact@v4
        if: always()
        with:
          name: mutation-report
          path: coverage/gremlins/
```

### GitLab CI with Artifacts

```yaml
mutation_testing:
  stage: test
  script:
    - pip install uv && uv sync
    - uv run pytest --gremlins --gremlin-report=console,html,json --gremlin-min-completeness-pct=95
    - |
      SCORE=$(jq '.summary.percentage' coverage/gremlins/gremlins.json)
      echo "Mutation score: $SCORE%"
      if (( $(echo "$SCORE < 80" | bc -l) )); then
        echo "Mutation score below threshold"
        exit 1
      fi
  artifacts:
    when: always
    paths:
      - coverage/gremlins/
```

`gremlins.json` is not a JUnit XML file, so don't list it under `artifacts:reports:junit`.

### Jenkins Pipeline

```groovy
pipeline {
    agent any

    stages {
        stage('Mutation Testing') {
            steps {
                sh 'pip install uv && uv sync'
                sh 'uv run pytest --gremlins --gremlin-report=json,html --gremlin-min-completeness-pct=95'

                script {
                    def report = readJSON file: 'coverage/gremlins/gremlins.json'
                    def score = report.summary.percentage

                    echo "Mutation Score: ${score}%"

                    if (score < 80) {
                        error "Mutation score ${score}% is below threshold 80%"
                    }
                }
            }
            post {
                always {
                    archiveArtifacts artifacts: 'coverage/gremlins/**'
                    publishHTML([
                        allowMissing: false,
                        alwaysLinkToLastBuild: true,
                        keepAll: true,
                        reportDir: 'coverage/gremlins',
                        reportFiles: 'index.html',
                        reportName: 'Mutation Testing Report'
                    ])
                }
            }
        }
    }
}
```

## Troubleshooting Reports

### No Report Generated

If no report is generated:

1. Ensure `--gremlins` flag is present
2. Check that source files were found
3. Verify tests exist and pass normally

### Empty Report

If the report shows zero gremlins:

1. Check `--gremlin-targets` points to source files
2. Verify files contain mutable code
3. Check exclude patterns are not too broad

### HTML Report Not Rendering

If HTML report looks broken:

1. Open in a modern browser
2. Check file is not truncated
3. Ensure no special characters in file paths

### JSON Parse Errors

If JSON report fails to parse:

1. Check for incomplete writes (disk full)
2. Verify encoding (should be UTF-8)
3. Look for control characters in source paths

## Exporting to External Services

pytest-gremlins can export mutation testing results to external code quality platforms.

### Stryker Dashboard Export

The [Stryker Dashboard](https://dashboard.stryker-mutator.io/) is a free service for hosting
mutation testing reports. pytest-gremlins exports results in the standardized
[mutation-testing-report-schema](https://github.com/stryker-mutator/mutation-testing-elements)
format.

#### Writing the report from a run

Add `stryker` to `--gremlin-report` and the run writes the report to `coverage/gremlins/mutation-report.json`:

```bash
pytest --gremlins --gremlin-report=stryker
pytest --gremlins --gremlin-report=json,stryker  # combine with other formats
```

The same value works in `pyproject.toml` (`report = ["json", "stryker"]`). The file is written when the run ends, the
same way as the JSON report, and its path is printed as `Stryker report written to: ...`.

#### Using StrykerExporter

`StrykerExporter` is also a library class. Use it when you want the score-only badge format, custom thresholds, or a
report from a `MutationScore` you built yourself with `MutationScore.from_results(results)`. The Stryker format needs
the AST node of each mutated expression (for the `location` of every mutant), and the JSON report does not carry it,
so you cannot rebuild a Stryker report from `gremlins.json`; use `--gremlin-report=stryker` instead.

```python
from pytest_gremlins.reporting import MutationScore, StrykerExporter
from pathlib import Path

# score is a MutationScore you built with MutationScore.from_results(results)
score: MutationScore = ...

# Create exporter
exporter = StrykerExporter()

# Write full report (for detailed dashboard display)
exporter.write_report(score, Path('mutation.json'))

# Or generate simple score-only format (for badge display)
simple_json = exporter.to_score_only_json(score)
Path('mutation-score.json').write_text(simple_json)
```

A failed run, or a run with no eligible gremlin, has no score, so `to_score_only_json` writes
`{"mutationScore": null}` and not `0`, which would read as a run that caught nothing. The Stryker Dashboard rejects
a score that is not a number from 0 to 100 (HTTP 400, "Invalid report"; see
`#verifyRequiredPutReportProperties` in
[`reports.controller.ts`](https://github.com/stryker-mutator/stryker-dashboard/blob/198b56c155e0f173d2a3cf3100929d8f7c0f8f0e/packages/website-backend/src/controllers/reports.controller.ts),
checked 2026-12-18), so a run with no score has nothing to upload. Skip the upload when the score is `null`:

```bash
if jq -e '.mutationScore != null' mutation-score.json > /dev/null; then
  curl -X PUT -H "X-Api-Key: $STRYKER_DASHBOARD_API_KEY" -H "Content-Type: application/json" \
    -d @mutation-score.json \
    "https://dashboard.stryker-mutator.io/api/reports/github.com/<owner>/<repo>/<branch>"
fi
```

**Schema validity.** The full report validates against the official
[mutation-testing-report-schema](https://github.com/stryker-mutator/mutation-testing-elements/tree/master/packages/report-schema).

- **Source:** each file entry carries its original `source`, read from disk when the report is
  built. The file is decoded the way pytest-gremlins decodes it for instrumentation: a UTF-8
  byte-order mark is dropped and a PEP 263 `coding:` declaration is honored. Line endings are
  normalized to `\n`.
- **Positions:** mutant `location` positions are 1-based for both line and column, with a required
  `end`. The Python AST's 0-based UTF-8 byte columns are converted to UTF-16 code unit columns and
  shifted by one, matching the string indices of the report viewer, so a character outside the Basic
  Multilingual Plane (such as an emoji) counts as two columns. A node without end information gets an
  `end` equal to its `start`.
- **Status reason:** `ERROR` and `TIMEOUT` mutants carry a `statusReason` of at most 500 characters.
  An `ERROR` keeps the start of the test command's output, where the exception is named. A `TIMEOUT`
  keeps the end of it, where pytest names the test that was running when the run hit the time limit.
  `error_output` and `statusReason` can contain the tail of your tests' own stdout and stderr, so do not
  publish reports or the cache directory from runs whose tests print secrets.
- **Unreadable files:** a file that cannot be read exports an empty `source`, which the schema
  accepts. Its mutant columns are then the AST's byte columns plus one, because there is no text to
  convert them against.

!!! warning "Reports embed your source code"
    Each file entry in a Stryker report contains the full text of the mutated file. Uploading the
    report to the Stryker Dashboard, or sharing the JSON (for example as a CI artifact), shares that
    source code. Do not publish it for private or proprietary repositories unless you intend to.

#### Uploading to Stryker Dashboard

1. **Enable repository on dashboard.stryker-mutator.io**
2. **Get your API key** from the dashboard settings
3. **Upload report** via HTTP PUT:

```bash
curl -X PUT \
  -H "Content-Type: application/json" \
  -H "X-Api-Key: $STRYKER_DASHBOARD_API_KEY" \
  --data-binary @coverage/gremlins/mutation-report.json \
  "https://dashboard.stryker-mutator.io/api/reports/github.com/$OWNER/$REPO/$BRANCH"
```

#### GitHub Actions for Stryker Dashboard

```yaml
name: Mutation Testing

on: [push, pull_request]

jobs:
  mutation:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4

      - name: Install uv
        uses: astral-sh/setup-uv@v10.4.2

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install dependencies
        run: uv sync

      - name: Run mutation testing
        run: uv run pytest --gremlins --gremlin-report=stryker

      - name: Upload to Stryker Dashboard
        if: github.ref == 'refs/heads/main'
        run: |
          curl -X PUT \
            -H "Content-Type: application/json" \
            -H "X-Api-Key: ${{ secrets.STRYKER_DASHBOARD_API_KEY }}" \
            --data-binary @mutation.json \
            "https://dashboard.stryker-mutator.io/api/reports/github.com/${{ github.repository }}/${{ github.ref_name }}"
```

#### Mutation Score Badge

After uploading to Stryker Dashboard, add this badge to your README:

```markdown
[![Mutation Score](https://img.shields.io/endpoint?style=flat&url=https%3A%2F%2Fbadge-api.stryker-mutator.io%2Fgithub.com%2FOWNER%2FREPO%2Fmain)](https://dashboard.stryker-mutator.io/reports/github.com/OWNER/REPO/main)
```

### SonarQube Export

SonarQube can import surviving mutants and errored gremlins as [external issues](https://docs.sonarsource.com/sonarqube/latest/analyzing-source-code/importing-external-issues/generic-issue-import-format/).

#### Using SonarQubeExporter

Add `sonarqube` to `--gremlin-report` and the run writes the issues to `coverage/gremlins/sonarqube-issues.json`,
with file paths relative to the project root:

```bash
pytest --gremlins --gremlin-report=sonarqube
sonar-scanner -Dsonar.externalIssuesReportPaths=coverage/gremlins/sonarqube-issues.json
```

The path is printed as `SonarQube report written to: ...`. That option supersedes the recipe below, which stays for
the cases where you want a different severity or effort estimate than the defaults (`MAJOR`, 10 minutes): the exporter
reads only each gremlin's file, line, operator and description (and the error output of errored gremlins), so you can
rebuild a `MutationScore` from the JSON report. Run `pytest --gremlins --gremlin-report=json` first, then this script
from the project root:

```python
import ast
import json
from pathlib import Path

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.reporting import (
    GremlinResult,
    GremlinResultStatus,
    MutationScore,
    SonarQubeExporter,
)

report = json.loads(Path('coverage/gremlins/gremlins.json').read_text())

results = []
for entry in report['results']:
    stub = ast.Pass()  # the JSON report carries no AST; SonarQubeExporter never reads it
    gremlin = Gremlin(
        gremlin_id=entry['gremlin_id'],
        file_path=entry['file_path'],
        line_number=entry['line_number'],
        original_node=stub,
        mutated_node=stub,
        operator_name=entry['operator'],
        description=entry['description'],
    )
    results.append(
        GremlinResult(
            gremlin=gremlin,
            status=GremlinResultStatus(entry['status']),
            error_output=entry.get('error_output', ''),
        )
    )

score = MutationScore.from_results(results)
exporter = SonarQubeExporter(
    project_root=str(Path.cwd()),  # strips the absolute prefix; Sonar wants paths relative to the project
    severity='MAJOR',  # BLOCKER, CRITICAL, MAJOR, MINOR, INFO
    effort_minutes=10,  # estimated time to fix each issue
)
exporter.write_report(score, Path('mutation-sonar.json'))
```

Run on a report with three survivors, it writes entries like this (trimmed):

```json
{
  "issues": [
    {
      "engineId": "pytest-gremlins",
      "ruleId": "mutant-survived-comparison",
      "severity": "MAJOR",
      "type": "CODE_SMELL",
      "effortMinutes": 10,
      "primaryLocation": {
        "filePath": "src/shop/pricing.py",
        "textRange": {
          "startLine": 2
        },
        "message": "Mutant survived: >= to >"
      }
    }
  ]
}
```

The JSON report holds absolute paths, so set `project_root` to the directory the scan runs from, or SonarQube will not
match the issues to files.

#### SonarQube Import

Add the report path to your SonarQube analysis:

```bash
sonar-scanner \
  -Dsonar.externalIssuesReportPaths=mutation-sonar.json \
  -Dsonar.projectKey=my-project
```

#### What Gets Imported

**Survived** mutants are always imported as issues. **Errored** gremlins are also
imported, but only when they captured diagnostic output (`error_output`), so you
can see why a gremlin failed to run rather than whether it survived:

| Field | Survived | Errored |
|-------|----------|---------|
| Engine ID | `pytest-gremlins` | `pytest-gremlins` |
| Rule ID | `mutant-survived-{operator}` | `mutant-error-{operator}` |
| Severity | `MAJOR` (configurable) | `MAJOR` (configurable) |
| Type | `CODE_SMELL` | `CODE_SMELL` |
| Effort | `10 minutes` (configurable) | `10 minutes` (configurable) |
| Message | `Mutant survived: {description}` | `Mutant errored: {error_output}` (truncated to 500 chars) |

#### GitHub Actions for SonarQube

```yaml
name: Mutation Testing + SonarQube

on: [push, pull_request]

jobs:
  mutation:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          fetch-depth: 0  # SonarQube needs full history

      - name: Install uv
        uses: astral-sh/setup-uv@v10.4.2

      - name: Set up Python
        uses: actions/setup-python@v5
        with:
          python-version: "3.12"

      - name: Install dependencies
        run: uv sync

      - name: Run mutation testing
        run: uv run pytest --gremlins --gremlin-report=sonarqube

      - name: SonarQube Scan
        uses: sonarsource/sonarqube-scan-action@master
        env:
          SONAR_TOKEN: ${{ secrets.SONAR_TOKEN }}
          SONAR_HOST_URL: ${{ secrets.SONAR_HOST_URL }}
        with:
          args: >
            -Dsonar.externalIssuesReportPaths=coverage/gremlins/sonarqube-issues.json

      - name: SonarQube Quality Gate
        uses: sonarsource/sonarqube-quality-gate-action@master
        timeout-minutes: 5
        env:
          SONAR_TOKEN: ${{ secrets.SONAR_TOKEN }}
```

### Export Format Reference

#### Stryker Dashboard Format (mutation-testing-report-schema)

<!-- stryker-report-example -->
```json
{
  "schemaVersion": "1.0",
  "thresholds": {
    "high": 80,
    "low": 60
  },
  "files": {
    "src/auth.py": {
      "language": "python",
      "source": "if age >= 18:\n    grant()\n",
      "mutants": [
        {
          "id": "auth_6cda_g001",
          "mutatorName": "comparison",
          "location": {
            "start": {"line": 1, "column": 4},
            "end": {"line": 1, "column": 13}
          },
          "status": "Killed",
          "killedBy": ["test_auth.py::test_login"],
          "description": ">= to >",
          "duration": 45
        }
      ]
    }
  },
  "framework": {
    "name": "pytest-gremlins",
    "version": "1.0.0"
  },
  "config": {
    "pytestGremlins": {
      "mutationScore": 75.0,
      "evaluation": {"status": "complete", "eligible": 4, "evaluated": 4, "completeness": 100.0},
      "counts": {
        "total": 5, "zapped": 3, "survived": 1, "timeout": 0, "error": 0, "pardoned": 1
      },
      "note": "pytest-gremlins mutation score: ..."
    }
  }
}
```

A mutant's **`duration`** is the gremlin's `execution_time_ms` truncated to whole milliseconds. It is absent when
`execution_time_ms` is (see the JSON field table above). Sequential, parallel and batch runs all set it.

**`config.pytestGremlins`** holds pytest-gremlins' own score (`mutationScore`, identical to
`MutationScore.percentage`) and the counts behind it. The schema defines `config` as a free-form
object, so this addition is schema-valid.

**Failed and partial runs.** `config.pytestGremlins.evaluation` gives the run's `status`
(`complete`, `partial`, `failed` or `no_eligible_gremlins`), how many gremlins were `eligible` and `evaluated`
(zapped, survived or confirmed timeout), and the `completeness` between them. A **partial** run keeps its
conservative `mutationScore` next to its completeness. A **failed** run, where every eligible gremlin errored, has
`mutationScore: null`, and `to_score_only_json` writes `{"mutationScore": null}`, so nothing reads it as 0%. A run
with no eligible gremlin (all pardoned, or none generated) has `mutationScore: null` too. A
consumer that needs a number must skip a `null`.

!!! note "Why a failed run has no score here"
    The schema has no score field: a consumer computes it. Stryker's own calculation
    (`packages/metrics/src/calculateMetrics.ts`) divides `killed + timeout` by `totalValid`, which is
    `killed + timeout + survived + noCoverage`. `RuntimeError` and `CompileError` count as invalid and `Ignored`
    as neither, so none of them is in the denominator. When `totalValid` is 0 the score is `NaN`, not 0. A failed
    run exports every eligible gremlin as `RuntimeError`, so a Stryker consumer already has no score for it, and
    `mutationScore: null` says the same. Checked 2026-12-18 at commit `083117c` of mutation-testing-elements; the
    sources are listed below the note.

Sources for the note above:

<!-- markdownlint-disable MD013 -->

- [calculateMetrics.ts](https://github.com/stryker-mutator/mutation-testing-elements/blob/083117c6ca047b114683ae86cf05b13fac9af9c2/packages/metrics/src/calculateMetrics.ts)
- [mutation-testing-report-schema.json](https://github.com/stryker-mutator/mutation-testing-elements/blob/083117c6ca047b114683ae86cf05b13fac9af9c2/packages/report-schema/src/mutation-testing-report-schema.json)

<!-- markdownlint-enable MD013 -->

**Why the dashboard score can be higher than ours.** pytest-gremlins reports `ERROR` gremlins as
Stryker `RuntimeError`. Stryker treats `RuntimeError` and `CompileError` as invalid and removes them
from the score denominator. pytest-gremlins keeps `ERROR` in its denominator, so an error is not
silently excused:

```text
pytest-gremlins score: (zapped + timeout) / (total - pardoned)
Stryker score:         (killed + timeout) / (total - pardoned - errors)
```

The two numbers agree when the run has no `ERROR` gremlins and at least one gremlin counts
toward the score. When nothing counts (no gremlins at all, every gremlin pardoned, or every
remaining gremlin an `ERROR`), Stryker's formula has no score. pytest-gremlins reports `null` in all three cases
(no gremlins or all pardoned, or a failed run). When `ERROR`
gremlins exist alongside countable ones, a score recomputed by a Stryker
dashboard from the mutant statuses is higher than `mutationScore` (or equal, when nothing was detected:
with no zapped or timed-out gremlins both scores are 0.0). Treat
`config.pytestGremlins.mutationScore` as the authoritative number, and look into the `ERROR`
count when the two differ. Pardoned gremlins are exported as `Ignored`, which Stryker also leaves
out of its score.

**Status values:**

- `Killed` - Test caught the mutation (gremlin zapped)
- `Survived` - Mutation not detected (gremlin survived)
- `Timeout` - Test timed out
- `RuntimeError` - Mutation caused an error
- `Ignored` - Gremlin was pardoned (excluded from both scores)

#### SonarQube Generic Issue Format

```json
{
  "issues": [
    {
      "engineId": "pytest-gremlins",
      "ruleId": "mutant-survived-comparison",
      "severity": "MAJOR",
      "type": "CODE_SMELL",
      "effortMinutes": 10,
      "primaryLocation": {
        "filePath": "src/auth.py",
        "textRange": {
          "startLine": 42
        },
        "message": "Mutant survived: >= to >"
      }
    }
  ]
}
```

### Combining Multiple Exports

Generate multiple formats in your CI workflow:

```yaml
- name: Run mutation testing with all exports
  run: |
    pytest --gremlins --gremlin-report=json,html,stryker,sonarqube

- name: Upload to Stryker Dashboard
  run: curl -X PUT ... @coverage/gremlins/mutation-report.json

- name: SonarQube Scan
  run: sonar-scanner -Dsonar.externalIssuesReportPaths=coverage/gremlins/sonarqube-issues.json
