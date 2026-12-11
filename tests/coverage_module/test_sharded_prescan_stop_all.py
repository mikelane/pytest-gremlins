"""An interrupt while the sharded pre-scan ends its shards must not leave the remaining shards running (#983)."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from pytest_gremlins import process_tree
from pytest_gremlins.coverage import sharded_prescan

_SLEEP_FOREVER = 'import time; time.sleep(60)'


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='shard pids and process groups are POSIX')
class DescribeStopAll:
    def it_ends_every_shard_even_when_ending_the_first_is_interrupted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        shards: list[subprocess.Popen[bytes]] = []
        for index in range(2):
            with (tmp_path / f'out{index}').open('wb') as output:
                shards.append(
                    process_tree.start_registered(
                        [sys.executable, '-c', _SLEEP_FOREVER], cwd=str(tmp_path), env=dict(os.environ), output=output
                    )
                )
        real_end_registered = process_tree.end_registered
        calls: list[subprocess.Popen[bytes]] = []

        def interrupt_the_first(process: subprocess.Popen[bytes]) -> None:
            calls.append(process)
            if len(calls) == 1:
                raise KeyboardInterrupt
            real_end_registered(process)

        monkeypatch.setattr(process_tree, 'end_registered', interrupt_the_first)
        try:
            with pytest.raises(KeyboardInterrupt):
                sharded_prescan._stop_all(shards)
            still_running = [shard.poll() is None for shard in shards]
        finally:
            for shard in shards:
                real_end_registered(shard)

        assert still_running[1] is False
