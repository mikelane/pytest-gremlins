"""Mutation score calculation for gremlin test results.

The mutation score represents test suite effectiveness at catching mutations:
  score = (zapped + timeout) / (total - pardoned) * 100

Pardoned gremlins are excluded from the denominator — they represent
intentionally suppressed mutations (equivalent code, untestable paths, etc.)
and should not penalise the score. A higher score means tests are better
at catching bugs.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from enum import StrEnum
from fractions import Fraction
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pytest_gremlins.reporting.results import GremlinResult

from pytest_gremlins.reporting.results import (
    TIMEOUT_NOT_CONFIRMED_PREFIX,
    GremlinResultStatus,
    mutant_timeout_advice,
    scaled_limit_note,
    suggested_mutant_timeout,
    suggestion_clause,
)


class EvaluationStatus(StrEnum):
    """How many of the eligible gremlins reached a verdict (zapped, survived or confirmed timeout)."""

    NO_ELIGIBLE_GREMLINS = 'no_eligible_gremlins'
    FAILED = 'failed'
    PARTIAL = 'partial'
    COMPLETE = 'complete'


_STATUSES_WITHOUT_SCORE = frozenset({EvaluationStatus.NO_ELIGIBLE_GREMLINS, EvaluationStatus.FAILED})


@dataclass(frozen=True)
class MutationScore:
    """Aggregated mutation testing score.

    Attributes:
        total: Total number of gremlins tested.
        zapped: Number of gremlins caught by tests.
        survived: Number of gremlins that escaped tests.
        timeout: Number of gremlins that caused test timeouts (confirmed ones; a timeout whose unmutated
            tests do not finish well inside the limit is counted under ``error``).
        error: Number of gremlins that caused errors.
        pardoned: Number of gremlins explicitly pardoned (excluded from scoring).
        results: The underlying list of results.
        mutant_timeout: Per-gremlin timeout in seconds the run used, named in the timeout warning;
            ``None`` when unknown.
        mutant_attempt_timeout: The configured limit before rerun scaling, named alongside the scaled one;
            ``None`` when unknown.
        slowest_unmutated_seconds: The slowest unmutated confirmation run, named in the timeout warning with a
            suggested limit; ``None`` when unknown.
    """

    total: int
    zapped: int
    survived: int
    timeout: int
    error: int
    pardoned: int
    results: tuple[GremlinResult, ...]
    mutant_timeout: int | None = None
    mutant_attempt_timeout: int | None = None
    slowest_unmutated_seconds: float | None = None

    @classmethod
    def from_results(
        cls,
        results: Sequence[GremlinResult],
        mutant_timeout: int | None = None,
        mutant_attempt_timeout: int | None = None,
        slowest_unmutated_seconds: float | None = None,
    ) -> MutationScore:
        """Create a MutationScore from a sequence of GremlinResults.

        Args:
            results: Sequence of GremlinResult objects to aggregate.
            mutant_timeout: Per-gremlin timeout in seconds the run used, named in the timeout warning.
            mutant_attempt_timeout: The limit before rerun scaling, named alongside it when they differ.
            slowest_unmutated_seconds: The slowest unmutated confirmation run, named in the timeout warning.

        Returns:
            MutationScore with counts for each status.
        """
        zapped = sum(1 for r in results if r.status == GremlinResultStatus.ZAPPED)
        survived = sum(1 for r in results if r.status == GremlinResultStatus.SURVIVED)
        timeout = sum(1 for r in results if r.status == GremlinResultStatus.TIMEOUT)
        error = sum(1 for r in results if r.status == GremlinResultStatus.ERROR)
        pardoned = sum(1 for r in results if r.status == GremlinResultStatus.PARDONED)

        return cls(
            total=len(results),
            zapped=zapped,
            survived=survived,
            timeout=timeout,
            error=error,
            pardoned=pardoned,
            results=tuple(results),
            mutant_timeout=mutant_timeout,
            mutant_attempt_timeout=mutant_attempt_timeout,
            slowest_unmutated_seconds=slowest_unmutated_seconds,
        )

    @property
    def downgraded_timeouts(self) -> int:
        """Number of timeouts downgraded to errors: the unmutated tests did not finish well inside the limit."""
        return sum(
            1
            for r in self.results
            if r.status == GremlinResultStatus.ERROR and (r.error_output or '').startswith(TIMEOUT_NOT_CONFIRMED_PREFIX)
        )

    @property
    def timeout_warning(self) -> str | None:
        """Explain downgraded timeouts, or ``None`` when there were none.

        Returns:
            One line giving the count, the timeout, and what to do about it.
        """
        downgraded_count = self.downgraded_timeouts
        if not downgraded_count:
            return None
        timeout_label = f'{self.mutant_timeout}s timeout' if self.mutant_timeout is not None else 'mutant timeout'
        scaled_note = (
            scaled_limit_note(self.mutant_attempt_timeout, self.mutant_timeout)
            if self.mutant_timeout is not None
            else ''
        )
        advice = mutant_timeout_advice(
            self.mutant_timeout, self.mutant_attempt_timeout, unscaled_name='the timeout', tests='those tests'
        )
        if downgraded_count == 1:
            subject = '1 timeout counted as an error, not a kill: without the mutant, its tests'
        else:
            subject = f'{downgraded_count} timeouts counted as errors, not kills: without the mutant, their tests'
        return f'{subject} do not finish within half the {timeout_label}{scaled_note}. {advice}{self._slowest_note()}'

    def _slowest_note(self) -> str:
        """Return the sentence naming the slowest unmutated run and a limit to try, or ``''`` when it is unknown."""
        if self.slowest_unmutated_seconds is None:
            return ''
        note = f' The slowest unmutated run took {self.slowest_unmutated_seconds:.1f}s'
        limit = self.mutant_attempt_timeout or self.mutant_timeout
        if limit is None or suggested_mutant_timeout(self.slowest_unmutated_seconds, limit) is None:
            return f'{note}.'
        return f'{note}; {suggestion_clause(self.slowest_unmutated_seconds, limit)}.'

    @property
    def percentage(self) -> float:
        """Calculate mutation score as a percentage.

        The score is (zapped + timeout) / (total - pardoned) * 100.
        A timeout counts as zapped because the test detected something wrong, but only
        a confirmed one: a timeout whose unmutated selection does not finish well inside the limit is an error.
        Pardoned gremlins are excluded from the denominator — they are
        intentionally suppressed and should not affect the score.

        Returns:
            Mutation score percentage (0.0 to 100.0).
        """
        if self.eligible == 0:
            return 0.0
        return (self.zapped + self.timeout) / self.eligible * 100

    @property
    def eligible(self) -> int:
        """Number of gremlins that count toward the score: every one except the pardoned."""
        return self.total - self.pardoned

    @property
    def evaluated(self) -> int:
        """Number of gremlins that reached a verdict: zapped, survived or confirmed timeout.

        Errors have no verdict, and a downgraded timeout is already an error.
        """
        return self.zapped + self.survived + self.timeout

    @property
    def completeness(self) -> float | None:
        """Percentage of eligible gremlins that reached a verdict, or ``None`` when none were eligible."""
        if self.eligible == 0:
            return None
        return self.evaluated / self.eligible * 100

    def meets_completeness(self, minimum: float) -> bool | None:
        """Whether the share of eligible gremlins that reached a verdict is at least ``minimum``.

        Compares the counts, not the rounded percentage, so reaching the minimum exactly passes.

        Args:
            minimum: The lowest acceptable completeness, from 0 to 100.

        Returns:
            ``None`` when no gremlin was eligible, because there is nothing to measure; otherwise whether the
            minimum is met.

        Examples:
            >>> score = MutationScore(total=100, zapped=29, survived=0, timeout=0, error=71, pardoned=0, results=())
            >>> score.meets_completeness(29.0)
            True
            >>> score.meets_completeness(29.1)
            False
            >>> all_pardoned = MutationScore(total=2, zapped=0, survived=0, timeout=0, error=0, pardoned=2, results=())
            >>> all_pardoned.meets_completeness(1) is None
            True
            >>> at_decimal_minimum = MutationScore(total=250, zapped=161, survived=0, timeout=0, error=89, pardoned=0,
            ...                                    results=())
            >>> at_decimal_minimum.meets_completeness(64.4)
            True
        """
        if self.eligible == 0:
            return None
        # str() gives the decimal the user wrote (64.4 -> 322/5); Fraction(minimum) would use the binary value.
        exact_minimum = Fraction(str(minimum))
        return Fraction(self.evaluated * 100) >= exact_minimum * self.eligible

    @property
    def evaluated_score(self) -> float | None:
        """Score among gremlins that reached a verdict, or ``None`` when none did.

        Shown next to ``percentage``, never in its place: the gremlins that errored may differ from the ones that ran.
        """
        if self.evaluated == 0:
            return None
        return (self.zapped + self.timeout) / self.evaluated * 100

    @property
    def evaluation_status(self) -> EvaluationStatus:
        """Classify the run: nothing eligible, nothing evaluated, some evaluated, or all evaluated."""
        if self.eligible == 0:
            return EvaluationStatus.NO_ELIGIBLE_GREMLINS
        if self.evaluated == 0:
            return EvaluationStatus.FAILED
        if self.evaluated < self.eligible:
            return EvaluationStatus.PARTIAL
        return EvaluationStatus.COMPLETE

    @property
    def reported_score(self) -> float | None:
        """The score every report shows, or ``None`` when the run has none to show.

        A run where nothing was eligible or nothing reached a verdict has no score: ``percentage`` reads 0.0 there,
        which would pass for a result.
        """
        if self.evaluation_status in _STATUSES_WITHOUT_SCORE:
            return None
        return self.percentage

    def by_file(self) -> dict[str, MutationScore]:
        """Break down mutation score by file.

        Returns:
            Dictionary mapping file paths to their MutationScore.
        """
        results_by_file: dict[str, list[GremlinResult]] = defaultdict(list)
        for result in self.results:
            results_by_file[result.gremlin.file_path].append(result)

        return {
            file_path: MutationScore.from_results(
                file_results,
                mutant_timeout=self.mutant_timeout,
                mutant_attempt_timeout=self.mutant_attempt_timeout,
                slowest_unmutated_seconds=self.slowest_unmutated_seconds,
            )
            for file_path, file_results in results_by_file.items()
        }

    def top_survivors(self, limit: int = 10) -> list[GremlinResult]:
        """Get the top surviving gremlins.

        Args:
            limit: Maximum number of survivors to return.

        Returns:
            List of GremlinResult objects for survived gremlins.
        """
        survivors = [r for r in self.results if r.is_survived]
        return survivors[:limit]

    def top_errors(self, limit: int = 5) -> list[GremlinResult]:
        """Return the first N errored gremlins that have error_output.

        Args:
            limit: Maximum number of errored results to return.

        Returns:
            List of GremlinResult objects with ERROR status and non-empty error_output.
        """
        return [r for r in self.results if r.status == GremlinResultStatus.ERROR and r.error_output.strip()][:limit]
