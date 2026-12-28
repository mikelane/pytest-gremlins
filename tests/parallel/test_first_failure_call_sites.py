"""A killed gremlin names the child's first failing test and its phase on the serial, parallel and batch paths."""

from __future__ import annotations

import ast
from pathlib import Path
import sys

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel import (
    persistent_pool,
    pool,
)
from pytest_gremlins.parallel.first_failure import FIRST_FAILURE_FILE_ENV_VAR
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.verdicts import _test_gremlin

RECORDS_A_SETUP_FAILURE_THEN_FAILS = [
    sys.executable,
    '-c',
    f"""
import json, os, sys
with open(os.environ[{FIRST_FAILURE_FILE_ENV_VAR!r}], 'w') as record:
    json.dump({{'node_id': 'tests/test_x.py::test_a', 'phase': 'setup'}}, record)
sys.exit(1)
""",
]

EXPECTED = (GremlinResultStatus.ZAPPED, 'tests/test_x.py::test_a', 'setup')


@pytest.fixture
def sample_gremlin() -> Gremlin:
    return Gremlin(
        gremlin_id='g001',
        file_path='/path/to/source.py',
        line_number=42,
        original_node=ast.parse('x > 0', mode='eval').body,
        mutated_node=ast.parse('x >= 0', mode='eval').body,
        operator_name='ComparisonOperatorSwap',
        description='> to >=',
    )


@pytest.fixture(autouse=True)
def _no_coverage_in_children(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)


@pytest.mark.medium
class DescribeFirstFailureAtEveryCallSite:
    def it_names_the_failing_test_in_the_sequential_path(self, tmp_path: Path, sample_gremlin: Gremlin) -> None:
        result = _test_gremlin(
            sample_gremlin,
            RECORDS_A_SETUP_FAILURE_THEN_FAILS,
            tmp_path,
            instrumented_dir=None,
            timeout=30,
            run_root=None,
        )

        assert (result.status, result.killing_test, result.failure_phase) == EXPECTED

    def it_names_the_failing_test_in_the_parallel_pool(self, tmp_path: Path) -> None:
        result = pool._run_gremlin_test('g001', RECORDS_A_SETUP_FAILURE_THEN_FAILS, str(tmp_path), {}, timeout=30)

        assert (result.status, result.killing_test, result.failure_phase) == EXPECTED

    def it_names_the_failing_test_in_the_persistent_pool_batch_path(self, tmp_path: Path) -> None:
        results = persistent_pool._run_gremlin_batch(
            ['g001', 'g002'], RECORDS_A_SETUP_FAILURE_THEN_FAILS, str(tmp_path), {}, timeout=30
        )

        first, second = results
        assert (
            (first.status, first.killing_test, first.failure_phase),
            (second.status, second.killing_test, second.failure_phase),
        ) == (EXPECTED, EXPECTED)
