"""Contract tests for the JSON report schema.

The schema at ``src/pytest_gremlins/reporting/schema/report.schema.json`` is the published contract for what
``--gremlin-report=json`` writes. These tests keep the schema, the reporter and the ``JsonReport`` TypedDicts in step:
a field renamed, added or removed in any one of them without the others fails here, and so does a schema edit that
does not bump ``x-schema-version``. See ``docs/guide/report-schema.md``.
"""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import json
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
    NotRequired,
    cast,
    get_origin,
    get_type_hints,
)

import jsonschema  # jsonschema ships no type information
import pytest

import pytest_gremlins
from pytest_gremlins.reporting.json_reporter import JsonReporter
from pytest_gremlins.reporting.results import (
    TIMEOUT_NOT_CONFIRMED_PREFIX,
    GremlinResultStatus,
)
from pytest_gremlins.reporting.score import (
    EvaluationStatus,
    MutationScore,
)
from pytest_gremlins.reporting.types import (
    JsonFileStats,
    JsonReport,
    JsonResultEntry,
    JsonSummary,
    JsonTimeoutWarning,
)

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult

SCHEMA_PATH = Path(pytest_gremlins.__file__).parent / 'reporting' / 'schema' / 'report.schema.json'
SCHEMA: dict[str, Any] = json.loads(SCHEMA_PATH.read_text())  # Any: arbitrary JSON Schema document

PINNED_SCHEMA_DIGESTS = {
    1: '4827f08db7e5536248fd110142bb6c166f661ad0f1d642ae7463b4ac78cc7e48',  # pragma: allowlist secret
}

Scenario = Callable[['MakeResult'], tuple[MutationScore, 'dict[str, str] | None']]


