"""Match the output a cookbook page shows against what a recipe's command printed."""

from __future__ import annotations

import re

from .regex_groups import group_text

_PAGE_PROJECT_PATH = re.compile(r'/path/to/[^/\s]+')
_DURATION = re.compile(r'\bin \d+(?:\.\d+)?s\b')
DURATION_PLACEHOLDER = 'in <t>'
# A bare separator needs three fill characters. A titled one has fill on both sides: two characters on at least one
# side, or one on each side when the title is so long that pytest shrinks the fill to the least that fits.
_BARE_SEPARATOR = re.compile(r'(?P<char>[=_!-])(?P=char){2,}')
_TITLED_SEPARATOR = re.compile(r'(?P<left>(?P<char>[=_!-])(?P=char)*) (?P<title>\S(?:.*\S)?) (?P<right>(?P=char)+)')
_LONGEST_TITLE_WITH_THE_FULL_FILL = 71
_MINIMUM_FILL_ON_ONE_SIDE = 2
_CANONICAL_FILL_WIDTH = 3
PROJECT_PLACEHOLDER = '<project>'


def first_missing_line(shown: tuple[str, ...], printed: str, project: str) -> str | None:
    """Return the first ``shown`` line not found, in order, in the ``printed`` output, or None when all are there.

    A shown line matches a printed line that contains it, but not inside a longer word or number: ``1 passed``
    does not match ``11 passed``. The page writes the project directory as ``/path/to/<name>`` and a run's
    duration as any number of seconds, so both are normalized first. A shown pytest separator line matches only a
    printed line that is a separator too, with the same fill character and title, whatever its width.
    """
    printed_lines = [_normalized_printed(line, project) for line in printed.splitlines()]
    remaining = iter(printed_lines)
    for line in shown:
        wanted = _normalized_shown(line)
        if not any(_line_matches(wanted, candidate) for candidate in remaining):
            return line
    return None


def _normalized_shown(line: str) -> str:
    return _DURATION.sub(DURATION_PLACEHOLDER, _PAGE_PROJECT_PATH.sub(PROJECT_PLACEHOLDER, line))


def _line_matches(wanted: str, candidate: str) -> bool:
    wanted_separator = _canonical_separator(wanted)
    if wanted_separator is not None:
        return wanted_separator == _canonical_separator(candidate)
    if _TITLED_SEPARATOR.fullmatch(wanted.strip()):
        return wanted.strip() == candidate.strip()
    return _whole_word_pattern(wanted).search(candidate) is not None


def _whole_word_pattern(text: str) -> re.Pattern[str]:
    return re.compile(rf'(?<!\w){re.escape(text)}(?!\w)')


def _normalized_printed(line: str, project: str) -> str:
    with_placeholder = line.replace('\\', '/').replace(project.replace('\\', '/'), PROJECT_PLACEHOLDER)
    return _DURATION.sub(DURATION_PLACEHOLDER, with_placeholder)


def _canonical_separator(line: str) -> str | None:
    """Return a pytest separator line with a fixed fill width, or None when the line is not a separator.

    pytest draws the fill one column narrower on Windows, so the width is not part of what a page shows.
    """
    text = line.strip()
    if _BARE_SEPARATOR.fullmatch(text):
        return text[0] * _CANONICAL_FILL_WIDTH
    match = _TITLED_SEPARATOR.fullmatch(text)
    if match is None:
        return None
    fill_character = group_text(match, 'char')
    title = group_text(match, 'title')
    if not title.strip(f'{fill_character} ') or not _has_separator_fill(match, title):
        return None
    fill = fill_character * _CANONICAL_FILL_WIDTH
    return f'{fill} {title} {fill}'


def _has_separator_fill(match: re.Match[str], title: str) -> bool:
    widest_side = max(len(group_text(match, 'left')), len(group_text(match, 'right')))
    return widest_side >= _MINIMUM_FILL_ON_ONE_SIDE or len(title) > _LONGEST_TITLE_WITH_THE_FULL_FILL
