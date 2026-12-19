"""Tests for how the Stryker export treats a failed or partial run.

Findings that decide the export (checked 2026-12-18 against mutation-testing-elements at
``083117c6ca047b114683ae86cf05b13fac9af9c2``):

- The report schema (``packages/report-schema/src/mutation-testing-report-schema.json``) has no ``mutationScore``
  field. Its required keys are ``schemaVersion``, ``thresholds`` and ``files``; ``config`` is free-form.
- Consumers compute the score. ``packages/metrics/src/calculateMetrics.ts`` divides ``killed + timeout`` by
  ``totalValid = killed + timeout + survived + noCoverage``. ``RuntimeError`` and ``CompileError`` count as
  invalid and ``Ignored`` counts as neither, so none of them reach the denominator.
- When ``totalValid`` is 0 the score is ``NaN`` (``DEFAULT_SCORE``), not 0.

So a failed run, which exports every eligible gremlin as ``RuntimeError``, has no score for a Stryker consumer.
The export must not write 0 where Stryker would show nothing.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore
from pytest_gremlins.reporting.stryker_export import StrykerExporter

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult


@pytest.fixture(autouse=True)
def _no_source_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('pytest_gremlins.reporting.stryker_export.read_source', lambda _path: '')


def _stryker_total_valid(report: dict[str, dict[str, dict[str, list[dict[str, str]]]]]) -> int:
    """Stryker's ``totalValid``: Killed, Timeout, Survived and NoCoverage mutants; not RuntimeError or Ignored."""
    valid_statuses = {'Killed', 'Timeout', 'Survived', 'NoCoverage'}
    return sum(
        1 for file in report['files'].values() for mutant in file['mutants'] if mutant['status'] in valid_statuses
    )


@pytest.fixture
def failed_score(make_result: MakeResult) -> MutationScore:
    results = [
        make_result(GremlinResultStatus.ERROR),
        make_result(GremlinResultStatus.ERROR),
        make_result(GremlinResultStatus.ERROR),
    ]
    return MutationScore.from_results(results)


@pytest.fixture
def partial_score(make_result: MakeResult) -> MutationScore:
    results = [
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.SURVIVED),
        make_result(GremlinResultStatus.ERROR),
    ]
    return MutationScore.from_results(results)


@pytest.fixture
def complete_score(make_result: MakeResult) -> MutationScore:
    results = [
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.ZAPPED),
        make_result(GremlinResultStatus.SURVIVED),
    ]
    return MutationScore.from_results(results)


@pytest.mark.small
class DescribeStrykerFailedRun:
    """A failed run has no score in the export, matching what a Stryker consumer computes."""

    def it_exports_every_eligible_gremlin_as_a_runtime_error(self, failed_score: MutationScore) -> None:
        report = json.loads(StrykerExporter().to_json(failed_score))

        assert [m['status'] for f in report['files'].values() for m in f['mutants']] == ['RuntimeError'] * 3

    def it_leaves_a_consumer_with_no_valid_mutants_so_stryker_computes_no_score(
        self, failed_score: MutationScore
    ) -> None:
        report = json.loads(StrykerExporter().to_json(failed_score))

        assert _stryker_total_valid(report) == 0

    def it_embeds_no_score_instead_of_zero(self, failed_score: MutationScore) -> None:
        report = json.loads(StrykerExporter().to_json(failed_score))

        assert report['config']['pytestGremlins']['mutationScore'] is None

    def it_embeds_the_evaluation_that_explains_the_missing_score(self, failed_score: MutationScore) -> None:
        report = json.loads(StrykerExporter().to_json(failed_score))

        assert report['config']['pytestGremlins']['evaluation'] == {
            'status': 'failed',
            'eligible': 3,
            'evaluated': 0,
            'completeness': 0.0,
        }

    def it_writes_a_null_score_in_the_score_only_format(self, failed_score: MutationScore) -> None:
        data = json.loads(StrykerExporter().to_score_only_json(failed_score))

        assert data == {'mutationScore': None}


@pytest.mark.small
class DescribeStrykerPartialRun:
    """A partial run keeps its conservative score and carries its completeness."""

    def it_keeps_the_conservative_score(self, partial_score: MutationScore) -> None:
        report = json.loads(StrykerExporter().to_json(partial_score))

        assert report['config']['pytestGremlins']['mutationScore'] == 50.0

    def it_embeds_the_completeness(self, partial_score: MutationScore) -> None:
        report = json.loads(StrykerExporter().to_json(partial_score))

        assert report['config']['pytestGremlins']['evaluation'] == {
            'status': 'partial',
            'eligible': 4,
            'evaluated': 3,
            'completeness': 75.0,
        }

    def it_keeps_the_score_in_the_score_only_format(self, partial_score: MutationScore) -> None:
        data = json.loads(StrykerExporter().to_score_only_json(partial_score))

        assert data['mutationScore'] == 50.0


@pytest.mark.small
class DescribeStrykerCompleteRun:
    """A complete run exports its score with full completeness."""

    def it_embeds_the_score(self, complete_score: MutationScore) -> None:
        report = json.loads(StrykerExporter().to_json(complete_score))

        assert report['config']['pytestGremlins']['mutationScore'] == 75.0

    def it_embeds_full_completeness(self, complete_score: MutationScore) -> None:
        report = json.loads(StrykerExporter().to_json(complete_score))

        assert report['config']['pytestGremlins']['evaluation'] == {
            'status': 'complete',
            'eligible': 4,
            'evaluated': 4,
            'completeness': 100.0,
        }

    def it_writes_the_score_in_the_score_only_format(self, complete_score: MutationScore) -> None:
        data = json.loads(StrykerExporter().to_score_only_json(complete_score))

        assert data == {'mutationScore': 75.0}

    def it_writes_a_score_between_0_and_100_that_the_dashboard_accepts(self, complete_score: MutationScore) -> None:
        score = json.loads(StrykerExporter().to_score_only_json(complete_score))['mutationScore']

        assert 0 <= score <= 100


@pytest.mark.small
class DescribeStrykerRunWithNothingEligible:
    """A run with nothing eligible has no score, so it exports null like a failed run."""

    def it_embeds_a_null_score_for_an_empty_run(self) -> None:
        report = json.loads(StrykerExporter().to_json(MutationScore.from_results([])))

        assert report['config']['pytestGremlins']['mutationScore'] is None

    def it_writes_a_null_score_in_the_score_only_format_for_an_empty_run(self) -> None:
        data = json.loads(StrykerExporter().to_score_only_json(MutationScore.from_results([])))

        assert data == {'mutationScore': None}

    def it_embeds_no_eligible_gremlins_and_no_completeness_for_an_empty_run(self) -> None:
        report = json.loads(StrykerExporter().to_json(MutationScore.from_results([])))

        assert report['config']['pytestGremlins']['evaluation'] == {
            'status': 'no_eligible_gremlins',
            'eligible': 0,
            'evaluated': 0,
            'completeness': None,
        }
