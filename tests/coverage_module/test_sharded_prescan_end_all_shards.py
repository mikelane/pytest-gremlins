"""An interrupt while the sharded pre-scan ends its shards must not leave the remaining shards running (#983)."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from unittest import mock

import pytest

from pytest_gremlins import process_tree
from pytest_gremlins.coverage import sharded_prescan

_SLEEP_FOREVER = 'import time; time.sleep(60)'


def _fake_shards(count: int) -> list[subprocess.Popen[bytes]]:
    return [mock.create_autospec(subprocess.Popen, instance=True) for _ in range(count)]


@pytest.mark.small
class DescribeEndAllShardsErrors:
    def it_ends_every_shard_when_ending_the_first_is_interrupted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        shards = _fake_shards(2)
        end_registered = mock.create_autospec(process_tree.end_registered, side_effect=[KeyboardInterrupt(), None])
        monkeypatch.setattr(process_tree, 'end_registered', end_registered)

        with pytest.raises(KeyboardInterrupt):
            sharded_prescan._end_all_shards(shards)

        assert end_registered.call_args_list == [mock.call(shards[0]), mock.call(shards[1])]

    def it_re_raises_the_first_error_after_ending_every_shard(self, monkeypatch: pytest.MonkeyPatch) -> None:
        shards = _fake_shards(3)
        first = KeyboardInterrupt()
        end_registered = mock.create_autospec(
            process_tree.end_registered, side_effect=[first, RuntimeError('second'), None]
        )
        monkeypatch.setattr(process_tree, 'end_registered', end_registered)

        with pytest.raises(KeyboardInterrupt) as raised:
            sharded_prescan._end_all_shards(shards)

        assert (raised.value, end_registered.call_count) == (first, 3)

    def it_ends_each_shard_once_without_raising_when_every_shard_ends_cleanly(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shards = _fake_shards(2)
        end_registered = mock.create_autospec(process_tree.end_registered, return_value=None)
        monkeypatch.setattr(process_tree, 'end_registered', end_registered)

        sharded_prescan._end_all_shards(shards)

        assert end_registered.call_args_list == [mock.call(shards[0]), mock.call(shards[1])]


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='shard pids and process groups are POSIX')
class DescribeEndAllShardsWithRealShards:
    def it_kills_and_reaps_every_registered_shard(self, tmp_path: Path) -> None:
        shards: list[subprocess.Popen[bytes]] = []
        for index in range(2):
            with (tmp_path / f'out{index}').open('wb') as output:
                shards.append(
                    process_tree.start_registered(
                        [sys.executable, '-c', _SLEEP_FOREVER], cwd=str(tmp_path), env=dict(os.environ), output=output
                    )
                )

        sharded_prescan._end_all_shards(shards)

        assert ([shard.returncode is not None for shard in shards], process_tree.live_command_count()) == (
            [True, True],
            0,
        )
