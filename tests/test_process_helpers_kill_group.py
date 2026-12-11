"""``kill_process_group`` tolerates a group that is already gone or kept only by an unreaped leader (#1110)."""

from __future__ import annotations

import os
import signal
import sys

from process_helpers import kill_process_group  # type: ignore[import-not-found]
import pytest

LEADER_PID = 4242


@pytest.mark.small
@pytest.mark.skipif(sys.platform == 'win32', reason='process groups are POSIX only')
class DescribeKillProcessGroup:
    def it_sigkills_the_group_led_by_the_pid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        sent: list[tuple[int, int]] = []
        monkeypatch.setattr(os, 'killpg', lambda group, sig: sent.append((group, sig)))

        kill_process_group(LEADER_PID)

        assert sent == [(LEADER_PID, signal.SIGKILL)]

    def it_tolerates_eperm_from_a_group_kept_by_an_unreaped_leader(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def killpg_of_a_zombie_leader(_group: int, _sig: int) -> None:
            raise PermissionError(1, 'Operation not permitted')

        monkeypatch.setattr(os, 'killpg', killpg_of_a_zombie_leader)

        kill_process_group(LEADER_PID)

    def it_tolerates_esrch_from_a_group_that_is_gone(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def killpg_of_a_gone_group(_group: int, _sig: int) -> None:
            raise ProcessLookupError(3, 'No such process')

        monkeypatch.setattr(os, 'killpg', killpg_of_a_gone_group)

        kill_process_group(LEADER_PID)

    def it_lets_any_other_os_error_through(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def killpg_with_an_invalid_signal(_group: int, _sig: int) -> None:
            raise OSError(22, 'Invalid argument')

        monkeypatch.setattr(os, 'killpg', killpg_with_an_invalid_signal)

        with pytest.raises(OSError, match='Invalid argument'):
            kill_process_group(LEADER_PID)
