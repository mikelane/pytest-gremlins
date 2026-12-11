"""start_registered and end_registered: a caller-polled command with the same tree cleanup as run_bounded (#983)."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from process_helpers import (  # type: ignore[import-not-found]
    environment_without_coverage_hook,
    is_gone,
    python,
)
import pytest

from pytest_gremlins import process_tree

SLEEPER = 'import time\ntime.sleep(3600)\n'
BOTH_STREAMS = 'import sys\nprint("to-out")\nprint("to-err", file=sys.stderr)\n'


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='process groups and signals are POSIX')
class DescribeStartRegistered:
    def it_sends_stdout_and_stderr_to_the_output_file(self, tmp_path: Path) -> None:
        log = tmp_path / 'log'
        with log.open('wb') as output:
            process = process_tree.start_registered(
                python(BOTH_STREAMS), cwd=str(tmp_path), env=environment_without_coverage_hook(), output=output
            )
            process.wait(timeout=30)
        process_tree.end_registered(process)

        assert sorted(log.read_text().split()) == ['to-err', 'to-out']

    def it_registers_the_command_until_it_is_ended(self, tmp_path: Path) -> None:
        with (tmp_path / 'log').open('wb') as output:
            process = process_tree.start_registered(
                python(SLEEPER), cwd=str(tmp_path), env=environment_without_coverage_hook(), output=output
            )
        registered = process_tree.live_command_count()

        process_tree.end_registered(process)

        assert (registered, process_tree.live_command_count()) == (1, 0)

    def it_ends_the_command_and_re_raises_when_registering_it_is_interrupted(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        started: list[subprocess.Popen[bytes]] = []
        real_start = process_tree._start

        def record_start(*args: object, **kwargs: object) -> subprocess.Popen[bytes]:
            process = real_start(*args, **kwargs)  # type: ignore[arg-type]
            started.append(process)
            return process

        def interrupted(_process: subprocess.Popen[bytes]) -> None:
            raise KeyboardInterrupt

        monkeypatch.setattr(process_tree, '_start', record_start)
        monkeypatch.setattr(process_tree, '_register', interrupted)

        with (tmp_path / 'log').open('wb') as output, pytest.raises(KeyboardInterrupt):
            process_tree.start_registered(
                python(SLEEPER), cwd=str(tmp_path), env=environment_without_coverage_hook(), output=output
            )

        assert (started[0].returncode is not None, is_gone(started[0].pid), process_tree.live_command_count()) == (
            True,
            True,
            0,
        )


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='process groups and signals are POSIX')
class DescribeEndRegistered:
    def it_kills_a_running_command_and_reaps_it(self, tmp_path: Path) -> None:
        with (tmp_path / 'log').open('wb') as output:
            process = process_tree.start_registered(
                python(SLEEPER), cwd=str(tmp_path), env=environment_without_coverage_hook(), output=output
            )

        process_tree.end_registered(process)

        assert (process.returncode is not None, is_gone(process.pid)) == (True, True)

    def it_unregisters_the_command_even_when_killing_it_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        with (tmp_path / 'log').open('wb') as output:
            process = process_tree.start_registered(
                python(SLEEPER), cwd=str(tmp_path), env=dict(os.environ), output=output
            )
        real_kill_tree = process_tree._kill_tree

        def failing_kill(_process: subprocess.Popen[bytes]) -> None:
            raise OSError('kill failed')

        monkeypatch.setattr(process_tree, '_kill_tree', failing_kill)
        try:
            with pytest.raises(OSError, match='kill failed'):
                process_tree.end_registered(process)
            remaining = process_tree.live_command_count()
        finally:
            real_kill_tree(process)
            process.wait()

        assert remaining == 0
