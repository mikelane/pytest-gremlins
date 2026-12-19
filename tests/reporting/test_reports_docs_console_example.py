"""Every terminal-output example in docs/guide/reports.md must be what the summary prints (issue #1195).

Each test runs the pytest terminal summary for the counts its example shows and compares the documented lines
exactly, line for line. Header and closing separators are left out: pytest sizes them to the terminal width.
"""

from __future__ import annotations

from itertools import groupby
from pathlib import Path
from typing import TYPE_CHECKING
from unittest.mock import MagicMock

from _pytest.terminal import TerminalReporter
import pytest

from pytest_gremlins import plugin
from pytest_gremlins.plugin import GremlinSession
from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)

if TYPE_CHECKING:
    from tests.reporting.fixture_types import MakeResult

REPO_ROOT = Path(__file__).resolve().parents[2]
MAIN_EXAMPLE_HEADING = '### Example Output'
PARTIAL_EXAMPLE_INTRO = 'A `partial` run prints:'
FAILED_EXAMPLE_INTRO = 'A `failed` run prints no score, because it says nothing about your tests:'

pytestmark = pytest.mark.usefixtures('hooks_read_global_session')


def _documented_block(after: str) -> list[str]:
    guide = (REPO_ROOT / 'docs' / 'guide' / 'reports.md').read_text(encoding='utf-8')
    return guide.split(after, 1)[1].split('```text\n', 1)[1].split('```', 1)[0].splitlines()


def _printed_lines(results: list[GremlinResult]) -> list[str]:
    """Run the terminal summary and return every line it wrote, the header and closing separator included."""
    lines: list[str] = []
    reporter = MagicMock(spec=TerminalReporter)
    reporter.write_line = lambda text='': lines.append(text)
    reporter.write_sep = lambda char, text: lines.append(f'{char} {text}')
    config = MagicMock()  # pytest.Config sets attrs dynamically; bare-mock: ok
    plugin._set_session(GremlinSession(enabled=True, gremlins=[result.gremlin for result in results], results=results))
    plugin.pytest_terminal_summary(reporter, 0, config)
    return lines


def _paragraphs(lines: list[str]) -> list[list[str]]:
    return [list(group) for is_blank, group in groupby(lines, key=lambda line: line == '') if not is_blank]


def _main_example_results(make_result: MakeResult) -> list[GremlinResult]:
    """142 zapped, 3 survived, 5 timeouts, 2 errors of which one has output: the 3 survivors are all listed."""
    return (
        [make_result(GremlinResultStatus.ZAPPED)] * 142
        + [
            make_result(
                GremlinResultStatus.SURVIVED,
                file_path='/home/you/project/src/auth.py',
                line_number=42,
                description='> to >=',
                operator_name='comparison',
            ),
            make_result(
                GremlinResultStatus.SURVIVED,
                file_path='/home/you/project/src/utils.py',
                line_number=17,
                description='+ to -',
                operator_name='arithmetic',
            ),
            make_result(
                GremlinResultStatus.SURVIVED,
                file_path='/home/you/project/src/api.py',
                line_number=88,
                description='return value to None',
                operator_name='return',
            ),
        ]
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


def _partial_example_results(make_result: MakeResult) -> list[GremlinResult]:
    """10 gremlins: 7 zapped, 1 survived, 2 errored, so 8 reached a verdict."""
    return (
        [make_result(GremlinResultStatus.ZAPPED)] * 7
        + [make_result(GremlinResultStatus.SURVIVED)]
        + [make_result(GremlinResultStatus.ERROR)] * 2
    )


def _failed_example_results(make_result: MakeResult) -> list[GremlinResult]:
    """12 errors, one listed with its output, so the other 11 have none."""
    return [
        make_result(
            GremlinResultStatus.ERROR,
            file_path='/home/you/project/src/auth.py',
            line_number=42,
            error_output='Traceback...\nRuntimeError: the gremlin run cannot continue',
        )
    ] + [make_result(GremlinResultStatus.ERROR)] * 11


@pytest.mark.medium
class DescribeReportsDocsConsoleExample:
    def it_matches_the_whole_report_the_summary_prints_for_the_main_example(self, make_result: MakeResult) -> None:
        """The whole block, between its header and closing separator, is what the summary prints."""
        documented = _documented_block(MAIN_EXAMPLE_HEADING)

        printed = _printed_lines(_main_example_results(make_result))

        assert documented[1:-1] == printed[1:-1]

    def it_matches_the_evaluation_lines_the_summary_prints_for_the_partial_example(
        self, make_result: MakeResult
    ) -> None:
        """The block shows only the evaluation paragraph, the third paragraph, after the header and the counts."""
        documented = _documented_block(PARTIAL_EXAMPLE_INTRO)

        printed = _paragraphs(_printed_lines(_partial_example_results(make_result)))

        assert documented == printed[2]

    def it_matches_the_report_body_the_summary_prints_for_the_failed_example(self, make_result: MakeResult) -> None:
        """The block shows the report from the first count to the full-output pointer, without the closing hint."""
        documented = _documented_block(FAILED_EXAMPLE_INTRO)

        printed = _printed_lines(_failed_example_results(make_result))

        assert documented == printed[2:-3]
