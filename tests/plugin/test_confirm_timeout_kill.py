"""A timeout kill is confirmed by running the gremlin's own selection unmutated (issue #565)."""

from __future__ import annotations

import ast
from typing import (
    TYPE_CHECKING,
    cast,
)
from unittest.mock import (
    MagicMock,
    create_autospec,
)

import pytest

from pytest_gremlins.cache.incremental import IncrementalCache
from pytest_gremlins.control_run import (
    ControlRunOutcome,
    UnmutatedRunOutcome,
    run_unmutated,
)
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel.exit_codes import COLLECTION_KILLING_TEST
from pytest_gremlins.plugin import (
    GremlinSession,
    _cache_gremlin_result,
)
from pytest_gremlins.reporting.results import (
    TIMEOUT_NOT_CONFIRMED_PREFIX,
    GremlinResult,
    GremlinResultStatus,
)
from pytest_gremlins.verdicts import (
    TIMEOUT_CONFIRMATION_HEADROOM,
    _collect_unmutated,
    _confirm_kill,
    _confirm_timeout_kill,
)

if TYPE_CHECKING:
    from pathlib import Path

FINISHES = UnmutatedRunOutcome(timed_out=False, seconds=0.1)
HANGS = UnmutatedRunOutcome(timed_out=True, seconds=1.0)
TIMEOUT_SECONDS = 7


def _gremlin(gremlin_id: str = 'g001') -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path='/path/to/source.py',
        line_number=1,
        original_node=ast.parse('x > 0', mode='eval').body,
        mutated_node=ast.parse('x >= 0', mode='eval').body,
        operator_name='ComparisonOperatorSwap',
        description='> to >=',
    )


def _timeout(gremlin_id: str = 'g001') -> GremlinResult:
    return GremlinResult(gremlin=_gremlin(gremlin_id), status=GremlinResultStatus.TIMEOUT)


@pytest.fixture
def session(tmp_path: Path) -> GremlinSession:
    return GremlinSession(enabled=True, instrumented_dir=tmp_path, run_root=tmp_path, mutant_timeout=TIMEOUT_SECONDS)


