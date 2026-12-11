"""A timed-out gremlin's Stryker statusReason must keep the evidence of where it hung (#984)."""

from __future__ import annotations

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.parallel.lightweight import describe_timeout_output
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore
from pytest_gremlins.reporting.stryker_export import StrykerExporter

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_gremlins.reporting.results import GremlinResult


@pytest.fixture(autouse=True)
def _no_source_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr('pytest_gremlins.reporting.stryker_export.read_source', lambda _path: '')


@pytest.mark.small
class DescribeStrykerTimeoutStatusReason:
    def it_keeps_the_stderr_tail_of_a_timeout_in_the_status_reason(
        self, make_result: Callable[..., GremlinResult]
    ) -> None:
        expired = subprocess.TimeoutExpired(
            ['pytest'], 1, output=b'o' * 1000, stderr=b'HUNG_IN tests/test_slow.py::test_loop'
        )
        result = make_result(GremlinResultStatus.TIMEOUT, error_output=describe_timeout_output(expired))
        score = MutationScore.from_results([result])

        data = json.loads(StrykerExporter().to_json(score))
        mutant = data['files']['test.py']['mutants'][0]

        assert 'HUNG_IN tests/test_slow.py::test_loop' in mutant['statusReason']

    def it_keeps_the_stdout_tail_of_a_timeout_that_printed_only_stdout(
        self, make_result: Callable[..., GremlinResult]
    ) -> None:
        expired = subprocess.TimeoutExpired(['pytest'], 1, output=b'x' * 1500 + b'LAST_LINE', stderr=None)
        result = make_result(GremlinResultStatus.TIMEOUT, error_output=describe_timeout_output(expired))
        score = MutationScore.from_results([result])

        data = json.loads(StrykerExporter().to_json(score))
        reason = data['files']['test.py']['mutants'][0]['statusReason']

        assert reason.endswith('LAST_LINE')
        assert len(reason) == 500

    def it_keeps_the_head_of_a_long_error_output_in_the_status_reason(
        self, make_result: Callable[..., GremlinResult]
    ) -> None:
        output = 'ValueError: boom' + 'x' * 1500 + 'TAIL_MARKER'
        result = make_result(GremlinResultStatus.ERROR, error_output=output)
        score = MutationScore.from_results([result])

        data = json.loads(StrykerExporter().to_json(score))
        reason = data['files']['test.py']['mutants'][0]['statusReason']

        assert reason == output[:500]
        assert reason.startswith('ValueError: boom')
        assert 'TAIL_MARKER' not in reason
