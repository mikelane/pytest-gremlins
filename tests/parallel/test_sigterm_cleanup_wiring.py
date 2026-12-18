"""The worker pools and the mutation run install the SIGTERM cleanup of live test commands (#975)."""

from __future__ import annotations

import ast
import multiprocessing
from types import SimpleNamespace
from typing import (
    TYPE_CHECKING,
    cast,
)

import pytest

from pytest_gremlins import (
    plugin,
    process_tree,
    verdicts,
)
from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel import (
    persistent_pool,
    pool,
)
from pytest_gremlins.parallel.exit_codes import COLLECTION_KILLING_TEST
from pytest_gremlins.parallel.persistent_pool import (
    PersistentWorkerPool,
    _ProgressSender,
)
from pytest_gremlins.parallel.pool import WorkerPool
from pytest_gremlins.parallel.pool_config import PoolConfig
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)
from tests.parallel.executor_stand_ins import StandInExecutor

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterator,
    )
    from multiprocessing.context import BaseContext
    from pathlib import Path


class _RecordingExecutor(StandInExecutor):
    created_with: dict[str, object] = {}  # noqa: RUF012 - read back by the tests

    def __init__(
        self,
        max_workers: int | None = None,
        mp_context: BaseContext | None = None,
        initializer: Callable[..., object] | None = None,
        initargs: tuple[object, ...] = (),
    ) -> None:
        type(self).created_with = {
            'max_workers': max_workers,
            'mp_context': mp_context,
            'initializer': initializer,
            'initargs': initargs,
        }
        super().__init__()


@pytest.fixture
def start_reports() -> Iterator[pool._ProgressSender]:
    reader, writer = multiprocessing.Pipe(duplex=False)
    yield pool._ProgressSender(connection=writer, lock=multiprocessing.Lock())
    reader.close()
    writer.close()


@pytest.fixture
def progress_sender() -> Iterator[_ProgressSender]:
    reader, writer = multiprocessing.Pipe(duplex=False)
    yield _ProgressSender(connection=writer, lock=multiprocessing.Lock())
    reader.close()
    writer.close()


@pytest.mark.medium
class DescribeWorkerPoolsInstallSigtermCleanup:
    def it_gives_the_worker_pool_workers_the_sigterm_cleanup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_RecordingExecutor, 'created_with', {})  # no stale value from another test
        monkeypatch.setattr(pool, 'ProcessPoolExecutor', _RecordingExecutor)

        with WorkerPool(max_workers=1):
            pass

        assert _RecordingExecutor.created_with['initializer'] is pool._init_worker

    def it_keeps_the_sigterm_cleanup_when_the_worker_also_reports_its_starts(
        self, monkeypatch: pytest.MonkeyPatch, start_reports: pool._ProgressSender
    ) -> None:
        calls: list[str] = []
        monkeypatch.setattr(process_tree, 'install_worker_sigterm_cleanup', lambda: calls.append('sigterm cleanup'))
        monkeypatch.setattr(pool, '_start_reports', None)

        pool._init_worker(start_reports)

        assert (calls, pool._start_reports is start_reports) == (['sigterm cleanup'], True)

    def it_gives_the_persistent_pool_workers_the_sigterm_cleanup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_RecordingExecutor, 'created_with', {})  # no stale value from another test
        monkeypatch.setattr(persistent_pool, 'ProcessPoolExecutor', _RecordingExecutor)

        with PersistentWorkerPool.from_config(PoolConfig(max_workers=1, warmup=False)):
            pass

        assert _RecordingExecutor.created_with['initializer'] is persistent_pool._init_batch_worker

    def it_keeps_the_sigterm_cleanup_when_a_batch_worker_also_reports_its_progress(
        self, monkeypatch: pytest.MonkeyPatch, progress_sender: _ProgressSender
    ) -> None:
        calls: list[str] = []
        monkeypatch.setattr(process_tree, 'install_worker_sigterm_cleanup', lambda: calls.append('sigterm cleanup'))
        monkeypatch.setattr(persistent_pool, '_progress_sender', None)

        persistent_pool._init_batch_worker(progress_sender)

        assert (calls, persistent_pool._progress_sender is progress_sender) == (['sigterm cleanup'], True)


@pytest.mark.small
class DescribeConfirmationThreadPoolInterrupt:
    def it_kills_the_live_commands_when_the_confirmation_pool_is_interrupted(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        was_killed: list[bool] = []

        def interrupted(*_args: object) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(verdicts, '_collect_unmutated', interrupted)
        monkeypatch.setattr(process_tree, 'kill_live_commands', lambda: was_killed.append(True))
        gremlin = Gremlin(
            gremlin_id='g001',
            file_path='t.py',
            line_number=1,
            original_node=ast.parse('x > 0', mode='eval').body,
            mutated_node=ast.parse('x >= 0', mode='eval').body,
            operator_name='comparison',
            description='x > 0 -> x >= 0',
        )
        collection_kill = GremlinResult(
            gremlin=gremlin, status=GremlinResultStatus.ZAPPED, killing_test=COLLECTION_KILLING_TEST
        )
        # cast: the code under test reads only these two fields of the session; a real one needs a running plugin
        gremlin_session = cast('plugin.GremlinSession', SimpleNamespace(unmutated_load_checks={}, parallel_workers=1))

        with pytest.raises(KeyboardInterrupt):
            verdicts._prefill_collection_kill_confirmations([(collection_kill, ['t.py::t'])], gremlin_session, tmp_path)

        assert was_killed == [True]
