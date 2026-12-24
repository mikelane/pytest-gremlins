"""Tests for the speed scorer's timing summary and compare logic (#1109), on inline fixture results."""

from __future__ import annotations

from collections.abc import Sequence
import dataclasses
from pathlib import Path
import sys

import pytest

_REPO = str(Path(__file__).parents[2])  # the folder that holds the benchmarks package
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from benchmarks.score_core import (  # noqa: E402
    EditError,
    apply_edit,
    classify,
    compare_results,
    summarize,
)
from benchmarks.score_files import (  # noqa: E402
    Edit,
    Pin,
    ReferenceVerdicts,
    RunRecord,
    ScoreFile,
)

VERDICTS = {'a': 'zapped', 'b': 'survived', 'c': 'zapped'}
REFERENCES = {
    'proj': {
        'cold': ReferenceVerdicts(verdicts=VERDICTS, unstable=()),
        'edit_loop': ReferenceVerdicts(verdicts=VERDICTS, unstable=()),
    }
}


EDIT = Edit('a.py', 'x', 'y', 'fixture edit')
PIN = Pin('u', 'v1', 'c', EDIT, ('pytest==8.0.0', 'attrs==24.1.0'))


def _runs(
    seconds: Sequence[float], tested: int, verdicts: dict[str, str] | None = None, hits: int = 0
) -> tuple[RunRecord, ...]:
    return tuple(RunRecord(value, tested, hits, 1.0, dict(verdicts or VERDICTS)) for value in seconds)


def _doc(
    cold: Sequence[float],
    edit: Sequence[float],
    *,
    node: str = 'laptop',
    python: str = '3.13.1',
    cold_verdicts: dict[str, str] | None = None,
    edit_tested: int = 1,
    corpus: dict[str, Pin] | None = None,
    cold_hits: int = 0,
) -> ScoreFile:
    return ScoreFile(
        schema=3,
        ref='main',
        ref_sha='f' * 40,
        node=node,
        system='mac',
        python=python,
        started_at='now',
        repeats=len(cold),
        gremlins_args=('--gremlin-cache',),
        corpus={'proj': PIN} if corpus is None else corpus,
        projects={'proj': {'cold': _runs(cold, 3, cold_verdicts, cold_hits), 'edit_loop': _runs(edit, edit_tested)}},
    )


COLD = [100.0, 101.0, 99.0, 100.5, 100.2]
EDIT_SECONDS = [20.0, 20.2, 19.9, 20.1, 20.0]


@pytest.mark.small
class DescribeSummarize:
    def it_reports_the_median_and_the_range_as_spread(self) -> None:
        timing = summarize([5.0, 1.0, 3.0, 2.0, 4.0])

        assert (timing.median, timing.low, timing.high, timing.spread) == (3.0, 1.0, 5.0, 4.0)

    def it_averages_the_middle_pair_for_an_even_count(self) -> None:
        assert summarize([1.0, 2.0, 3.0, 4.0]).median == 2.5

    def it_needs_at_least_one_timing(self) -> None:
        with pytest.raises(ValueError, match='at least one'):
            summarize([])


@pytest.mark.small
class DescribeClassify:
    def it_calls_a_difference_inside_the_noise_no_significant_change(self) -> None:
        assert classify(summarize(COLD), summarize([100.4, 101.1, 99.2, 100.0, 100.6])) == 'no significant change'

    def it_calls_a_median_drop_larger_than_the_spread_faster(self) -> None:
        assert classify(summarize(COLD), summarize(EDIT_SECONDS)) == 'significantly faster'

    def it_calls_a_twenty_percent_rise_significantly_slower(self) -> None:
        slower = [value * 1.2 for value in COLD]

        assert classify(summarize(COLD), summarize(slower)) == 'significantly slower'

    def it_takes_the_noise_margin_from_the_noisier_run(self) -> None:
        noisy = [100.0, 110.0, 90.0, 120.0, 80.0]
        steady_faster = [95.0, 95.1, 94.9, 95.0, 95.0]

        assert classify(summarize(noisy), summarize(steady_faster)) == 'no significant change'


@pytest.mark.small
class DescribeClassifyWithFewRepeats:
    def it_gives_no_verdict_for_one_repeat_on_each_side(self) -> None:
        assert classify(summarize([30.0]), summarize([29.7])) == 'no significance verdict'

    def it_gives_no_verdict_when_either_side_has_two_repeats(self) -> None:
        assert classify(summarize([30.0, 30.1, 30.0]), summarize([20.0, 20.1])) == 'no significance verdict'

    def it_gives_a_verdict_from_three_repeats_on_both_sides(self) -> None:
        assert classify(summarize([30.0, 30.1, 30.0]), summarize([20.0, 20.1, 20.0])) == 'significantly faster'