def _digest(schema: dict[str, Any]) -> str:
    canonical = json.dumps(schema, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _report(score: MutationScore, skipped_files: dict[str, str] | None = None) -> JsonReport:
    return cast('JsonReport', json.loads(JsonReporter().to_json(score, skipped_files=skipped_files)))


def _all_zapped_report_data(make_result: MakeResult) -> dict[str, Any]:
    return json.loads(JsonReporter().to_json(_all_zapped(make_result)[0]))


def _validate(instance: object) -> None:
    jsonschema.Draft202012Validator(SCHEMA).validate(instance)


def _schema_object(name: str) -> dict[str, Any]:
    return SCHEMA if name == 'report' else SCHEMA['$defs'][name]


def _typed_dict_keys(typed_dict: type) -> tuple[set[str], set[str]]:
    """Return the (required, optional) keys of a TypedDict.

    ``__required_keys__`` cannot be used here: types.py has postponed annotations, and before Python 3.14 a
    ``NotRequired`` written as a string is not recognized, so every key would read as required.
    """
    hints = get_type_hints(typed_dict, include_extras=True)
    optional = {key for key, hint in hints.items() if get_origin(hint) is NotRequired}
    return set(hints) - optional, optional


def _all_zapped(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    results = [
        make_result(GremlinResultStatus.ZAPPED, killing_test='test_a', execution_time_ms=12.5),
        make_result(GremlinResultStatus.ZAPPED, file_path='b.py', killing_test='test_b'),
    ]
    return MutationScore.from_results(results), None


def _with_survivors(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    results = [
        make_result(GremlinResultStatus.ZAPPED, killing_test='test_a'),
        make_result(GremlinResultStatus.SURVIVED, file_path='b.py', selected_tests=['tests/test_b.py::test_b']),
    ]
    return MutationScore.from_results(results), None


def _with_confirmed_timeout(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    return MutationScore.from_results([make_result(GremlinResultStatus.TIMEOUT)]), None


def _partially_errored(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    results = [
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.ERROR, error_output='SyntaxError: boom'),
    ]
    return MutationScore.from_results(results), None


def _all_errored(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    return MutationScore.from_results([make_result(GremlinResultStatus.ERROR)]), None


def _with_pardoned(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.PARDONED)]
    return MutationScore.from_results(results), None


def _all_pardoned(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    return MutationScore.from_results([make_result(GremlinResultStatus.PARDONED)]), None


def _zero_gremlins(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:  # noqa: ARG001
    return MutationScore.from_results([]), None


def _with_timeout_warning(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    downgraded = make_result(GremlinResultStatus.ERROR, error_output=f'{TIMEOUT_NOT_CONFIRMED_PREFIX} slow tests')
    return MutationScore.from_results([downgraded], mutant_timeout=10), None


def _with_timeout_warning_and_unknown_limit(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    downgraded = make_result(GremlinResultStatus.ERROR, error_output=f'{TIMEOUT_NOT_CONFIRMED_PREFIX} slow tests')
    return MutationScore.from_results([downgraded]), None


def _with_skipped_files(make_result: MakeResult) -> tuple[MutationScore, dict[str, str] | None]:
    skipped = {'src/broken.py': 'SyntaxError: invalid syntax'}
    return MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)]), skipped


SCENARIOS = [
    pytest.param(_all_zapped, EvaluationStatus.COMPLETE, id='all_zapped'),
    pytest.param(_with_survivors, EvaluationStatus.COMPLETE, id='survivors'),
    pytest.param(_with_confirmed_timeout, EvaluationStatus.COMPLETE, id='confirmed_timeout'),
    pytest.param(_partially_errored, EvaluationStatus.PARTIAL, id='partially_errored'),
    pytest.param(_all_errored, EvaluationStatus.FAILED, id='all_errored'),
    pytest.param(_with_pardoned, EvaluationStatus.COMPLETE, id='pardoned'),
    pytest.param(_all_pardoned, EvaluationStatus.NO_ELIGIBLE_GREMLINS, id='all_pardoned'),
    pytest.param(_zero_gremlins, EvaluationStatus.NO_ELIGIBLE_GREMLINS, id='zero_gremlins'),
    pytest.param(_with_timeout_warning, EvaluationStatus.FAILED, id='timeout_warning'),
    pytest.param(_with_timeout_warning_and_unknown_limit, EvaluationStatus.FAILED, id='timeout_warning_unknown_limit'),
    pytest.param(_with_skipped_files, EvaluationStatus.COMPLETE, id='skipped_files'),
]


@pytest.mark.small
class DescribeReporterOutput:
    @pytest.mark.parametrize(('scenario', 'expected_status'), SCENARIOS)
    def it_validates_a_report_the_reporter_wrote(
        self, make_result: MakeResult, scenario: Scenario, expected_status: EvaluationStatus
    ) -> None:
        score, skipped_files = scenario(make_result)

        report = _report(score, skipped_files)

        _validate(report)
        assert report['summary']['evaluation_status'] == expected_status.value

    def it_covers_every_evaluation_status(self) -> None:
        covered = {param.values[1] for param in SCENARIOS}

        assert covered == set(EvaluationStatus)

    def it_validates_a_result_with_every_optional_field(self, make_result: MakeResult) -> None:
        result = make_result(
            GremlinResultStatus.ERROR,
            killing_test='test_a',
            execution_time_ms=1.5,
            error_output='boom',
            selected_tests=['tests/test_a.py::test_a'],
        )

        report = _report(MutationScore.from_results([result]))

        _validate(report)
        required, optional = _typed_dict_keys(JsonResultEntry)
        assert set(report['results'][0]) == required | optional

    def it_writes_the_timeout_warning_when_timeouts_were_downgraded(self, make_result: MakeResult) -> None:
        score, _ = _with_timeout_warning(make_result)

        report = _report(score)

        assert set(report['timeout_warning']) == {'downgraded', 'mutant_timeout', 'message'}
        assert (report['timeout_warning']['downgraded'], report['timeout_warning']['mutant_timeout']) == (1, 10)

    def it_writes_a_null_mutant_timeout_when_the_limit_is_unknown(self, make_result: MakeResult) -> None:
        score, _ = _with_timeout_warning_and_unknown_limit(make_result)

        report = _report(score)

        _validate(report)
        assert report['timeout_warning']['mutant_timeout'] is None

    def it_writes_the_skipped_files_when_there_are_any(self, make_result: MakeResult) -> None:
        score, skipped_files = _with_skipped_files(make_result)

        report = _report(score, skipped_files)

        assert report['skipped_files'] == skipped_files


@pytest.mark.small
class DescribeSchemaStrictness:
    def it_is_a_valid_draft_2020_12_schema(self) -> None:
        jsonschema.Draft202012Validator.check_schema(SCHEMA)

    def it_rejects_an_extra_top_level_key(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report['version'] = 1

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('additionalProperties', [])

    def it_rejects_an_extra_key_in_the_summary(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report['summary']['extra'] = 1

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('additionalProperties', ['summary'])

    @pytest.mark.parametrize('key', ['summary', 'files', 'results'])
    def it_rejects_a_report_missing_a_required_top_level_key(self, make_result: MakeResult, key: str) -> None:
        report = _all_zapped_report_data(make_result)
        del report[key]

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('required', [])

    def it_rejects_a_summary_missing_a_required_key(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        del report['summary']['evaluation_status']

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('required', ['summary'])

    def it_rejects_an_unknown_evaluation_status(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report['summary']['evaluation_status'] = 'mostly'

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('enum', ['summary', 'evaluation_status'])

    def it_rejects_an_unknown_result_status(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report['results'][0]['status'] = 'vanquished'

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('enum', ['results', 0, 'status'])

    def it_rejects_a_negative_count(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report['summary']['survived'] = -1

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('minimum', ['summary', 'survived'])

    def it_rejects_a_null_optional_result_field(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report['results'][0]['killing_test'] = None

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('type', ['results', 0, 'killing_test'])

    @pytest.mark.parametrize('schema_name', ['summary', 'file_stats'])
    def it_lists_every_evaluation_status_the_code_can_produce(self, schema_name: str) -> None:
        schema_evaluation_statuses = SCHEMA['$defs'][schema_name]['properties']['evaluation_status']['enum']

        assert set(schema_evaluation_statuses) == {status.value for status in EvaluationStatus}

    def it_lists_every_result_status_the_code_can_produce(self) -> None:
        schema_result_statuses = SCHEMA['$defs']['result']['properties']['status']['enum']

        assert set(schema_result_statuses) == {status.value for status in GremlinResultStatus}


@pytest.mark.small
class DescribeSchemaVersionGuard:
    def it_declares_the_schema_version_as_an_integer(self) -> None:
        assert isinstance(SCHEMA['x-schema-version'], int)

    def it_names_the_version_in_the_id(self) -> None:
        assert SCHEMA['$id'].endswith(f'report.v{SCHEMA["x-schema-version"]}.json')

    def it_pins_a_digest_for_the_declared_version(self) -> None:
        version = SCHEMA['x-schema-version']

        assert version in PINNED_SCHEMA_DIGESTS, (
            f'x-schema-version is {version} but PINNED_SCHEMA_DIGESTS has no entry for it. '
            f'Add {{{version}: {_digest(SCHEMA)!r}}} to PINNED_SCHEMA_DIGESTS in this module.'
        )

    def it_changes_the_version_whenever_the_schema_content_changes(self) -> None:
        version = SCHEMA['x-schema-version']

        assert _digest(SCHEMA) == PINNED_SCHEMA_DIGESTS.get(version), (
            f'The JSON report schema changed but x-schema-version is still {version}. To change the report '
            f'contract: (1) bump x-schema-version (and the version in $id) in {SCHEMA_PATH.name}; '
            f'(2) add the new version with digest {_digest(SCHEMA)!r} to PINNED_SCHEMA_DIGESTS in this module, '
            f'keeping the old entries; (3) write an "### Upgrade notes" bullet in CHANGELOG.md describing the '
            f'change. If the edit was a mistake, revert it.'
        )


@pytest.mark.small
class DescribeTypedDictDrift:
    @pytest.mark.parametrize(
        ('schema_name', 'typed_dict'),
        [
            pytest.param('report', JsonReport, id='report'),
            pytest.param('summary', JsonSummary, id='summary'),
            pytest.param('file_stats', JsonFileStats, id='file_stats'),
            pytest.param('result', JsonResultEntry, id='result'),
            pytest.param('timeout_warning', JsonTimeoutWarning, id='timeout_warning'),
        ],
    )
    def it_lists_the_same_keys_as_the_typed_dict(self, schema_name: str, typed_dict: type) -> None:
        schema_object = _schema_object(schema_name)
        required, optional = _typed_dict_keys(typed_dict)

        schema_required = set(schema_object['required'])
        schema_optional = set(schema_object['properties']) - schema_required

        assert (schema_required, schema_optional) == (required, optional)

    @pytest.mark.parametrize('schema_name', ['report', 'summary', 'file_stats', 'result', 'timeout_warning'])
    def it_forbids_additional_properties_on_every_object(self, schema_name: str) -> None:
        assert _schema_object(schema_name)['additionalProperties'] is False
