# JSON Report Schema

The [JSON report](reports.md#json-report) has a published JSON Schema. Tools that read the report can validate it
before trusting a single field, and pytest-gremlins tests every report shape it writes against the same schema.

## Where the schema lives

| Where | Path |
|-------|------|
| Source tree | `src/pytest_gremlins/reporting/schema/report.schema.json` |
| Installed wheel | `pytest_gremlins/reporting/schema/report.schema.json` |

Load it from the installed package so the schema always matches the version that wrote the report:

```python
import json
from importlib.resources import files

schema = json.loads(files('pytest_gremlins.reporting.schema').joinpath('report.schema.json').read_text())
```

Validate a report with any JSON Schema draft 2020-12 validator, for example `jsonschema`:

```python
from pathlib import Path

import jsonschema

report = json.loads(Path('coverage/gremlins/gremlins.json').read_text())
jsonschema.validate(report, schema)
```

## Schema version

The schema carries its version in two places:

- `x-schema-version`: an integer, currently `1`.
- `$id`: `https://pytest-gremlins.readthedocs.io/schema/report.v1.json`. The `v1` follows `x-schema-version`.

Every report carries the same integer as a top-level `schema_version` field, so a consumer can read it from the
report and pick the schema that matches. The schema requires the field and allows only its own version.

The version goes up whenever the report's shape changes: a field added, removed or renamed, a type or allowed value
changed, or a field made optional or required. Each new version is announced in the changelog under
`### Upgrade notes`.

## What the schema guarantees

The schema is strict. Code that passes validation can rely on all of the following:

- **No unknown fields.** The top level, `summary`, each `files` entry, each `results` entry and `timeout_warning`
  reject any key the schema does not list.
- **Required fields are always present.** `summary`, `files` and `results` are always written. Every `summary` and
  `files` entry has all twelve count and score fields. Every result has `gremlin_id`, `file_path`, `line_number`,
  `status`, `operator` and `description`.
- **Optional fields are omitted, not null.** These keys appear only when they apply:

    | Key | Where | Written when |
    |-----|-------|--------------|
    | `skipped_files` | top level | a source file could not be instrumented |
    | `timeout_warning` | top level | a timeout was downgraded to an error |
    | `killing_test` | result | a killing test was recorded |
    | `error_output` | result | the gremlin's run produced error output |
    | `execution_time_ms` | result | a run time is known |
    | `selected_tests` | result | tests were selected for the gremlin |

- **Nullable fields are explicit.** Only `completeness`, `evaluated_score` (in `summary` and each `files` entry) and
  `timeout_warning.mutant_timeout` may be `null`.
- **Closed value sets.** `evaluation_status` is one of `no_eligible_gremlins`, `failed`, `partial` or `complete`.
  A result's `status` is one of `zapped`, `survived`, `timeout`, `error` or `pardoned`.
- **Counts are never negative.**

What each field means is in the [field reference](reports.md#field-reference).

## Changing the report

A change to the report's shape is a change to a public contract. Make all of these in the same pull request:

1. Change the reporter (`reporting/json_reporter.py`) and its types (`reporting/types.py`).
2. Change `report.schema.json` to match, and raise `x-schema-version` and the `v<N>` in `$id` together.
3. Add the new schema's SHA-256 digest to `PINNED_SCHEMA_DIGESTS` in the contract tests, under the new version.
4. Add an `### Upgrade notes` bullet to the next changelog entry.
5. Update the [field reference](reports.md#field-reference).

## Contract tests

`tests/reporting/test_report_schema_contract.py` keeps the schema honest:

- `DescribeReporterOutput` builds real reports with `JsonReporter`, covering every evaluation status, a result
  with every optional field, a timeout warning and skipped files, and validates each one against the schema. It also
  checks that a `null` `mutant_timeout` in the timeout warning is valid.
- `DescribeSchemaStrictness` checks that the schema rejects unknown keys, missing required keys, unknown status
  values, negative counts and `null` optional fields, and that its status lists match every value the code can
  produce.
- `DescribeSchemaVersionGuard` fails when the schema changes without a new `x-schema-version`: the digest of the
  schema's normalized JSON content (sorted keys, compact separators) must match the one pinned for its version, and
  `$id` must name the same version. The digest is not of the raw file, so `sha256sum` on the file will not match it.
- `DescribeTypedDictDrift` compares the schema's required and optional keys with the TypedDicts in
  `reporting/types.py`, so the types and the schema cannot drift apart.

The exit codes of a run have their own contract tests. See [Exit Codes](exit-codes.md#contract-tests).
