"""register_helper and unregister_helper: a long-lived helper process ends with the caller's test commands."""

from __future__ import annotations

from pathlib import Path
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins import process_tree
from tests.process_helpers import (
    environment_without_coverage_hook,
    is_gone,
    python,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

SLEEPER = 'import time\ntime.sleep(3600)\n'


@pytest.fixture
def helper(tmp_path: Path) -> Iterator[subprocess.Popen[bytes]]:
    process = subprocess.Popen(  # Intentional: a helper process for the test
        python(SLEEPER), cwd=tmp_path, env=environment_without_coverage_hook(), start_new_session=True
    )
    yield process
    process.kill()
    process.wait()
    process_tree.unregister_helper(process)


@pytest.mark.medium
@pytest.mark.skipif(sys.platform == 'win32', reason='process groups and signals are POSIX')
class DescribeRegisterHelper:
    def it_ends_a_registered_helper_with_the_live_commands(self, helper: subprocess.Popen[bytes]) -> None:
        process_tree.register_helper(helper)

        process_tree.kill_live_commands()
        helper.wait(timeout=30)

        assert is_gone(helper.pid)

    def it_leaves_an_unregistered_helper_running(self, helper: subprocess.Popen[bytes]) -> None:
        process_tree.register_helper(helper)
        process_tree.unregister_helper(helper)

        process_tree.kill_live_commands()

        assert helper.poll() is None
