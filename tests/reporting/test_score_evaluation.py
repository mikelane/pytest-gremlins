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

    def it_has_zero_eligible_when_every_gremlin_is_pardoned(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.PARDONED) for _ in range(3)])
        assert score.eligible == 0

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

    def it_has_zero_evaluated_for_an_empty_run(self) -> None:
        assert MutationScore.from_results([]).evaluated == 0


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

    def it_keeps_the_percentage_at_zero(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.SURVIVED) for _ in range(3)])
        assert score.percentage == 0.0


@pytest.mark.small
class DescribeNonIntegerCompleteness:
    """Completeness and evaluated score are plain division, not rounded."""

    def it_reports_one_third_completeness_unrounded(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.ERROR),
        ]
        assert MutationScore.from_results(results).completeness == pytest.approx(100 / 3)

    def it_reports_two_thirds_evaluated_score_unrounded(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
        ]
        assert MutationScore.from_results(results).evaluated_score == pytest.approx(200 / 3)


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

    def it_counts_a_confirmed_timeout_toward_completeness(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.TIMEOUT)])
        assert (score.completeness, score.evaluated_score, score.evaluation_status) == (
            100.0,
            100.0,
            EvaluationStatus.COMPLETE,
        )

    def it_counts_a_downgraded_timeout_as_an_error_outside_the_evaluated_set(self, make_result: MakeResult) -> None:
        # A timeout that was downgraded after confirmation fails is recorded with the ERROR status.
        downgraded = make_result(GremlinResultStatus.ERROR)
        score = MutationScore.from_results([downgraded, make_result(GremlinResultStatus.ZAPPED)])
        assert (score.evaluated, score.completeness, score.evaluated_score) == (1, 50.0, 100.0)


@pytest.mark.small
class DescribePardonsInEvaluation:
    """Pardons are outside the eligible set."""

    def it_leaves_completeness_unchanged_by_pardons(self, make_result: MakeResult) -> None:
        base = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.ERROR)]
        pardoned = [*base, make_result(GremlinResultStatus.PARDONED)]
        assert MutationScore.from_results(pardoned).completeness == MutationScore.from_results(base).completeness

    def it_leaves_evaluated_score_unchanged_by_pardons(self, make_result: MakeResult) -> None:
        base = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.SURVIVED)]
        pardoned = [*base, make_result(GremlinResultStatus.PARDONED)]
        assert MutationScore.from_results(pardoned).evaluated_score == 50.0

    def it_keeps_a_complete_status_when_pardons_are_added(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.PARDONED)]
        assert MutationScore.from_results(results).evaluation_status is EvaluationStatus.COMPLETE

    def it_keeps_a_partial_status_when_pardons_are_added(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ERROR),
            make_result(GremlinResultStatus.PARDONED),
        ]
        assert MutationScore.from_results(results).evaluation_status is EvaluationStatus.PARTIAL

    def it_keeps_a_failed_status_when_pardons_are_added(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ERROR), make_result(GremlinResultStatus.PARDONED)]
        assert MutationScore.from_results(results).evaluation_status is EvaluationStatus.FAILED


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

    def it_has_no_completeness_when_all_are_pardoned(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.PARDONED) for _ in range(2)])
        assert score.completeness is None

    def it_has_no_evaluated_score_when_all_are_pardoned(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.PARDONED) for _ in range(2)])
        assert score.evaluated_score is None

    def it_keeps_the_percentage_at_zero_for_an_empty_run(self) -> None:
        assert MutationScore.from_results([]).percentage == 0.0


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

    @staticmethod
    def by_file(make_result: MakeResult) -> dict[str, MutationScore]:
        results = [
            make_result(GremlinResultStatus.ERROR, file_path='a.py'),
            make_result(GremlinResultStatus.ZAPPED, file_path='b.py'),
            make_result(GremlinResultStatus.ERROR, file_path='b.py'),
            make_result(GremlinResultStatus.SURVIVED, file_path='c.py'),
            make_result(GremlinResultStatus.PARDONED, file_path='c.py'),
            make_result(GremlinResultStatus.PARDONED, file_path='d.py'),
        ]
        return MutationScore.from_results(results).by_file()

    def it_marks_a_file_where_every_gremlin_errored_as_failed(self, make_result: MakeResult) -> None:
        file_score = self.by_file(make_result)['a.py']
        assert (file_score.evaluation_status, file_score.completeness, file_score.evaluated_score) == (
            EvaluationStatus.FAILED,
            0.0,
            None,
        )

    def it_marks_a_file_with_some_errors_as_partial(self, make_result: MakeResult) -> None:
        file_score = self.by_file(make_result)['b.py']
        assert (file_score.evaluation_status, file_score.completeness, file_score.evaluated_score) == (
            EvaluationStatus.PARTIAL,
            50.0,
            100.0,
        )

    def it_ignores_pardons_when_evaluating_a_file(self, make_result: MakeResult) -> None:
        file_score = self.by_file(make_result)['c.py']
        assert (file_score.eligible, file_score.evaluated, file_score.evaluation_status) == (
            1,
            1,
            EvaluationStatus.COMPLETE,
        )

    def it_marks_an_all_pardoned_file_as_having_no_eligible_gremlins(self, make_result: MakeResult) -> None:
        file_score = self.by_file(make_result)['d.py']
        assert (file_score.evaluation_status, file_score.completeness, file_score.evaluated_score) == (
            EvaluationStatus.NO_ELIGIBLE_GREMLINS,
            None,
            None,
        )

    def it_keeps_the_conservative_percentage_per_file(self, make_result: MakeResult) -> None:
        assert self.by_file(make_result)['b.py'].percentage == 50.0


@pytest.mark.small
class DescribeReportedScore:
    """The one rule for whether a run has a score to show."""

    def it_reports_the_percentage_of_a_complete_run(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.SURVIVED)]

        assert MutationScore.from_results(results).reported_score == 50.0

    def it_reports_the_conservative_percentage_of_a_partial_run(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED), make_result(GremlinResultStatus.ERROR)]

        assert MutationScore.from_results(results).reported_score == 50.0

    def it_reports_no_score_for_a_failed_run(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ERROR), make_result(GremlinResultStatus.ERROR)]

        assert MutationScore.from_results(results).reported_score is None

    def it_reports_no_score_when_no_gremlin_was_eligible(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.PARDONED, pardon_reason='generated code')]

        assert MutationScore.from_results(results).reported_score is None
