"""Tests for evaluation completeness on MutationScore."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import (
    EvaluationStatus,
    MutationScore,
)

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult


@pytest.mark.small
class DescribeEvaluationCounts:
    """Tests for eligible and evaluated counts."""

    def it_excludes_pardoned_from_eligible(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.PARDONED)]
        score = MutationScore.from_results(results)
        assert score.eligible == 1

    def it_counts_zapped_survived_and_timeout_as_evaluated(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
            make_result(GremlinResultStatus.TIMEOUT),
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.PARDONED),
        ]
        score = MutationScore.from_results(results)
        assert score.evaluated == 3


@pytest.mark.small
class DescribeAllErroredRun:
    """A run where every gremlin errored tested nothing."""

    def it_has_no_evaluated_gremlins(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ERROR) for _ in range(4)])
        assert score.evaluated == 0

    def it_has_no_evaluated_score(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ERROR) for _ in range(4)])
        assert score.evaluated_score is None

    def it_has_zero_completeness(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ERROR) for _ in range(4)])
        assert score.completeness == 0.0

    def it_has_failed_status(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ERROR) for _ in range(4)])
        assert score.evaluation_status is EvaluationStatus.FAILED

    def it_keeps_the_conservative_percentage_at_zero(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ERROR) for _ in range(4)])
        assert score.percentage == 0.0


@pytest.mark.small
class DescribeAllSurvivedRun:
    """A run where tests caught nothing is complete, with a real zero score."""

    def it_has_an_evaluated_score_of_zero(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.SURVIVED) for _ in range(3)])
        assert score.evaluated_score == 0.0

    def it_is_complete(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.SURVIVED) for _ in range(3)])
        assert score.evaluation_status is EvaluationStatus.COMPLETE

    def it_has_full_completeness(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.SURVIVED) for _ in range(3)])
        assert score.completeness == 100.0


@pytest.mark.small
class DescribePartialRun:
    """A run where half the gremlins errored."""

    @staticmethod
    def half_errored(make_result: MakeResult) -> MutationScore:
        results = [make_result(GremlinResultStatus.ERROR) for _ in range(5)]
        results += [make_result(GremlinResultStatus.ZAPPED) for _ in range(4)]
        results += [make_result(GremlinResultStatus.SURVIVED)]
        return MutationScore.from_results(results)

    def it_reports_completeness(self, make_result: MakeResult) -> None:
        assert self.half_errored(make_result).completeness == 50.0

    def it_reports_the_score_among_evaluated_gremlins(self, make_result: MakeResult) -> None:
        assert self.half_errored(make_result).evaluated_score == 80.0

    def it_keeps_the_conservative_percentage(self, make_result: MakeResult) -> None:
        assert self.half_errored(make_result).percentage == 40.0

    def it_has_partial_status(self, make_result: MakeResult) -> None:
        assert self.half_errored(make_result).evaluation_status is EvaluationStatus.PARTIAL


@pytest.mark.small
class DescribeTimeoutsInEvaluation:
    """Confirmed timeouts are detections; downgraded ones are errors."""

    def it_counts_a_confirmed_timeout_as_an_evaluated_detection(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [make_result(GremlinResultStatus.TIMEOUT), make_result(GremlinResultStatus.SURVIVED)]
        )
        assert score.evaluated_score == 50.0

    def it_counts_a_downgraded_timeout_as_an_error(self, make_result: MakeResult) -> None:
        downgraded = make_result(GremlinResultStatus.ERROR)
        score = MutationScore.from_results([downgraded, make_result(GremlinResultStatus.ZAPPED)])
        assert score.completeness == 50.0


@pytest.mark.small
class DescribePardonsInEvaluation:
    """Pardons are outside the eligible set."""

    def it_leaves_completeness_unchanged_by_pardons(self, make_result: MakeResult) -> None:
        base = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.ERROR)]
        pardoned = [*base, make_result(GremlinResultStatus.PARDONED)]
        assert MutationScore.from_results(pardoned).completeness == MutationScore.from_results(base).completeness

    def it_leaves_status_unchanged_by_pardons(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.PARDONED)]
        assert MutationScore.from_results(results).evaluation_status is EvaluationStatus.COMPLETE


@pytest.mark.small
class DescribeNoEligibleGremlins:
    """Nothing eligible means no percentages at all."""

    def it_reports_no_eligible_status_for_an_empty_run(self) -> None:
        assert MutationScore.from_results([]).evaluation_status is EvaluationStatus.NO_ELIGIBLE_GREMLINS

    def it_reports_no_eligible_status_when_all_are_pardoned(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.PARDONED) for _ in range(2)])
        assert score.evaluation_status is EvaluationStatus.NO_ELIGIBLE_GREMLINS

    def it_has_no_completeness(self) -> None:
        assert MutationScore.from_results([]).completeness is None

    def it_has_no_evaluated_score(self) -> None:
        assert MutationScore.from_results([]).evaluated_score is None


@pytest.mark.small
class DescribeEvaluationStatusValues:
    """The status serializes to stable strings."""

    @pytest.mark.parametrize(
        ('status', 'text'),
        [
            (EvaluationStatus.NO_ELIGIBLE_GREMLINS, 'no_eligible_gremlins'),
            (EvaluationStatus.FAILED, 'failed'),
            (EvaluationStatus.PARTIAL, 'partial'),
            (EvaluationStatus.COMPLETE, 'complete'),
        ],
    )
    def it_uses_the_documented_string(self, status: EvaluationStatus, text: str) -> None:
        assert status.value == text


@pytest.mark.small
class DescribeByFileEvaluation:
    """Per-file scores carry the same semantics."""

    def it_evaluates_each_file_on_its_own(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ERROR, file_path='a.py'),
            make_result(GremlinResultStatus.ZAPPED, file_path='b.py'),
        ]
        by_file = MutationScore.from_results(results).by_file()
        assert (by_file['a.py'].evaluation_status, by_file['b.py'].evaluation_status) == (
            EvaluationStatus.FAILED,
            EvaluationStatus.COMPLETE,
        )
