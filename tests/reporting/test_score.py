"""Tests for mutation score calculation."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.results import (
    TIMEOUT_NOT_CONFIRMED_PREFIX,
    GremlinResult,
    GremlinResultStatus,
)
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult


@pytest.mark.small
class DescribeMutationScore:
    """Tests for MutationScore dataclass."""

    def it_stores_total(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED) for _ in range(10)]
        score = MutationScore.from_results(results)
        assert score.total == 10

    def it_stores_zapped_count(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
        ]
        score = MutationScore.from_results(results)
        assert score.zapped == 2

    def it_stores_survived_count(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
            make_result(GremlinResultStatus.SURVIVED),
        ]
        score = MutationScore.from_results(results)
        assert score.survived == 2

    def it_stores_timeout_count(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.TIMEOUT),
            make_result(GremlinResultStatus.TIMEOUT),
        ]
        score = MutationScore.from_results(results)
        assert score.timeout == 2

    def it_stores_error_count(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ERROR),
        ]
        score = MutationScore.from_results(results)
        assert score.error == 1

    def it_stores_pardoned_count(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.PARDONED),
            make_result(GremlinResultStatus.PARDONED),
            make_result(GremlinResultStatus.ZAPPED),
        ]
        score = MutationScore.from_results(results)
        assert score.pardoned == 2


@pytest.mark.small
class DescribeMutationScorePercentage:
    """Tests for mutation score percentage calculation."""

    def it_scores_100_percent_when_all_are_zapped(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED) for _ in range(10)]
        score = MutationScore.from_results(results)
        assert score.percentage == 100.0

    def it_scores_0_percent_when_none_are_zapped(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.SURVIVED) for _ in range(10)]
        score = MutationScore.from_results(results)
        assert score.percentage == 0.0

    def it_scores_90_percent_for_the_mixed_results(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),  # 9 zapped
            make_result(GremlinResultStatus.SURVIVED),  # 1 survived
        ]
        score = MutationScore.from_results(results)
        assert score.percentage == 90.0

    def it_scores_0_percent_with_no_results(self) -> None:
        score = MutationScore.from_results([])
        assert score.percentage == 0.0

    def it_counts_a_timeout_as_zapped_in_the_percentage(self, make_result: MakeResult) -> None:
        """Timeouts count as zapped for score calculation (test caught something)."""
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.TIMEOUT),
            make_result(GremlinResultStatus.SURVIVED),
        ]
        score = MutationScore.from_results(results)
        # 2 out of 3 (zapped + timeout) = 66.67%
        assert score.percentage == pytest.approx(66.67, rel=0.01)

    def it_excludes_pardoned_gremlins_from_the_percentage_denominator(self, make_result: MakeResult) -> None:
        """Pardoned gremlins are excluded from the percentage denominator."""
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.PARDONED),
            make_result(GremlinResultStatus.PARDONED),
        ]
        score = MutationScore.from_results(results)
        # 2 zapped out of 2 effective (4 total - 2 pardoned) = 100.0%
        assert score.total == 4
        assert score.pardoned == 2
        assert score.percentage == 100.0


@pytest.mark.small
class DescribeMutationScoreByFile:
    """Tests for file-level score breakdown."""

    def it_returns_dict_keyed_by_file_path(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED, file_path='auth.py'),
            make_result(GremlinResultStatus.SURVIVED, file_path='utils.py'),
        ]
        score = MutationScore.from_results(results)
        file_scores = score.by_file()
        assert set(file_scores.keys()) == {'auth.py', 'utils.py'}

    def it_calculates_per_file_score(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED, file_path='auth.py'),
            make_result(GremlinResultStatus.ZAPPED, file_path='auth.py'),
            make_result(GremlinResultStatus.SURVIVED, file_path='utils.py'),
        ]
        score = MutationScore.from_results(results)
        file_scores = score.by_file()
        assert file_scores['auth.py'].percentage == 100.0
        assert file_scores['utils.py'].percentage == 0.0


@pytest.mark.small
class DescribeMutationScoreTopSurvivors:
    """Tests for getting top surviving gremlins."""

    def it_lists_only_survivors_as_top_survivors(self, make_result: MakeResult) -> None:
        results = [
            make_result(GremlinResultStatus.ZAPPED),
            make_result(GremlinResultStatus.SURVIVED),
            make_result(GremlinResultStatus.SURVIVED),
        ]
        score = MutationScore.from_results(results)
        survivors = score.top_survivors()
        assert len(survivors) == 2
        assert all(r.is_survived for r in survivors)

    def it_limits_the_number_of_top_survivors(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.SURVIVED) for _ in range(10)]
        score = MutationScore.from_results(results)
        survivors = score.top_survivors(limit=3)
        assert len(survivors) == 3

    def it_lists_no_top_survivors_when_none_survived(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED) for _ in range(5)]
        score = MutationScore.from_results(results)
        survivors = score.top_survivors()
        assert len(survivors) == 0


@pytest.mark.small
class DescribeMutationScoreWithDowngradedTimeouts:
    """A timeout downgraded to an error stays in the denominator and is reported."""

    @staticmethod
    def _downgraded(make_result: MakeResult) -> GremlinResult:
        return make_result(GremlinResultStatus.ERROR, error_output=f'{TIMEOUT_NOT_CONFIRMED_PREFIX} (3s) ...')

    def it_scores_nine_downgraded_timeouts_and_one_kill_as_ten_percent(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ZAPPED)] + [self._downgraded(make_result) for _ in range(9)]

        assert MutationScore.from_results(results, mutant_timeout=3).percentage == 10.0

    def it_counts_downgraded_timeouts(self, make_result: MakeResult) -> None:
        results = [
            self._downgraded(make_result),
            self._downgraded(make_result),
            make_result(GremlinResultStatus.TIMEOUT),
        ]

        assert MutationScore.from_results(results, mutant_timeout=3).downgraded_timeouts == 2

    def it_does_not_count_other_errors_as_downgraded_timeouts(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.ERROR, error_output='boom')]

        assert MutationScore.from_results(results, mutant_timeout=3).downgraded_timeouts == 0

    def it_has_no_warning_without_downgraded_timeouts(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)], mutant_timeout=3)

        assert score.timeout_warning is None

    def it_warns_with_the_count_the_timeout_and_the_option_to_raise_it(self, make_result: MakeResult) -> None:
        results = [self._downgraded(make_result), self._downgraded(make_result)]

        warning = MutationScore.from_results(results, mutant_timeout=3).timeout_warning

        assert warning is not None
        assert '2 timeouts' in warning
        assert 'half the 3s timeout' in warning
        assert '--gremlin-mutant-timeout' in warning
        assert '[tool.pytest-gremlins].mutant_timeout' in warning

    def it_uses_the_singular_for_one_downgraded_timeout(self, make_result: MakeResult) -> None:
        warning = MutationScore.from_results([self._downgraded(make_result)], mutant_timeout=3).timeout_warning

        assert warning is not None
        assert warning.startswith('1 timeout counted as an error, not a kill: without the mutant, its tests ')

    def it_names_the_per_attempt_and_the_rerun_scaled_limit(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [self._downgraded(make_result)], mutant_timeout=130, mutant_attempt_timeout=30
        )

        warning = score.timeout_warning

        assert warning is not None
        assert 'half the 130s timeout (30s per attempt, scaled for the pytest-rerunfailures budget)' in warning
        assert 'Raise the per-attempt limit with --gremlin-mutant-timeout' in warning

    def it_keeps_the_unscaled_wording_when_the_attempt_limit_equals_the_limit(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [self._downgraded(make_result)], mutant_timeout=30, mutant_attempt_timeout=30
        )

        warning = score.timeout_warning

        assert warning is not None
        assert 'half the 30s timeout. Raise the timeout with --gremlin-mutant-timeout' in warning

    def it_names_the_slowest_unmutated_run_and_a_limit_to_try(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [self._downgraded(make_result)], mutant_timeout=30, slowest_unmutated_seconds=41.26
        )

        warning = score.timeout_warning

        assert warning is not None
        assert warning.endswith(
            ' The slowest unmutated run took 41.3s; try --gremlin-mutant-timeout 83 '
            '(at least 2x the slowest; a gremlin runs several tests together, so it may need more).'
        )

    def it_suggests_a_limit_above_the_per_attempt_limit_when_reruns_scaled_it(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [self._downgraded(make_result)],
            mutant_timeout=130,
            mutant_attempt_timeout=30,
            slowest_unmutated_seconds=5.0,
        )

        assert score.timeout_warning is not None
        assert '--gremlin-mutant-timeout 31 ' in score.timeout_warning

    def it_names_the_slowest_unmutated_run_without_a_flag_when_the_limit_is_at_the_maximum(
        self, make_result: MakeResult
    ) -> None:
        score = MutationScore.from_results(
            [self._downgraded(make_result)], mutant_timeout=86400, slowest_unmutated_seconds=50000.0
        )

        assert score.timeout_warning is not None
        assert score.timeout_warning.endswith(' The slowest unmutated run took 50000.0s.')

    def it_leaves_the_message_unchanged_without_a_known_slowest_run(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results([self._downgraded(make_result)], mutant_timeout=30)

        assert score.timeout_warning is not None
        assert 'slowest' not in score.timeout_warning

    def it_carries_the_slowest_unmutated_run_into_the_per_file_scores(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [self._downgraded(make_result)], mutant_timeout=30, slowest_unmutated_seconds=9.0
        )

        assert {file_score.slowest_unmutated_seconds for file_score in score.by_file().values()} == {9.0}

    def it_carries_the_attempt_limit_into_the_per_file_scores(self, make_result: MakeResult) -> None:
        result = self._downgraded(make_result)
        score = MutationScore.from_results([result], mutant_timeout=130, mutant_attempt_timeout=30)

        assert {file: s.mutant_attempt_timeout for file, s in score.by_file().items()} == {result.gremlin.file_path: 30}

    def it_does_not_advise_raising_the_limit_when_it_is_already_at_the_cap(self, make_result: MakeResult) -> None:
        score = MutationScore.from_results(
            [self._downgraded(make_result)], mutant_timeout=86400, mutant_attempt_timeout=30000
        )

        warning = score.timeout_warning

        assert warning is not None
        assert 'The limit is capped at 86400s; lower --reruns or --reruns-delay, or speed up those tests.' in warning
        assert 'Raise' not in warning

    @pytest.mark.parametrize('attempt_timeout', [86400, None])
    def it_does_not_advise_raising_a_limit_configured_at_the_maximum(
        self, make_result: MakeResult, attempt_timeout: int | None
    ) -> None:
        score = MutationScore.from_results(
            [self._downgraded(make_result)], mutant_timeout=86400, mutant_attempt_timeout=attempt_timeout
        )

        warning = score.timeout_warning

        assert warning is not None
        assert warning.endswith(
            'half the 86400s timeout. The limit is already at the 86400s maximum; lower any reruns or rerun delays, '
            'or speed up those tests.'
        )

    def it_names_the_mutant_timeout_generically_when_the_limit_is_unknown(self, make_result: MakeResult) -> None:
        warning = MutationScore.from_results([self._downgraded(make_result)]).timeout_warning

        assert warning is not None
        assert 'half the mutant timeout' in warning
