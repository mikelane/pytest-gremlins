"""One mapping from a gremlin subprocess's exit code and recorded failure to its verdict, for every call site."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

import pytest

from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    GREMLIN_COLLECTION_FAILED_EXIT_CODE,
    UNKNOWN_KILLING_TEST,
)
from pytest_gremlins.parallel.first_failure import (
    FIRST_FAILURE_FILE_ENV_VAR,
    RecordedFailure,
)
from pytest_gremlins.parallel.run_scoring import (
    ScoredRun,
    run_and_score,
    score_returncode,
)
from pytest_gremlins.reporting.results import GremlinResultStatus

RECORDED = RecordedFailure('test_x.py::test_a', 'setup')

WRITES_RECORD_THEN_EXITS = """
import json, os, sys
with open(os.environ[{env_var!r}], 'w') as record:
    json.dump({{'node_id': 'test_x.py::test_b', 'phase': 'teardown'}}, record)
sys.exit({returncode})
"""


def _child(returncode: int) -> list[str]:
    source = WRITES_RECORD_THEN_EXITS.format(env_var=FIRST_FAILURE_FILE_ENV_VAR, returncode=returncode)
    return [sys.executable, '-c', source]


@pytest.mark.small
class DescribeScoreReturncode:
    def it_names_the_recorded_test_and_phase_of_a_kill(self) -> None:
        scored = score_returncode(1, b'', RECORDED)

        assert scored == ScoredRun(GremlinResultStatus.ZAPPED, 'test_x.py::test_a', 'setup')

    def it_calls_a_kill_with_no_recorded_failure_unknown(self) -> None:
        scored = score_returncode(1, b'', None)

        assert scored == ScoredRun(GremlinResultStatus.ZAPPED, UNKNOWN_KILLING_TEST)

    def it_scores_a_passing_run_as_a_survivor_whatever_was_recorded(self) -> None:
        scored = score_returncode(0, b'', RECORDED)

        assert scored == ScoredRun(GremlinResultStatus.SURVIVED)

    def it_scores_a_suite_that_failed_to_load_as_a_collection_kill(self) -> None:
        scored = score_returncode(GREMLIN_COLLECTION_FAILED_EXIT_CODE, b'', RECORDED)

        assert scored == ScoredRun(GremlinResultStatus.ZAPPED, COLLECTION_KILLING_TEST, 'collection')

    def it_scores_a_usage_error_as_an_error_that_names_no_test(self) -> None:
        scored = score_returncode(4, b'ERROR: unrecognized arguments', RECORDED)

        assert (scored.status, scored.killing_test, scored.failure_phase) == (GremlinResultStatus.ERROR, None, None)

    def it_explains_an_error_with_the_childs_stderr(self) -> None:
        scored = score_returncode(4, b'ERROR: unrecognized arguments', None)

        assert 'unrecognized arguments' in scored.error_output


@pytest.mark.medium
class DescribeRunAndScore:
    def it_reads_the_failure_the_child_recorded(self, tmp_path: Path) -> None:
        scored = run_and_score(_child(1), cwd=str(tmp_path), env=dict(os.environ), timeout=30)

        assert scored == ScoredRun(GremlinResultStatus.ZAPPED, 'test_x.py::test_b', 'teardown')

    def it_falls_back_to_unknown_when_the_child_recorded_nothing(self, tmp_path: Path) -> None:
        command = [sys.executable, '-c', 'import sys; sys.exit(1)']

        scored = run_and_score(command, cwd=str(tmp_path), env=dict(os.environ), timeout=30)

        assert scored == ScoredRun(GremlinResultStatus.ZAPPED, UNKNOWN_KILLING_TEST)

    def it_gives_each_run_a_fresh_record_file(self, tmp_path: Path) -> None:
        run_and_score(_child(1), cwd=str(tmp_path), env=dict(os.environ), timeout=30)
        command = [sys.executable, '-c', 'import sys; sys.exit(1)']

        scored = run_and_score(command, cwd=str(tmp_path), env=dict(os.environ), timeout=30)

        assert scored.killing_test == UNKNOWN_KILLING_TEST

    def it_lets_a_timeout_propagate(self, tmp_path: Path) -> None:
        command = [sys.executable, '-c', 'import time; time.sleep(30)']

        with pytest.raises(subprocess.TimeoutExpired):
            run_and_score(command, cwd=str(tmp_path), env=dict(os.environ), timeout=0.5)
