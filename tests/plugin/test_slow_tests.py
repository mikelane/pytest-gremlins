"""Slow baseline tests are reported before any gremlin runs, and slow unmutated runs afterwards (refs #1215)."""

from __future__ import annotations

from typing import cast

import pytest

from pytest_gremlins.config import MAX_TIMEOUT_SECONDS
from pytest_gremlins.control_run import UnmutatedRunOutcome
from pytest_gremlins.plugin import (
    GremlinSession,
    _BaselineRecorder,
    _own_session_key,
    _slowest_unmutated_seconds,
)
from pytest_gremlins.reporting.results import suggested_mutant_timeout
from pytest_gremlins.slow_tests import slow_baseline_warning


@pytest.mark.small
class DescribeSuggestedMutantTimeout:
    def it_doubles_the_slowest_duration_rounded_up(self) -> None:
        assert suggested_mutant_timeout(slowest_seconds=20.2, limit=10) == 41

    def it_is_at_least_one_second_above_the_current_limit(self) -> None:
        assert suggested_mutant_timeout(slowest_seconds=6.0, limit=30) == 31

    def it_is_capped_at_the_maximum_timeout(self) -> None:
        assert suggested_mutant_timeout(slowest_seconds=MAX_TIMEOUT_SECONDS, limit=30) == MAX_TIMEOUT_SECONDS

    def it_has_no_suggestion_when_the_limit_is_already_the_maximum(self) -> None:
        assert suggested_mutant_timeout(slowest_seconds=50_000.0, limit=MAX_TIMEOUT_SECONDS) is None


@pytest.mark.small
class DescribeSlowBaselineWarning:
    def it_returns_nothing_without_durations(self) -> None:
        assert slow_baseline_warning({}, limit=30) is None

    def it_returns_nothing_when_every_test_fits_in_half_the_limit(self) -> None:
        assert slow_baseline_warning({'t.py::test_a': 15.0}, limit=30) is None

    def it_warns_for_a_test_over_half_the_limit(self) -> None:
        warning = slow_baseline_warning({'t.py::test_a': 15.5}, limit=30)

        assert warning is not None
        assert warning.startswith('pytest-gremlins: warning: 1 baseline test took more than half the 30s ')

    def it_names_the_alphabetically_first_test_when_the_slowest_tie(self) -> None:
        warning = slow_baseline_warning({'t.py::test_b': 20.0, 't.py::test_a': 20.0}, limit=30)

        assert warning is not None
        assert 'The slowest is t.py::test_a at 20.0s;' in warning

    def it_names_the_slowest_test_with_its_seconds_and_the_suggested_flag(self) -> None:
        warning = slow_baseline_warning({'t.py::test_a': 20.0, 't.py::test_b': 41.26, 't.py::test_c': 1.0}, limit=30)

        assert warning is not None
        assert '2 baseline tests took more than half' in warning
        assert 't.py::test_b' in warning
        assert '41.3s' in warning
        assert '--gremlin-mutant-timeout 83' in warning

    def it_does_not_promise_that_the_suggested_limit_is_enough(self) -> None:
        warning = slow_baseline_warning({'t.py::test_a': 20.0}, limit=30)

        assert warning is not None
        assert 'at least' in warning
        assert 'several tests together' in warning

    def it_is_a_single_line(self) -> None:
        warning = slow_baseline_warning({'t.py::test_a': 20.0}, limit=30)

        assert warning is not None
        assert '\n' not in warning

    def it_prints_a_control_character_in_a_node_id_as_a_question_mark(self) -> None:
        warning = slow_baseline_warning({'t.py::test_a[\x1b[31m]': 20.0}, limit=30)

        assert warning is not None
        assert '\x1b' not in warning

    def it_judges_against_the_rerun_scaled_limit_and_suggests_above_the_per_attempt_limit(self) -> None:
        assert slow_baseline_warning({'t.py::test_a': 40.0}, limit=130, attempt_limit=30) is None

        warning = slow_baseline_warning({'t.py::test_a': 70.0}, limit=130, attempt_limit=30)

        assert warning is not None
        assert 'half the 130s mutant timeout (30s per attempt, scaled for the pytest-rerunfailures budget)' in warning
        assert '--gremlin-mutant-timeout 140' in warning

    def it_says_the_limit_cannot_be_raised_when_it_is_already_the_maximum(self) -> None:
        warning = slow_baseline_warning({'t.py::test_a': 50_000.0}, limit=MAX_TIMEOUT_SECONDS)

        assert warning is not None
        assert '--gremlin-mutant-timeout' not in warning
        assert 'already at the 86400s maximum' in warning


