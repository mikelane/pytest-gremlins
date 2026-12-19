"""The console example in docs/guide/reports.md must match what the summary prints for its counts (issue #1195)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.console import (
    errored_gremlin_lines,
    evaluation_lines,
)
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult

REPO_ROOT = Path(__file__).resolve().parents[2]
EXAMPLE_START = '======================= pytest-gremlins mutation report ========================'


def _documented_example() -> str:
    guide = (REPO_ROOT / 'docs' / 'guide' / 'reports.md').read_text(encoding='utf-8')
    return guide.split(EXAMPLE_START, 1)[1].split('```', 1)[0]


def _example_score(make_result: MakeResult) -> MutationScore:
    """The counts the example shows: 142 zapped, 18 survived, 5 timeouts, 2 errors, one with output."""
    return MutationScore.from_results(
        [make_result(GremlinResultStatus.ZAPPED)] * 142
        + [make_result(GremlinResultStatus.SURVIVED)] * 18
        + [make_result(GremlinResultStatus.TIMEOUT)] * 5
        + [
            make_result(
                GremlinResultStatus.ERROR,
                file_path='/home/you/project/src/db.py',
                line_number=12,
                error_output="Traceback...\nImportError: cannot import name 'connect'",
            ),
            make_result(GremlinResultStatus.ERROR),
        ]
    )


@pytest.mark.medium
class DescribeReportsDocsConsoleExample:
    def it_shows_the_evaluation_lines_the_summary_prints_for_its_counts(self, make_result: MakeResult) -> None:
        example = _documented_example()

        missing = [line for line in evaluation_lines(_example_score(make_result)) if line not in example]

        assert missing == []

    def it_shows_the_errored_section_the_summary_prints_for_its_counts(self, make_result: MakeResult) -> None:
        example = _documented_example()

        missing = [line for line in errored_gremlin_lines(_example_score(make_result)) if line not in example]

        assert missing == []