@pytest.fixture
def fake_unmutated_run(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    unmutated_run = create_autospec(run_unmutated, return_value=FINISHES)
    monkeypatch.setattr('pytest_gremlins.verdicts.run_unmutated', unmutated_run)
    # cast: create_autospec returns Any; the test reads the mock's call records, which the real function lacks
    return cast('MagicMock', unmutated_run)


@pytest.mark.medium
class DescribeConfirmTimeoutKill:
    @pytest.mark.usefixtures('fake_unmutated_run')
    def it_keeps_a_timeout_when_the_unmutated_selection_finishes_in_time(
        self, session: GremlinSession, tmp_path: Path
    ) -> None:
        result = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        assert result.status == GremlinResultStatus.TIMEOUT

    def it_downgrades_a_timeout_to_error_when_the_unmutated_selection_also_times_out(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        fake_unmutated_run.return_value = HANGS

        result = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        assert result.status == GremlinResultStatus.ERROR

    def it_names_the_selection_the_timeout_and_the_ways_to_raise_it(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        fake_unmutated_run.return_value = HANGS

        message = _confirm_timeout_kill(_timeout(), ['t.py::test_a', 't.py::test_b'], session, tmp_path).error_output

        assert message is not None
        assert 't.py::test_a' in message
        assert f'{TIMEOUT_SECONDS}s' in message
        assert '--gremlin-mutant-timeout' in message
        assert '[tool.pytest-gremlins].mutant_timeout' in message
        assert 'speed up these tests' in message
        assert message.startswith('timeout not counted as a kill: ')

    def it_names_the_per_attempt_and_the_rerun_scaled_limit(
        self, tmp_path: Path, fake_unmutated_run: MagicMock
    ) -> None:
        fake_unmutated_run.return_value = HANGS
        scaled_session = GremlinSession(
            enabled=True, instrumented_dir=tmp_path, run_root=tmp_path, mutant_timeout=130, mutant_attempt_timeout=30
        )

        message = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], scaled_session, tmp_path).error_output

        assert message is not None
        assert 'did not finish in 130s (30s per attempt, scaled for the pytest-rerunfailures budget)' in message
        assert 'Raise the per-attempt limit with --gremlin-mutant-timeout' in message

    def it_does_not_advise_raising_the_limit_when_it_is_already_at_the_cap(
        self, tmp_path: Path, fake_unmutated_run: MagicMock
    ) -> None:
        fake_unmutated_run.return_value = HANGS
        capped_session = GremlinSession(
            enabled=True,
            instrumented_dir=tmp_path,
            run_root=tmp_path,
            mutant_timeout=86400,
            mutant_attempt_timeout=30000,
        )

        message = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], capped_session, tmp_path).error_output

        assert message is not None
        assert 'The limit is capped at 86400s; lower --reruns or --reruns-delay, or speed up these tests.' in message
        assert 'Raise' not in message

    def it_does_not_advise_raising_a_limit_configured_at_the_maximum(
        self, tmp_path: Path, fake_unmutated_run: MagicMock
    ) -> None:
        fake_unmutated_run.return_value = HANGS
        session_at_maximum = GremlinSession(
            enabled=True,
            instrumented_dir=tmp_path,
            run_root=tmp_path,
            mutant_timeout=86400,
            mutant_attempt_timeout=86400,
        )

        message = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session_at_maximum, tmp_path).error_output

        assert message is not None
        assert message.endswith(
            'unmutated run did not finish in 86400s). '
            'The limit is already at the 86400s maximum; lower any reruns or rerun delays, or speed up these tests.'
        )

    def it_runs_the_exact_node_ids_under_the_session_timeout(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        _confirm_timeout_kill(_timeout(), ['t.py::test_b', 't.py::test_a'], session, tmp_path)

        assert fake_unmutated_run.call_args.args[1] == ['t.py::test_b', 't.py::test_a']
        assert fake_unmutated_run.call_args.kwargs['timeout'] == TIMEOUT_SECONDS

    def it_runs_a_selection_shared_by_many_gremlins_once(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        _confirm_timeout_kill(_timeout('g001'), ['t.py::test_a'], session, tmp_path)
        _confirm_timeout_kill(_timeout('g002'), ['t.py::test_a'], session, tmp_path)
        _confirm_timeout_kill(_timeout('g003'), ['t.py::test_a'], session, tmp_path)

        assert fake_unmutated_run.call_count == 1

    def it_runs_each_distinct_selection_separately(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        _confirm_timeout_kill(_timeout('g001'), ['t.py::test_a'], session, tmp_path)
        _confirm_timeout_kill(_timeout('g002'), ['t.py::test_b'], session, tmp_path)

        assert fake_unmutated_run.call_count == 2

    def it_downgrades_a_timeout_to_error_when_the_unmutated_selection_cannot_be_launched(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        fake_unmutated_run.return_value = UnmutatedRunOutcome(
            timed_out=False, seconds=0.0, launch_error='[Errno 2] No such file or directory'
        )

        result = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        assert result.status == GremlinResultStatus.ERROR
        assert result.error_output is not None
        assert 'could not be launched' in result.error_output
        assert result.error_output.startswith('timeout not counted as a kill: ')
        assert '[Errno 2]' in result.error_output

    @pytest.mark.parametrize(
        'result',
        [
            pytest.param(
                GremlinResult(gremlin=_gremlin(), status=GremlinResultStatus.ZAPPED, killing_test='unknown'),
                id='kill',
            ),
            pytest.param(GremlinResult(gremlin=_gremlin(), status=GremlinResultStatus.SURVIVED), id='survivor'),
            pytest.param(
                GremlinResult(gremlin=_gremlin(), status=GremlinResultStatus.ERROR, error_output='boom'), id='error'
            ),
        ],
    )
    def it_leaves_every_other_verdict_alone_without_running_anything(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path, result: GremlinResult
    ) -> None:
        assert _confirm_timeout_kill(result, ['t.py::test_a'], session, tmp_path) is result
        fake_unmutated_run.assert_not_called()


@pytest.mark.medium
class DescribeConfirmKill:
    """``_confirm_kill`` is the one entry every execution mode calls."""

    def it_confirms_a_timeout_against_the_unmutated_selection(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        fake_unmutated_run.return_value = HANGS

        result = _confirm_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        assert result.status == GremlinResultStatus.ERROR

    def it_runs_no_timed_confirmation_for_a_collection_kill(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(
            'pytest_gremlins.verdicts._collect_unmutated',
            create_autospec(_collect_unmutated, return_value=ControlRunOutcome(False, 'boom', 0.1)),
        )
        collection_kill = GremlinResult(
            gremlin=_gremlin(), status=GremlinResultStatus.ZAPPED, killing_test=COLLECTION_KILLING_TEST
        )

        result = _confirm_kill(collection_kill, ['t.py::test_a'], session, tmp_path)

        assert result.status == GremlinResultStatus.ERROR
        fake_unmutated_run.assert_not_called()

    def it_confirms_an_empty_selection_once_as_the_whole_suite(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        _confirm_kill(_timeout('g001'), [], session, tmp_path)
        _confirm_kill(_timeout('g002'), [], session, tmp_path)

        assert fake_unmutated_run.call_count == 1
        assert fake_unmutated_run.call_args.args[1] == []

    def it_names_the_whole_suite_when_the_selection_is_empty(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        fake_unmutated_run.return_value = HANGS

        message = _confirm_kill(_timeout(), [], session, tmp_path).error_output

        assert message is not None
        assert 'the whole suite' in message


@pytest.mark.medium
class DescribeTimeoutConfirmationHeadroom:
    """An unmutated run that finishes, but not comfortably inside the limit, is too close to call."""

    @pytest.mark.parametrize('fraction', [0.6, 0.99])
    def it_downgrades_a_timeout_when_the_unmutated_run_uses_more_than_the_headroom(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path, fraction: float
    ) -> None:
        fake_unmutated_run.return_value = UnmutatedRunOutcome(timed_out=False, seconds=fraction * TIMEOUT_SECONDS)

        result = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        assert result.status == GremlinResultStatus.ERROR
        assert (result.error_output or '').startswith(TIMEOUT_NOT_CONFIRMED_PREFIX)

    @pytest.mark.parametrize('fraction', [0.01, 0.4, TIMEOUT_CONFIRMATION_HEADROOM])
    def it_keeps_a_timeout_when_the_unmutated_run_fits_in_the_headroom(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path, fraction: float
    ) -> None:
        fake_unmutated_run.return_value = UnmutatedRunOutcome(timed_out=False, seconds=fraction * TIMEOUT_SECONDS)

        result = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        assert result.status == GremlinResultStatus.TIMEOUT

    def it_gives_the_headroom_as_half_the_limit(self) -> None:
        assert TIMEOUT_CONFIRMATION_HEADROOM == 0.5

    def it_reports_the_measured_seconds_the_limit_and_the_ways_to_raise_it(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        fake_unmutated_run.return_value = UnmutatedRunOutcome(timed_out=False, seconds=4.5)

        message = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path).error_output

        assert message is not None
        assert '4.5s' in message
        assert f'{TIMEOUT_SECONDS}s' in message
        assert '--gremlin-mutant-timeout' in message
        assert '[tool.pytest-gremlins].mutant_timeout' in message

    def it_does_not_cache_a_timeout_downgraded_for_lack_of_headroom(
        self, session: GremlinSession, fake_unmutated_run: MagicMock, tmp_path: Path
    ) -> None:
        # cast: create_autospec returns Any; the test reads the mock's call records, which IncrementalCache lacks
        cache = cast('MagicMock', create_autospec(IncrementalCache, instance=True))
        session.cache_enabled = True
        session.cache = cache
        session.source_hashes = {'/path/to/source.py': 'hash'}
        fake_unmutated_run.return_value = UnmutatedRunOutcome(timed_out=False, seconds=0.6 * TIMEOUT_SECONDS)
        downgraded = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        _cache_gremlin_result(_gremlin(), [], downgraded, session)

        cache.cache_result_deferred.assert_not_called()


@pytest.mark.medium
class DescribeCachingOfDowngradedTimeouts:
    @pytest.fixture
    def cached_session(self, tmp_path: Path) -> tuple[GremlinSession, MagicMock]:
        # cast: create_autospec returns Any; the test reads the mock's call records, which IncrementalCache lacks
        cache = cast('MagicMock', create_autospec(IncrementalCache, instance=True))
        session = GremlinSession(
            enabled=True,
            cache_enabled=True,
            cache=cache,
            source_hashes={'/path/to/source.py': 'hash'},
            instrumented_dir=tmp_path,
            run_root=tmp_path,
            mutant_timeout=TIMEOUT_SECONDS,
        )
        return session, cache

    def it_caches_a_confirmed_timeout(self, cached_session: tuple[GremlinSession, MagicMock]) -> None:
        session, cache = cached_session

        _cache_gremlin_result(_gremlin(), [], _timeout(), session)

        cache.cache_result_deferred.assert_called_once()

    def it_does_not_cache_a_timeout_downgraded_to_error(
        self,
        cached_session: tuple[GremlinSession, MagicMock],
        fake_unmutated_run: MagicMock,
        tmp_path: Path,
    ) -> None:
        session, cache = cached_session
        fake_unmutated_run.return_value = HANGS
        downgraded = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        _cache_gremlin_result(_gremlin(), [], downgraded, session)

        cache.cache_result_deferred.assert_not_called()

    def it_does_not_cache_a_timeout_with_a_launch_error(
        self,
        cached_session: tuple[GremlinSession, MagicMock],
        fake_unmutated_run: MagicMock,
        tmp_path: Path,
    ) -> None:
        session, cache = cached_session
        fake_unmutated_run.return_value = UnmutatedRunOutcome(
            timed_out=False, seconds=0.0, launch_error='[Errno 2] No such file or directory'
        )
        error_result = _confirm_timeout_kill(_timeout(), ['t.py::test_a'], session, tmp_path)

        _cache_gremlin_result(_gremlin(), [], error_result, session)

        cache.cache_result_deferred.assert_not_called()
