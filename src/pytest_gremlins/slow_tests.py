"""Messages about tests too slow for the per-gremlin timeout (#1215).

A timeout only counts as a kill when the gremlin's tests finish within ``TIMEOUT_CONFIRMATION_HEADROOM`` of the
limit without the mutant. A test slower than that line can only ever end as an ERROR, so the baseline run's
durations predict it before any gremlin runs, and the end-of-run warning in ``reporting.score`` counts the downgrades
that happened. Both suggest a ``--gremlin-mutant-timeout`` value.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from pytest_gremlins.notices import (
    NOTICE_PREFIX,
    neutralize_control_characters,
)
from pytest_gremlins.reporting.results import (
    scaled_limit_note,
    suggestion_clause,
)
from pytest_gremlins.verdicts import TIMEOUT_CONFIRMATION_HEADROOM

if TYPE_CHECKING:
    from collections.abc import Mapping


def slow_baseline_warning(
    test_seconds: Mapping[str, float], limit: int, attempt_limit: int | None = None
) -> str | None:
    """Return the warning for baseline tests too slow to ever confirm a timeout, or ``None`` if there are none.

    Args:
        test_seconds: Seconds the baseline run spent on each test, by node id.
        limit: The per-gremlin limit the run uses, after rerun scaling.
        attempt_limit: The configured limit before rerun scaling, or ``None`` when it is not known.

    Returns:
        One line with the count, the slowest test and its time, and a suggested limit.

    Examples:
        >>> slow_baseline_warning({'t.py::test_a': 5.0}, limit=30) is None
        True
        >>> slow_baseline_warning({'t.py::test_a': 20.0}, limit=30).startswith('pytest-gremlins: warning: 1 baseline')
        True
    """
    confirmation_threshold_seconds = limit * TIMEOUT_CONFIRMATION_HEADROOM
    slow_test_seconds = {
        node_id: seconds for node_id, seconds in test_seconds.items() if seconds > confirmation_threshold_seconds
    }
    if not slow_test_seconds:
        return None
    slowest_id = min(slow_test_seconds, key=lambda node_id: (-slow_test_seconds[node_id], node_id))
    slowest_seconds = slow_test_seconds[slowest_id]
    count = len(slow_test_seconds)
    subject = '1 baseline test took' if count == 1 else f'{count} baseline tests took'
    scaled_note = scaled_limit_note(attempt_limit, limit)
    return (
        f'{NOTICE_PREFIX}{subject} more than half the {limit}s mutant timeout{scaled_note}, '
        'so a gremlin whose tests include one can only end as an ERROR, never a kill. '
        f'The slowest is {neutralize_control_characters(slowest_id)} at {slowest_seconds:.1f}s; '
        f'{suggestion_clause(slowest_seconds, attempt_limit or limit)}'
    )