@pytest.mark.small
class DescribeCappedSuggestion:
    def it_does_not_claim_twice_the_slowest_when_the_cap_is_lower(self) -> None:
        slowest = MAX_TIMEOUT_SECONDS * 0.6  # twice this is over the maximum
        warning = slow_baseline_warning({'t.py::test_a': slowest}, limit=30)

        assert warning is not None
        assert f'--gremlin-mutant-timeout {MAX_TIMEOUT_SECONDS}' in warning
        assert 'at least 2x the slowest' not in warning
        assert 'may still not fit' in warning

    def it_keeps_the_twice_the_slowest_claim_when_the_cap_is_not_reached(self) -> None:
        warning = slow_baseline_warning({'t.py::test_a': 20.0}, limit=30)

        assert warning is not None
        assert 'try --gremlin-mutant-timeout 40 (at least 2x the slowest;' in warning


class _StashOnlyConfig:
    """The one ``pytest.Config`` attribute ``_BaselineRecorder`` reads: the stash holding the session."""

    def __init__(self) -> None:
        self.stash = pytest.Stash()


def _recorder_for(gremlin_session: GremlinSession) -> _BaselineRecorder:
    config = _StashOnlyConfig()
    config.stash[_own_session_key] = gremlin_session
    # cast: pytest.Config is final, so no fake can subclass it; the fake has what the code under test reads
    return _BaselineRecorder(cast('pytest.Config', config))  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads


def _report(node_id: str, when: str, duration: float) -> pytest.TestReport:
    return pytest.TestReport(
        node_id,
        (node_id, 0, node_id),
        {},
        'passed',
        None,
        when,  # ty: ignore[invalid-argument-type]  # pytest types ``when`` as a Literal of the three phases
        duration=duration,
    )


@pytest.mark.small
class DescribeBaselineDurationRecording:
    def it_adds_the_setup_call_and_teardown_durations_of_one_test(self) -> None:
        gremlin_session = GremlinSession(enabled=True)
        recorder = _recorder_for(gremlin_session)

        recorder.pytest_runtest_logreport(_report('t::slow', 'setup', 1.0))
        recorder.pytest_runtest_logreport(_report('t::slow', 'call', 2.5))
        recorder.pytest_runtest_logreport(_report('t::slow', 'teardown', 0.5))

        assert gremlin_session.baseline_test_seconds == {'t::slow': 4.0}

    def it_keeps_the_durations_of_different_tests_apart(self) -> None:
        gremlin_session = GremlinSession(enabled=True)
        recorder = _recorder_for(gremlin_session)

        recorder.pytest_runtest_logreport(_report('t::a', 'call', 1.5))
        recorder.pytest_runtest_logreport(_report('t::b', 'call', 2.5))

        assert gremlin_session.baseline_test_seconds == {'t::a': 1.5, 't::b': 2.5}

    def it_records_nothing_when_the_plugin_is_not_enabled(self) -> None:
        gremlin_session = GremlinSession(enabled=False)

        _recorder_for(gremlin_session).pytest_runtest_logreport(_report('t::a', 'call', 1.5))

        assert gremlin_session.baseline_test_seconds == {}


@pytest.mark.small
class DescribeSlowestUnmutatedSeconds:
    def it_is_none_when_no_unmutated_run_happened(self) -> None:
        assert _slowest_unmutated_seconds(GremlinSession(enabled=True)) is None

    def it_is_the_longest_of_the_unmutated_runs(self) -> None:
        gremlin_session = GremlinSession(enabled=True)
        gremlin_session.unmutated_timeout_checks = {
            ('t::a',): UnmutatedRunOutcome(timed_out=False, seconds=3.0),
            ('t::b',): UnmutatedRunOutcome(timed_out=True, seconds=7.5),
        }

        assert _slowest_unmutated_seconds(gremlin_session) == 7.5

    def it_ignores_runs_that_failed_to_launch(self) -> None:
        gremlin_session = GremlinSession(enabled=True)
        gremlin_session.unmutated_timeout_checks = {
            ('t::a',): UnmutatedRunOutcome(timed_out=False, seconds=3.0),
            ('t::b',): UnmutatedRunOutcome(timed_out=False, seconds=99.0, launch_error='no such file'),
        }

        assert _slowest_unmutated_seconds(gremlin_session) == 3.0
