"""Console reporter for gremlin mutation testing results.

Produces human-readable output for terminal display with summary
statistics and top surviving gremlins.
"""

from __future__ import annotations

from decimal import Decimal
import math
import sys
from typing import (
    TYPE_CHECKING,
    TextIO,
)

from pytest_gremlins.notices import neutralize_control_characters
from pytest_gremlins.reporting.score import EvaluationStatus

if TYPE_CHECKING:
    from pytest_gremlins.reporting.score import MutationScore

ERRORED_GREMLIN_LIMIT = 10
ERROR_LINE_MAX_CHARS = 120
ERROR_LINE_CUT_MARK = '...'
FLOOR_ALLOWANCE = 1e-9
FULL_ERROR_OUTPUT_POINTER = (
    'Full error output: run with --gremlin-report=json (error_output field) or --gremlin-report=html.'
)


def floor_percent(value: float | None, places: int = 1) -> str:
    """Format a percentage rounded down, so a run never looks more complete or better than it is.

    A tiny allowance absorbs float error (``28.999999999999996`` is 29, not 28.9); it is far below any
    difference two real counts can make.

    Args:
        value: The percentage, from 0 to 100, or ``None`` when there is none to show.
        places: Decimal places to keep.

    Returns:
        The value rounded down to ``places`` decimals, followed by ``%``; ``n/a`` when ``value`` is ``None``.

    Examples:
        >>> floor_percent(99.95)
        '99.9%'
        >>> floor_percent(100.0)
        '100.0%'
        >>> floor_percent(99.5, places=0)
        '99%'
        >>> floor_percent(None)
        'n/a'
    """
    if value is None:
        return 'n/a'
    scale = 10**places
    floored = math.floor(value * scale + FLOOR_ALLOWANCE) / scale
    return f'{floored:.{places}f}%'


_COMPLETENESS_GATE_NOT_APPLIED = (
    'Completeness gate not applied: no eligible gremlins, so there is nothing to measure. '
    'This is not a pass on evidence.'
)
_COMPLETENESS_GATE_LOWER_THRESHOLD = 'lower --gremlin-min-completeness-pct or min-completeness-pct'


def _completeness_gate_advice(*, top_errored_section: bool, json_error_output: bool) -> str:
    """Point only at the output that exists, then say what to lower to accept the result."""
    error_detail_sources: list[str] = []
    if top_errored_section:
        error_detail_sources.append('"Top errored gremlins" above')
    if json_error_output:
        error_detail_sources.append('the error_output field of the JSON report')
    if not error_detail_sources:
        return f'To accept this, {_COMPLETENESS_GATE_LOWER_THRESHOLD}.'
    return f'See {" and ".join(error_detail_sources)}; to accept this, {_COMPLETENESS_GATE_LOWER_THRESHOLD}.'


def completeness_gate_line(
    score: MutationScore, minimum: float, *, top_errored_section: bool = True, json_error_output: bool = True
) -> str:
    """State the completeness gate's outcome in one line: completeness, threshold and error count.

    A failure also says where to look and what to lower. The decision itself is
    ``MutationScore.meets_completeness``.

    Args:
        score: The aggregated results.
        minimum: The lowest acceptable completeness, from 0 to 100.
        top_errored_section: Whether the terminal summary prints a ``Top errored gremlins`` section to point at.
        json_error_output: Whether a JSON report with the ``error_output`` field exists to point at.

    Returns:
        The pass or failure line, or the line saying the gate was not applied when nothing was eligible.

    Examples:
        >>> from pytest_gremlins.reporting.score import MutationScore
        >>> score = MutationScore(total=4, zapped=3, survived=0, timeout=0, error=1, pardoned=0, results=())
        >>> completeness_gate_line(score, 75.0)  # doctest: +NORMALIZE_WHITESPACE
        'Completeness gate passed: 75.0% of eligible gremlins reached a verdict (3 of 4),
        at or above the minimum of 75%; 1 errored.'
    """
    meets_minimum = score.meets_completeness(minimum)
    if meets_minimum is None:
        return _COMPLETENESS_GATE_NOT_APPLIED
    outcome = 'passed' if meets_minimum else 'failed'
    comparison = 'at or above' if meets_minimum else 'below'
    line = (
        f'Completeness gate {outcome}: {floor_percent(score.completeness)} of eligible gremlins reached a verdict '
        f'({score.evaluated} of {score.eligible}), {comparison} the minimum of {_threshold_text(minimum)}; '
        f'{score.error} errored.'
    )
    if meets_minimum:
        return line
    advice = _completeness_gate_advice(top_errored_section=top_errored_section, json_error_output=json_error_output)
    return f'{line} {advice}'


