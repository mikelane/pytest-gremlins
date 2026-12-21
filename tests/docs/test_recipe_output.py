"""The output a page shows must appear in what the recipe's command really printed."""

from __future__ import annotations

import pytest

from .recipes import first_missing_line

PROJECT = '/home/runner/project'


@pytest.mark.small
class DescribeFirstMissingLine:
    """Shown lines match as an in-order subsequence, after the project path and durations are normalized."""

    def it_finds_nothing_missing_when_every_shown_line_appears_in_order(self) -> None:
        printed = 'header\nZapped: 1 gremlins (50%)\nCache: 0 hits\nMutation score: 50.0%\n'

        missing = first_missing_line(('Zapped: 1 gremlins (50%)', 'Mutation score: 50.0%'), printed, PROJECT)

        assert missing is None

    def it_returns_a_shown_line_that_was_not_printed(self) -> None:
        printed = 'Zapped: 2 gremlins (100%)\n'

        missing = first_missing_line(('Zapped: 1 gremlins (50%)',), printed, PROJECT)

        assert missing == 'Zapped: 1 gremlins (50%)'

    def it_returns_a_shown_line_that_was_printed_out_of_order(self) -> None:
        printed = 'Mutation score: 50.0%\nZapped: 1 gremlins (50%)\n'

        missing = first_missing_line(('Zapped: 1 gremlins (50%)', 'Mutation score: 50.0%'), printed, PROJECT)

        assert missing == 'Mutation score: 50.0%'

    def it_matches_a_shown_line_inside_a_longer_printed_line(self) -> None:
        printed = '============================== 1 passed in 0.01s ==============================\n'

        missing = first_missing_line(('1 passed in 0.00s',), printed, PROJECT)

        assert missing is None

    @pytest.mark.parametrize(
        ('shown', 'printed'),
        [
            pytest.param('1 passed in 0.00s', '11 passed in 0.01s', id='leading-digit'),
            pytest.param('Mutation score: 5', 'Mutation score: 50.0%', id='trailing-digit'),
        ],
    )
    def it_does_not_match_a_shown_line_that_is_part_of_a_longer_word(self, shown: str, printed: str) -> None:
        missing = first_missing_line((shown,), f'{printed}\n', PROJECT)

        assert missing == shown

    @pytest.mark.parametrize(
        'printed_path',
        [
            pytest.param('/home/runner/project/src/app.py', id='posix'),
            pytest.param('\\home\\runner\\project\\src\\app.py', id='windows-separators'),
        ],
    )
    def it_reads_the_placeholder_project_path_as_the_real_project_directory(self, printed_path: str) -> None:
        printed = f'  {printed_path}:6 + to -               (arithmetic)\n'

        missing = first_missing_line(
            ('/path/to/myproject/src/app.py:6 + to -               (arithmetic)',), printed, PROJECT
        )

        assert missing is None

    def it_does_not_match_a_line_from_another_directory(self) -> None:
        printed = '  /elsewhere/src/app.py:6 + to -\n'

        missing = first_missing_line(('/path/to/myproject/src/app.py:6 + to -',), printed, PROJECT)

        assert missing == '/path/to/myproject/src/app.py:6 + to -'