@pytest.mark.small
class DescribeCompareResults:
    def it_reports_a_speedup_when_parity_passes_and_the_candidate_is_faster(self) -> None:
        comparison = compare_results(_doc(COLD, COLD), _doc(COLD, EDIT_SECONDS), REFERENCES)

        row = next(row for row in comparison.rows if row.scenario == 'edit_loop')
        assert row.change == 'significantly faster'
        assert row.speedup == pytest.approx(5.0, rel=0.01)
        assert comparison.ok

    def it_reports_no_significant_change_for_two_runs_of_the_same_ref(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS), REFERENCES)

        assert {row.change for row in comparison.rows} == {'no significant change'}

    def it_detects_a_real_slowdown_in_every_scenario(self) -> None:
        slower_cold = [value * 1.2 for value in COLD]
        slower_edit = [value * 1.2 for value in EDIT_SECONDS]

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), _doc(slower_cold, slower_edit), REFERENCES)

        assert {row.change for row in comparison.rows} == {'significantly slower'}

    def it_fails_a_faster_candidate_that_flips_one_verdict_and_names_the_gremlin(self) -> None:
        flipped = {**VERDICTS, 'b': 'zapped'}

        comparison = compare_results(
            _doc(COLD, EDIT_SECONDS), _doc([50.0] * 5, EDIT_SECONDS, cold_verdicts=flipped), REFERENCES
        )

        row = next(row for row in comparison.rows if row.scenario == 'cold')
        assert row.change == 'parity failed'
        assert row.speedup is None
        assert 'changed: b: survived -> zapped' in row.parity_problems
        assert not comparison.ok

    def it_fails_a_candidate_that_dropped_gremlins_and_lists_them(self) -> None:
        dropped = {'a': 'zapped'}

        comparison = compare_results(
            _doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS, cold_verdicts=dropped), REFERENCES
        )

        row = next(row for row in comparison.rows if row.scenario == 'cold')
        assert 'missing: b' in row.parity_problems
        assert 'missing: c' in row.parity_problems

    def it_fails_a_baseline_that_flips_a_verdict_and_reports_no_speedup(self) -> None:
        flipped = {**VERDICTS, 'b': 'zapped'}

        comparison = compare_results(
            _doc(COLD, EDIT_SECONDS, cold_verdicts=flipped), _doc([50.0] * 5, EDIT_SECONDS), REFERENCES
        )

        row = next(row for row in comparison.rows if row.scenario == 'cold')
        assert row.speedup is None
        assert row.parity_problems == ('baseline changed: b: survived -> zapped',)
        assert not comparison.ok

    def it_checks_the_verdicts_stored_in_the_file(self) -> None:
        tampered = _doc(COLD, EDIT_SECONDS, cold_verdicts={**VERDICTS, 'a': 'survived'})

        assert not compare_results(_doc(COLD, EDIT_SECONDS), tampered, REFERENCES).ok

    def it_refuses_a_baseline_from_another_machine(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS, node='ci-box'), _doc(COLD, EDIT_SECONDS), REFERENCES)

        assert comparison.refusal is not None
        assert 'ci-box' in comparison.refusal
        assert comparison.rows == ()

    def it_refuses_a_baseline_from_another_python(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS, python='3.12.2'), _doc(COLD, EDIT_SECONDS), REFERENCES)

        assert comparison.refusal is not None
        assert '3.12.2' in comparison.refusal

    def it_compares_across_machines_when_allowed(self) -> None:
        comparison = compare_results(
            _doc(COLD, EDIT_SECONDS, node='ci-box'),
            _doc(COLD, EDIT_SECONDS),
            REFERENCES,
            allow_different_environment=True,
        )

        assert comparison.refusal is None
        assert len(comparison.rows) == 2

    def it_fails_an_edit_loop_that_retested_nothing(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS, edit_tested=0), REFERENCES)

        assert not comparison.ok
        assert any('edit_loop' in problem and 'did no work' in problem for problem in comparison.problems)

    def it_passes_an_edit_loop_that_retested_everything_and_says_nothing_was_reused(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS, edit_tested=3), REFERENCES)

        assert comparison.ok
        assert any('re-tested 3 of 3 (nothing reused)' in note for note in comparison.notes)

    def it_keeps_the_work_failure_out_of_the_parity_rows(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS, edit_tested=0), REFERENCES)

        assert any('did no work' in finding for finding in comparison.non_parity_problems)
        assert [row.parity_problems for row in comparison.rows] == [(), ()]