def _threshold_text(minimum: float) -> str:
    """Show the threshold as a plain decimal, unrounded: ``80%`` for 80.0, ``0.00001%`` for 1e-05."""
    plain = format(Decimal(repr(minimum)), 'f')
    if '.' in plain:
        plain = plain.rstrip('0').rstrip('.')
    return f'{plain}%'


def errored_gremlin_lines(score: MutationScore, limit: int = ERRORED_GREMLIN_LIMIT) -> list[str]:
    """Format the ``Top errored gremlins:`` section: each location with the last line of its error output.

    Shared by the pytest terminal summary and ``ConsoleReporter`` so both list errors the same way.

    Args:
        score: The aggregated results.
        limit: Maximum number of errored gremlins to list.

    Returns:
        The section's lines, ending with a pointer to the reports that hold the full output; only the pointer
        when no errored gremlin is listed; empty when no gremlin errored.
    """
    if score.error == 0:
        return []
    errored_results = score.top_errors(limit=limit)
    if not errored_results:
        return [FULL_ERROR_OUTPUT_POINTER]
    lines = ['Top errored gremlins:']
    for result in errored_results:
        gremlin = result.gremlin
        location = f'{gremlin.file_path}:{gremlin.line_number}'
        last_line = neutralize_control_characters(result.error_output.strip().split('\n')[-1])
        if len(last_line) > ERROR_LINE_MAX_CHARS:
            last_line = last_line[: ERROR_LINE_MAX_CHARS - len(ERROR_LINE_CUT_MARK)] + ERROR_LINE_CUT_MARK
        lines.append(f'  {location:<40} {last_line}')
    not_listed = score.error - len(errored_results)
    if not_listed > 0:
        noun = 'gremlin' if not_listed == 1 else 'gremlins'
        lines.append(f'... and {not_listed} more errored {noun} not listed.')
    lines.append(FULL_ERROR_OUTPUT_POINTER)
    return lines


def evaluation_lines(score: MutationScore) -> list[str]:
    """State the run's result by its evaluation status: the score, or why there is none.

    Args:
        score: The aggregated results.

    Returns:
        The lines that follow the per-status counts.
    """
    status = score.evaluation_status
    if status is EvaluationStatus.NO_ELIGIBLE_GREMLINS:
        return ['No eligible gremlins: every gremlin was pardoned, so there is no mutation score.']
    if status is EvaluationStatus.FAILED:
        if score.top_errors(limit=ERRORED_GREMLIN_LIMIT):
            return [
                f'No gremlin reached a verdict: {score.error} of {score.eligible} errored. '
                'The score says nothing about the tests; fix the errors below first.'
            ]
        return [
            f'No gremlin reached a verdict: {score.error} of {score.eligible} errored without error output. '
            'The score says nothing about the tests; see the JSON or HTML report for the errors.'
        ]
    if status is EvaluationStatus.COMPLETE:
        return [f'Mutation score: {floor_percent(score.percentage)}']
    return [
        f'Warning: incomplete run: {score.error} of {score.eligible} gremlins errored and have no verdict.',
        f'Mutation score: {floor_percent(score.percentage)} (conservative: errored gremlins count as not killed)',
        f'Score among evaluated gremlins: {floor_percent(score.evaluated_score)}',
        f'Completeness: {score.evaluated} / {score.eligible} gremlins ({floor_percent(score.completeness, places=0)})',
    ]


