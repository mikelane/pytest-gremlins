"""Contract tests for the JSON report schema.

The schema at ``src/pytest_gremlins/reporting/schema/report.schema.json`` is the published contract for what
``--gremlin-report=json`` writes. These tests keep the schema, the reporter and the ``JsonReport`` TypedDicts in step:
a field renamed, added or removed in any one of them without the others fails here, and so does a schema edit that
does not bump ``x-schema-version``. See ``docs/guide/report-schema.md``.
"""

from __future__ import annotations

from collections.abc import (
    Callable,
    Sequence,
)
import hashlib
import json
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    NotRequired,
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
from tests.json_documents import (
    json_list,
    json_object,
)

if TYPE_CHECKING:
    from tests.json_documents import JsonObject
    from tests.reporting.fixture_types import MakeResult

SCHEMA_PATH = Path(pytest_gremlins.__file__).parent / 'reporting' / 'schema' / 'report.schema.json'

PINNED_SCHEMA_DIGESTS = {
    1: '60d8dfbe5262b6faad23db7976f4431e865cadc5288b4787f0101be731e7eab9',  # pragma: allowlist secret
}


def _rebuilt(node: object, path: Sequence[str | int], change: Callable[[object], object]) -> object:
    """Return a copy of ``node`` with ``change`` applied to the value at ``path``; ``node`` itself is left alone."""
    if not path:
        return change(node)
    head, *rest = path
    if isinstance(head, int):
        items = json_list(node)
        items[head] = _rebuilt(items[head], rest, change)
        return items
    mapping = json_object(node)
    mapping[head] = _rebuilt(mapping[head], rest, change)
    return mapping


def _with_value(report: JsonObject, path: Sequence[str | int], value: object) -> JsonObject:
    *parent, key = path

    def assign(node: object) -> object:
        mapping = json_object(node)
        mapping[str(key)] = value
        return mapping

    return json_object(_rebuilt(report, parent, assign))


def _without(report: JsonObject, path: Sequence[str | int]) -> JsonObject:
    *parent, key = path

    def remove(node: object) -> object:
        mapping = json_object(node)
        del mapping[str(key)]
        return mapping

    return json_object(_rebuilt(report, parent, remove))


SCHEMA = json_object(json.loads(SCHEMA_PATH.read_text()))
SCHEMA_VERSION = SCHEMA['x-schema-version']

Scenario = Callable[['MakeResult'], tuple[MutationScore, 'dict[str, str] | None']]