@pytest.mark.small
class DescribeAllowedCrossMachineComparison:
    def it_notes_both_machines_when_they_differ(self) -> None:
        comparison = compare_results(
            _doc(COLD, EDIT_SECONDS, node='laptop'),
            _doc(COLD, EDIT_SECONDS, node='ci-runner'),
            REFERENCES,
            allow_different_environment=True,
        )

        assert any('laptop' in note and 'ci-runner' in note and 'machine' in note for note in comparison.notes)

    def it_notes_both_pythons_when_they_differ(self) -> None:
        comparison = compare_results(
            _doc(COLD, EDIT_SECONDS, python='3.12.1'),
            _doc(COLD, EDIT_SECONDS, python='3.13.1'),
            REFERENCES,
            allow_different_environment=True,
        )

        assert any('3.12.1' in note and '3.13.1' in note and 'Python' in note for note in comparison.notes)

    def it_adds_no_note_when_nothing_differs(self) -> None:
        comparison = compare_results(
            _doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS), REFERENCES, allow_different_environment=True
        )

        assert not any('machine' in note or 'Python' in note for note in comparison.notes)


@pytest.mark.small
class DescribeFewRepeatsInAComparison:
    def it_says_why_there_is_no_verdict(self) -> None:
        comparison = compare_results(_doc([30.0], [20.0]), _doc([29.7], [19.9]), REFERENCES)

        assert {row.change for row in comparison.rows} == {'no significance verdict'}
        assert any('fewer than 3 repeats' in note for note in comparison.notes)
        assert comparison.ok


@pytest.mark.small
class DescribeCorpusPins:
    def it_refuses_files_scored_from_different_commits(self) -> None:
        other = dataclasses.replace(_doc(COLD, EDIT_SECONDS), corpus={'proj': dataclasses.replace(PIN, commit='d')})

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), other, REFERENCES)

        assert comparison.refusal is not None
        assert 'proj' in comparison.refusal
        assert 'commit' in comparison.refusal
        assert comparison.rows == ()

    def it_refuses_files_scored_with_different_edits(self) -> None:
        changed = dataclasses.replace(EDIT, new='z')
        other = dataclasses.replace(_doc(COLD, EDIT_SECONDS), corpus={'proj': dataclasses.replace(PIN, edit=changed)})

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), other, REFERENCES, allow_different_environment=True)

        assert comparison.refusal is not None
        assert 'edit' in comparison.refusal

    def it_refuses_files_scored_with_different_installed_packages_and_names_them(self) -> None:
        drifted = dataclasses.replace(PIN, packages=('pytest==8.3.1', 'attrs==24.1.0'))
        other = dataclasses.replace(_doc(COLD, EDIT_SECONDS), corpus={'proj': drifted})

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), other, REFERENCES, allow_different_environment=True)

        assert comparison.refusal is not None
        assert 'proj' in comparison.refusal
        assert 'only in the baseline: pytest==8.0.0' in comparison.refusal
        assert 'only in the candidate: pytest==8.3.1' in comparison.refusal

    @pytest.mark.parametrize('missing', ['baseline', 'candidate'])
    def it_refuses_a_file_whose_scored_project_has_no_pin_and_names_the_file(self, missing: str) -> None:
        pinned, unpinned = _doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS, corpus={})
        baseline, candidate = (unpinned, pinned) if missing == 'baseline' else (pinned, unpinned)

        comparison = compare_results(baseline, candidate, REFERENCES, allow_different_environment=True)

        assert comparison.refusal is not None
        assert f'the {missing} has no pin for proj' in comparison.refusal

    def it_compares_files_from_the_same_pins(self) -> None:
        assert compare_results(_doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS), REFERENCES).refusal is None

    def it_refuses_files_scored_with_different_gremlins_arguments(self) -> None:
        other = dataclasses.replace(_doc(COLD, EDIT_SECONDS), gremlins_args=('--gremlin-workers=2',))

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), other, REFERENCES)

        assert comparison.refusal is not None
        assert 'gremlins arguments differ' in comparison.refusal
        assert '--allow-different-args' in comparison.refusal
        assert comparison.rows == ()

    def it_notes_but_compares_different_gremlins_arguments_when_allowed(self) -> None:
        other = dataclasses.replace(_doc(COLD, EDIT_SECONDS), gremlins_args=('--gremlin-workers=2',))

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), other, REFERENCES, allow_different_args=True)

        assert comparison.refusal is None
        assert any('gremlins arguments differ' in note for note in comparison.notes)

    def it_refuses_different_arguments_even_when_machines_may_differ(self) -> None:
        other = dataclasses.replace(_doc(COLD, EDIT_SECONDS), gremlins_args=('--gremlin-workers=2',))

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), other, REFERENCES, allow_different_environment=True)

        assert comparison.refusal is not None
        assert 'gremlins arguments differ' in comparison.refusal


