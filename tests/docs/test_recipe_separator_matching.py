"""A separator line shown on a page matches only a printed line of the same kind, never text that merely contains it."""

from __future__ import annotations

import pytest

from .recipe_output import first_missing_line

PROJECT = '/home/runner/project'
REPORT_FOOTER = '=' * 70


@pytest.mark.small
class DescribeABareSeparatorShownOnThePage:
    """The gremlins report footer is a bare 70-wide run of '='; it must match only a bare separator line."""

    def it_does_not_match_a_titled_separator(self) -> None:
        missing = first_missing_line((REPORT_FOOTER,), '============ 5 passed in 0.10s ============\n', PROJECT)

        assert missing == REPORT_FOOTER

    def it_does_not_match_three_fill_characters_inside_ordinary_text(self) -> None:
        missing = first_missing_line((REPORT_FOOTER,), 'value === 1\n', PROJECT)

        assert missing == REPORT_FOOTER

    def it_does_not_match_a_diff_header(self) -> None:
        shown = '-' * 70

        missing = first_missing_line((shown,), '--- a/src/app.py\n', PROJECT)

        assert missing == shown

    def it_reads_three_fill_characters_as_a_separator(self) -> None:
        missing = first_missing_line(('===',), 'a === b\n', PROJECT)

        assert missing == '==='

    def it_reads_two_fill_characters_as_ordinary_text(self) -> None:
        missing = first_missing_line(('==',), 'a == b\n', PROJECT)

        assert missing is None


@pytest.mark.small
class DescribeATitledSeparatorShownOnThePage:
    """A titled separator matches a printed separator line, not the same words inside ordinary text."""

    def it_does_not_match_the_title_inside_ordinary_text(self) -> None:
        shown = '===== FAILURES ====='

        missing = first_missing_line((shown,), 'see === FAILURES === below\n', PROJECT)

        assert missing == shown


@pytest.mark.small
class DescribeALongTitleWhoseWindowsFillDropsBelowThree:
    """pytest's renderings of a 72-75 character title at width 80 and at width 79 (win32), from TerminalWriter.sep."""

    @pytest.mark.parametrize(
        ('shown', 'printed'),
        [
            pytest.param(f'=== {"x" * 72} ===', f'== {"x" * 72} ===', id='72'),
            pytest.param(f'== {"x" * 73} ===', f'== {"x" * 73} ==', id='73'),
            pytest.param(f'== {"x" * 74} ==', f'= {"x" * 74} ==', id='74'),
            pytest.param(f'= {"x" * 75} ==', f'= {"x" * 75} =', id='75'),
        ],
    )
    def it_matches_the_windows_rendering(self, shown: str, printed: str) -> None:
        assert first_missing_line((shown,), f'{printed}\n', PROJECT) is None

    def it_reads_a_72_character_title_with_one_fill_character_each_side_as_a_separator(self) -> None:
        title = 'x' * 72

        assert first_missing_line((f'= {title} =',), f'=== {title} ===\n', PROJECT) is None

    def it_reads_a_71_character_title_with_one_fill_character_each_side_as_ordinary_text(self) -> None:
        title = 'x' * 71
        shown = f'= {title} ='

        missing = first_missing_line((shown,), f'=== {title} ===\n', PROJECT)

        assert missing == shown


@pytest.mark.small
class DescribeAnRstTableRow:
    """A row of column rules is content: its column widths are part of what the page shows."""

    def it_does_not_match_a_row_with_other_column_widths(self) -> None:
        shown = '=====  =====  ====='

        missing = first_missing_line((shown,), '===  =====  ===\n', PROJECT)

        assert missing == shown

    def it_does_not_match_a_single_spaced_row_with_other_outer_widths(self) -> None:
        shown = '===== ===== ====='

        missing = first_missing_line((shown,), '=== ===== ===\n', PROJECT)

        assert missing == shown


@pytest.mark.small
class DescribeAOneCharacterFillTitleShownOnThePage:
    """A title with a single fill character each side is ordinary text, not a pytest separator."""

    def it_does_not_match_a_wider_separator_with_the_same_title(self) -> None:
        shown = '- item -'

        missing = first_missing_line((shown,), '--- item ---\n', PROJECT)

        assert missing == shown

    def it_matches_the_same_line_printed_as_it_is_shown(self) -> None:
        assert first_missing_line(('- item -',), '- item -\n', PROJECT) is None

    def it_does_not_read_a_printed_one_character_fill_title_as_a_separator(self) -> None:
        shown = '--- item ---'

        missing = first_missing_line((shown,), '- item -\n', PROJECT)

        assert missing == shown

    def it_reads_a_short_title_with_two_fill_characters_on_one_side_as_a_separator(self) -> None:
        assert first_missing_line(('=== item ==',), '===== item =====\n', PROJECT) is None

    def it_reads_a_short_title_with_two_fill_characters_each_side_as_a_separator(self) -> None:
        assert first_missing_line(('== item ==',), '===== item =====\n', PROJECT) is None