def _digest(schema: JsonObject) -> str:
    canonical = json.dumps(schema, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _report(score: MutationScore, skipped_files: dict[str, str] | None = None) -> JsonObject:
    return json_object(json.loads(JsonReporter().to_json(score, skipped_files=skipped_files)))


def _all_zapped_report_data(make_result: MakeResult) -> JsonObject:
    return json_object(json.loads(JsonReporter().to_json(_all_zapped(make_result)[0])))


def _validate(instance: object) -> None:
    jsonschema.Draft202012Validator(SCHEMA).validate(instance)


def _schema_object(name: str) -> JsonObject:
    return SCHEMA if name == 'report' else json_object(json_object(SCHEMA['$defs'])[name])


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
        assert json_object(report['summary'])['evaluation_status'] == expected_status.value

    @pytest.mark.parametrize(('scenario', 'expected_status'), SCENARIOS)
    def it_writes_the_schema_version_in_every_report(
        self,
        make_result: MakeResult,
        scenario: Scenario,
        expected_status: EvaluationStatus,  # noqa: ARG002
    ) -> None:
        score, skipped_files = scenario(make_result)

        report = _report(score, skipped_files)

        assert report['schema_version'] == SCHEMA_VERSION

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
        assert set(json_object(json_list(report['results'])[0])) == required | optional

    def it_writes_the_timeout_warning_when_timeouts_were_downgraded(self, make_result: MakeResult) -> None:
        score, _ = _with_timeout_warning(make_result)

        report = _report(score)

        warning = json_object(report['timeout_warning'])
        assert set(warning) == {'downgraded', 'mutant_timeout', 'message'}
        assert (warning['downgraded'], warning['mutant_timeout']) == (1, 10)

    def it_writes_a_null_mutant_timeout_when_the_limit_is_unknown(self, make_result: MakeResult) -> None:
        score, _ = _with_timeout_warning_and_unknown_limit(make_result)

        report = _report(score)

        _validate(report)
        assert json_object(report['timeout_warning'])['mutant_timeout'] is None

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
        report = _with_value(report, ['version'], 1)

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('additionalProperties', [])

    def it_rejects_an_extra_key_in_the_summary(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report = _with_value(report, ['summary', 'extra'], 1)

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('additionalProperties', ['summary'])

    def it_rejects_a_report_missing_the_schema_version(self, make_result: MakeResult) -> None:
        report = _without(_all_zapped_report_data(make_result), ['schema_version'])

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('required', [])

    @pytest.mark.parametrize(('value', 'validator'), [(2, 'const'), (0, 'const'), ('1', 'type')])
    def it_rejects_a_report_with_a_different_schema_version(
        self, make_result: MakeResult, value: object, validator: str
    ) -> None:
        report = _with_value(_all_zapped_report_data(make_result), ['schema_version'], value)

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == (validator, ['schema_version'])

    @pytest.mark.parametrize('key', ['summary', 'files', 'results'])
    def it_rejects_a_report_missing_a_required_top_level_key(self, make_result: MakeResult, key: str) -> None:
        report = _all_zapped_report_data(make_result)
        report = _without(report, [key])

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('required', [])

    def it_rejects_a_summary_missing_a_required_key(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report = _without(report, ['summary', 'evaluation_status'])

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('required', ['summary'])

    def it_rejects_an_unknown_evaluation_status(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report = _with_value(report, ['summary', 'evaluation_status'], 'mostly')

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('enum', ['summary', 'evaluation_status'])

    def it_rejects_an_unknown_result_status(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report = _with_value(report, ['results', 0, 'status'], 'vanquished')

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('enum', ['results', 0, 'status'])

    def it_rejects_a_negative_count(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report = _with_value(report, ['summary', 'survived'], -1)

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('minimum', ['summary', 'survived'])

    def it_rejects_a_null_optional_result_field(self, make_result: MakeResult) -> None:
        report = _all_zapped_report_data(make_result)
        report = _with_value(report, ['results', 0, 'killing_test'], None)

        with pytest.raises(jsonschema.ValidationError) as excinfo:
            _validate(report)

        assert (excinfo.value.validator, list(excinfo.value.path)) == ('type', ['results', 0, 'killing_test'])

    @pytest.mark.parametrize('schema_name', ['summary', 'file_stats'])
    def it_lists_every_evaluation_status_the_code_can_produce(self, schema_name: str) -> None:
        definition = _schema_object(schema_name)
        evaluation_status = json_object(json_object(definition['properties'])['evaluation_status'])
        schema_evaluation_statuses = json_list(evaluation_status['enum'])

        assert set(schema_evaluation_statuses) == {status.value for status in EvaluationStatus}

    def it_lists_every_result_status_the_code_can_produce(self) -> None:
        status = json_object(json_object(_schema_object('result')['properties'])['status'])
        schema_result_statuses = json_list(status['enum'])

        assert set(schema_result_statuses) == {status.value for status in GremlinResultStatus}


@pytest.mark.small
class DescribeSchemaVersionGuard:
    def it_declares_the_schema_version_as_an_integer(self) -> None:
        assert isinstance(SCHEMA_VERSION, int)

    def it_pins_the_report_version_const_to_the_schema_version(self) -> None:
        version_property = json_object(json_object(SCHEMA['properties'])['schema_version'])

        assert version_property['const'] == SCHEMA_VERSION

    def it_names_the_version_in_the_id(self) -> None:
        assert str(SCHEMA['$id']).endswith(f'report.v{SCHEMA_VERSION}.json')

    def it_pins_a_digest_for_the_declared_version(self) -> None:
        version = SCHEMA_VERSION

        assert version in PINNED_SCHEMA_DIGESTS, (
            f'x-schema-version is {version} but PINNED_SCHEMA_DIGESTS has no entry for it. '
            f'Add {{{version}: {_digest(SCHEMA)!r}}} to PINNED_SCHEMA_DIGESTS in this module.'
        )

    def it_changes_the_version_whenever_the_schema_content_changes(self) -> None:
        version = SCHEMA_VERSION

        assert _digest(SCHEMA) == PINNED_SCHEMA_DIGESTS.get(version) if isinstance(version, int) else None, (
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

        schema_required = set(json_list(schema_object['required']))
        schema_optional = set(json_object(schema_object['properties'])) - schema_required

        assert (schema_required, schema_optional) == (required, optional)

    @pytest.mark.parametrize('schema_name', ['report', 'summary', 'file_stats', 'result', 'timeout_warning'])
    def it_forbids_additional_properties_on_every_object(self, schema_name: str) -> None:
        assert _schema_object(schema_name)['additionalProperties'] is False
