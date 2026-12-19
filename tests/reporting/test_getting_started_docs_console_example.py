"""Both terminal-output examples in docs/guide/getting-started.md must be what the summary prints (issue #1195).

Each test runs the pytest terminal summary for the counts its example shows and compares the documented lines
exactly, line for line. Header and closing separators are left out: pytest sizes them to the terminal width.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)
from tests.reporting.test_reports_docs_console_example import (
    REPO_ROOT,
    _printed_lines,
)

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult

GETTING_STARTED = REPO_ROOT / 'docs' / 'guide' / 'getting-started.md'
FIRST_RUN_INTRO = 'The mutation report at the end of the run looks like this'
RERUN_INTRO = 'Now you should see:'
CALCULATOR = '/home/you/calc/calculator.py'

pytestmark = pytest.mark.usefixtures('hooks_read_global_session')


def _documented_block(after: str) -> list[str]:
    guide = GETTING_STARTED.read_text(encoding='utf-8')
    return guide.split(after, 1)[1].split('```text\n', 1)[1].split('```', 1)[0].splitlines()


def _first_run_results(make_result: MakeResult) -> list[GremlinResult]:
    """12 gremlins: 9 zapped and the 3 survivors on line 8 of calculator.py."""
    return (
        [make_result(GremlinResultStatus.ZAPPED)] * 9
        + [
            make_result(
                GremlinResultStatus.SURVIVED,
                file_path=CALCULATOR,
                line_number=8,
                description='> to >=',
                operator_name='comparison',
            )
        ]
        + [
            make_result(
                GremlinResultStatus.SURVIVED,
                file_path=CALCULATOR,
                line_number=8,
                description='boundary shift +/-1',
                operator_name='boundary',
            )
        ]
        * 2
    )


@pytest.mark.medium
class DescribeGettingStartedDocsConsoleExample:
    def it_matches_the_whole_report_the_summary_prints_for_the_first_run(self, make_result: MakeResult) -> None:
        documented = _documented_block(FIRST_RUN_INTRO)

        printed = _printed_lines(_first_run_results(make_result))

        assert documented[1:-1] == printed[1:-1]

    def it_matches_the_whole_report_the_summary_prints_for_the_rerun(self, make_result: MakeResult) -> None:
        documented = _documented_block(RERUN_INTRO)

        printed = _printed_lines([make_result(GremlinResultStatus.ZAPPED)] * 12)

        assert documented[1:-1] == printed[1:-1]

    def it_does_not_claim_the_console_omits_the_mutation_score(self) -> None:
        guide = GETTING_STARTED.read_text(encoding='utf-8')

        assert "The console doesn't print it" not in guide