@pytest.mark.small
class DescribeColdRunsThatHitTheCache:
    def it_fails_a_cold_run_that_read_results_from_a_cache(self) -> None:
        base = _doc(COLD, EDIT_SECONDS)
        warm = tuple(dataclasses.replace(run, cache_hits=4) for run in base.projects['proj']['cold'])
        candidate = dataclasses.replace(base, projects={'proj': {**base.projects['proj'], 'cold': warm}})

        comparison = compare_results(base, candidate, REFERENCES)

        assert not comparison.ok
        assert any('proj cold run read 4 results from a cache' in finding for finding in comparison.non_parity_problems)

    def it_fails_a_baseline_cold_run_that_read_results_from_a_cache_and_names_the_baseline(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS, cold_hits=3), _doc(COLD, EDIT_SECONDS), REFERENCES)

        assert not comparison.ok
        assert any(
            'baseline' in finding and 'proj cold run read 3 results from a cache' in finding
            for finding in comparison.non_parity_problems
        )

    def it_names_the_candidate_when_the_candidate_cold_run_hit_the_cache(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS, cold_hits=3), REFERENCES)

        assert any('candidate' in finding for finding in comparison.non_parity_problems)
        assert not any('baseline' in finding for finding in comparison.non_parity_problems)

    def it_fails_a_baseline_edit_loop_that_re_tested_nothing_and_names_the_baseline(self) -> None:
        comparison = compare_results(_doc(COLD, EDIT_SECONDS, edit_tested=0), _doc(COLD, EDIT_SECONDS), REFERENCES)

        assert not comparison.ok
        assert any(
            'baseline' in finding and 'edit_loop did no work' in finding for finding in comparison.non_parity_problems
        )

    def it_checks_one_file_once_when_asked_not_to_check_the_baseline(self) -> None:
        warm = _doc(COLD, EDIT_SECONDS, cold_hits=3)

        comparison = compare_results(warm, warm, REFERENCES, check_baseline_work=False)

        assert len(comparison.non_parity_problems) == len(COLD)
        assert not any('baseline' in finding for finding in comparison.non_parity_problems)

    def it_passes_cold_runs_with_no_cache_hits(self) -> None:
        assert compare_results(_doc(COLD, EDIT_SECONDS), _doc(COLD, EDIT_SECONDS), REFERENCES).non_parity_problems == ()


@pytest.mark.small
class DescribeProjectCoverage:
    def it_fails_a_candidate_that_scored_nothing(self) -> None:
        empty = dataclasses.replace(_doc(COLD, EDIT_SECONDS), projects={})

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), empty, REFERENCES)

        assert not comparison.ok
        assert any('proj' in finding and 'candidate' in finding for finding in comparison.non_parity_problems)

    def it_fails_when_the_two_files_share_no_project(self) -> None:
        other = _doc(COLD, EDIT_SECONDS)
        renamed = dataclasses.replace(other, projects={'elsewhere': other.projects['proj']})

        comparison = compare_results(_doc(COLD, EDIT_SECONDS), renamed, REFERENCES)

        assert not comparison.ok
        assert any('no project is in both' in finding for finding in comparison.non_parity_problems)

    def it_notes_a_project_only_the_candidate_has_and_still_passes(self) -> None:
        base = _doc(COLD, EDIT_SECONDS)
        extra = dataclasses.replace(base, projects={**base.projects, 'new': base.projects['proj']})

        comparison = compare_results(base, extra, REFERENCES)

        assert comparison.ok
        assert any('new' in note and 'not compared' in note for note in comparison.notes)


@pytest.mark.small
class DescribeApplyEdit:
    def it_replaces_the_one_occurrence_of_the_old_text(self) -> None:
        assert apply_edit('a = 1\nb -= 1\n', 'b -= 1', 'b = b - 1') == 'a = 1\nb = b - 1\n'

    def it_refuses_text_that_is_not_in_the_source(self) -> None:
        with pytest.raises(EditError, match='not found'):
            apply_edit('a = 1\n', 'b -= 1', 'b = b - 1')

    def it_refuses_text_that_occurs_more_than_once(self) -> None:
        with pytest.raises(EditError, match='2 times'):
            apply_edit('x -= 1\nx -= 1\n', 'x -= 1', 'x = x - 1')

    def it_refuses_an_edit_that_changes_nothing(self) -> None:
        with pytest.raises(EditError, match='identical'):
            apply_edit('x -= 1\n', 'x -= 1', 'x -= 1')