class ConsoleReporter:
    """Reporter that writes mutation testing results to the console.

    Produces output in the following format:

        ================== pytest-gremlins mutation report ==================

        Zapped: 142 gremlins (89%)
        Survived: 18 gremlins (11%)

        Top surviving gremlins:
          src/auth.py:42    >= to >     (boundary not tested)
          src/utils.py:17   + to -      (arithmetic not verified)

        Run with --gremlin-report=html for detailed report.
        =====================================================================

    Attributes:
        output: The file-like object to write to.
    """

    BORDER_CHAR = '='
    BORDER_WIDTH = 70

    def __init__(self, output: TextIO | None = None) -> None:
        """Initialize the console reporter.

        Args:
            output: File-like object to write to. Defaults to sys.stdout.
        """
        self.output = output or sys.stdout

    def write_report(self, score: MutationScore) -> None:
        """Write the mutation testing report to the output.

        Args:
            score: The MutationScore containing aggregated results.
        """
        self._write_header()
        self._write_blank_line()

        if score.total == 0:
            self._write_line('No gremlins tested.')
        else:
            self._write_summary(score)
            self._write_blank_line()
            self._write_survivors(score)
            self._write_errors(score)

        self._write_hint()
        self._write_footer()

    def _write_header(self) -> None:
        """Write the report header."""
        title = ' pytest-gremlins mutation report '
        border_len = (self.BORDER_WIDTH - len(title)) // 2
        header = f'{self.BORDER_CHAR * border_len}{title}{self.BORDER_CHAR * border_len}'
        self._write_line(header)

    def _write_footer(self) -> None:
        """Write the report footer."""
        self._write_line(self.BORDER_CHAR * self.BORDER_WIDTH)

    def _write_summary(self, score: MutationScore) -> None:
        """Write the summary statistics."""
        if score.total == 0:
            return

        zapped_pct = round(score.zapped / score.total * 100)
        survived_pct = round(score.survived / score.total * 100)
        timeout_pct = round(score.timeout / score.total * 100)
        error_pct = round(score.error / score.total * 100)

        self._write_line(f'Zapped: {score.zapped} gremlins ({zapped_pct}%)')
        self._write_line(f'Survived: {score.survived} gremlins ({survived_pct}%)')
        if score.timeout > 0:
            self._write_line(f'Timeout: {score.timeout} gremlins ({timeout_pct}%)')
        if score.error > 0:
            self._write_line(f'Error: {score.error} gremlins ({error_pct}%)')

    def _write_survivors(self, score: MutationScore) -> None:
        """Write the top surviving gremlins."""
        survivors = score.top_survivors(limit=10)
        if not survivors:
            return

        self._write_line('Top surviving gremlins:')
        for result in survivors:
            gremlin = result.gremlin
            location = f'{gremlin.file_path}:{gremlin.line_number}'
            self._write_line(f'  {location:<24} {gremlin.description:<16} ({gremlin.operator_name})')

    def _write_errors(self, score: MutationScore) -> None:
        """Write the top errored gremlins with stderr excerpts.

        Delegates to `errored_gremlin_lines`, shared with the pytest terminal summary.
        """
        for line in errored_gremlin_lines(score):
            self._write_line(line)

    def _write_hint(self) -> None:
        """Write hint about detailed report."""
        self._write_blank_line()
        self._write_line('Run with --gremlin-report=html for detailed report.')

    def _write_blank_line(self) -> None:
        """Write a blank line."""
        self.output.write('\n')

    def _write_line(self, text: str) -> None:
        """Write a line of text followed by newline."""
        self.output.write(text + '\n')
