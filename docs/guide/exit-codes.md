# Exit Codes

A `--gremlins` run ends with pytest's exit code. CI pipelines branch on it, so each code below is pinned by a
contract test. A change to any row is a change to a public contract: it needs an `### Upgrade notes` bullet in the
changelog, with a link to this page as the docs reference. The one exception is the `pytest.exit` crash under
pytest-xdist (see [What does not change the code](#what-does-not-change-the-code)): that is pytest-xdist behavior and
is not part of the contract.

This page is a separate page, not a section of [Verdicts and Exit Codes](verdicts.md), because it is the reference
that the contract tests and the changelog point to, like the [JSON Report Schema](report-schema.md). The verdicts page
explains why a gremlin gets its verdict; this page lists what the run returns.

## The codes

| Code | Name | Meaning | Condition | Controlled by |
|------|------|---------|-----------|---------------|
| 0 | `OK` | The run passed. | The baseline is green and no gate failed. Survivors, timeouts and errored gremlins do not change the code. Exit 0 can also mean mutation testing was skipped: the run used `--collect-only`, or a test called `pytest.exit(returncode=0)`. A CI gate that needs a mutation verdict must also check the JSON report or the summary. | None: there is no score threshold. Read `summary.percentage` in the [JSON report](reports.md#json-report) to fail CI on a low score. |
| 1 | `TESTS_FAILED` | A test failed, or a gate failed. | A test in the baseline run failed, or a test called `pytest.exit(returncode=1)` (mutation testing is skipped in both cases), or a pardon or completeness gate failed after the reports were written. | `--strict-pardons`, `--max-pardons`, `--gremlin-max-pardons-pct`, `--gremlin-min-completeness-pct` (or the `[tool.pytest-gremlins]` keys) |
| 2 | `INTERRUPTED` | Test collection failed, or the baseline was interrupted. | A test module cannot be imported, or a baseline test raised `KeyboardInterrupt` or called `pytest.exit(returncode=2)`. Mutation testing is skipped. Under `pytest-xdist` (`-n`), a collection error is reported as code 1 instead, with or without `--gremlins`; `KeyboardInterrupt` and `pytest.exit(returncode=2)` stay 2. | pytest and pytest-xdist |
| 3 | `INTERNAL_ERROR` | The baseline run was cut short. | A test or plugin called `pytest.exit(returncode=3)`, or pytest hit an internal error. Mutation testing is skipped. | pytest |
| 4 | `USAGE_ERROR` | The configuration is invalid. | A wrong-typed `[tool.pytest-gremlins]` value, an out-of-range `--gremlin-*` value, or a removed `--gremlin-executor` value (`fork`, `inprocess`). The run stops before any test runs. A `conftest.py` that raises on import also exits 4 (pytest reports it, gremlins prints no reason), and so does `pytest.exit(returncode=4)` in the baseline. | See [Configuration Validation](configuration.md#configuration-validation) |
| 5 | `NO_TESTS_COLLECTED` | The run collected no tests. | The selection matched no tests. Mutation testing is skipped. | pytest |

A non-zero exit code that is already set is kept: a gate turns only exit code 0 into 1.

## What does not change the code

- **Survivors.** A run with surviving gremlins exits 0. There is no score threshold option.
- **An all-errored run.** A run where every gremlin errored exits 0 unless `--gremlin-min-completeness-pct` is set.
  With it, a run below the threshold exits 1. See [Completeness Gate](configuration.md#completeness-gate).
- **The terminal reporter.** With `-p no:terminal` every code is the same, and a failing gate prints its message to
  stderr. See [pytest's Exit Code](verdicts.md#pytests-exit-code).
- **xdist.** `-n 2` gives the same codes, except for the collection error above and `pytest.exit` with return code 0 or
  1 inside a test. For those two, pytest-xdist itself crashes (an `INTERNALERROR`) and exits 3, with or without
  `--gremlins`. This is pytest-xdist behavior that pytest-gremlins does not promise. A fixed pytest-xdist release may
  change it, and when it does the contract row is updated without an upgrade note.

## Contract tests

`tests/plugin/test_exit_code_contract.py` keeps the table honest:

- `DescribeExitCodeContract` runs a real `pytest --gremlins` in a child process for each row's path (a passing run,
  survivors, an all-errored run, the completeness gate, each pardon gate, a failing baseline, a collection error, an
  aborted baseline, no tests collected, an invalid option, a removed executor, an interrupted baseline,
  `pytest.exit` in the baseline with return codes 0, 1, 2 and 4, `--collect-only` and a
  `conftest.py` that fails to import). It runs each path with the terminal reporter on and off, and serially and with
  `-n 2`. `it_exits_with_the_pinned_code` asserts the exact exit code. `it_says_why_it_exited_in_its_output`
  asserts that each path that prints a reason (a skipped mutation run included) prints it, with the terminal
  reporter on and off, so a row cannot pass on the right code from the wrong path.

A change to the expected value in any row of that test is a contract change. So is a new exit path: add a row for it
here and in the table above.
