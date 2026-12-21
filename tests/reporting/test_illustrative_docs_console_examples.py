"""The count and score lines of the illustrative terminal examples must be what the summary prints (issue #1195).

The surviving-gremlin lists in these examples are abbreviated or hand-written, so only the lines that carry the
counts, the score and the evaluation status are compared, in order. docs/api/reporting.md documents the Python
``ConsoleReporter``, a different layout, and is left out on purpose.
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

SUMMARY_LINE_PREFIXES = (
    'Zapped:',
    'Survived:',
    'Timeout:',
    'Error:',
    'Warning:',
    'Mutation score:',
    'Score among',
    'Completeness:',
)

pytestmark = pytest.mark.usefixtures('hooks_read_global_session')


def _summary_lines(lines: list[str]) -> list[str]:
    stripped = [line.strip() for line in lines]
    return [line for line in stripped if line.startswith(SUMMARY_LINE_PREFIXES)]


def _documented_summary_lines(path: str, after: str) -> list[str]:
    text = (REPO_ROOT / path).read_text(encoding='utf-8')
    block = text.split(after, 1)[1].split('```text\n', 1)[1].split('```', 1)[0]
    return _summary_lines(block.splitlines())


def _results(make_result: MakeResult, counts: tuple[int, int, int, int]) -> list[GremlinResult]:
    zapped, survived, timeout, error = counts
    return (
        [make_result(GremlinResultStatus.ZAPPED)] * zapped
        + [make_result(GremlinResultStatus.SURVIVED)] * survived
        + [make_result(GremlinResultStatus.TIMEOUT)] * timeout
        + [make_result(GremlinResultStatus.ERROR)] * error
    )


@pytest.mark.medium
class DescribeIllustrativeDocsConsoleExamples:
    @pytest.mark.parametrize(
        ('path', 'after', 'counts'),
        [
            pytest.param('docs/index.md', '## See It In Action', (8, 2, 0, 0), id='index'),
            pytest.param('README.md', '## Example Output', (142, 18, 5, 2), id='readme'),
            pytest.param(
                'docs/cookbook/pre-commit.md',
                'This is a real run on a small project, trimmed to the lines that matter:',
                (2, 1, 0, 0),
                id='pre-commit',
            ),
            pytest.param(
                'docs/cookbook/tdd-workflow.md', 'One gremlin survives:', (1, 1, 0, 0), id='tdd-mutate-survivor'
            ),
            pytest.param('docs/cookbook/tdd-workflow.md', 'Run mutation testing again:', (2, 0, 0, 0), id='tdd-green'),
            pytest.param('docs/cookbook/tdd-workflow.md', '### MUTATE - Find Gaps', (6, 1, 0, 0), id='tdd-find-gaps'),
            pytest.param('docs/cookbook/tdd-workflow.md', '### MUTATE - Verify', (7, 0, 0, 0), id='tdd-boundary'),
            pytest.param(
                'docs/cookbook/django.md',
                '(the project also has the views and API from this page), the run ends like this:',
                (13, 3, 0, 0),
                id='django',
            ),
        ],
    )
    def it_shows_the_count_and_score_lines_the_summary_prints(
        self, make_result: MakeResult, path: str, after: str, counts: tuple[int, int, int, int]
    ) -> None:
        documented = _documented_summary_lines(path, after)

        printed = _summary_lines(_printed_lines(_results(make_result, counts)))

        assert documented == printed
