"""The one rule for formatting a displayed percentage: round down, never up.

A pessimistic figure beats an inflated one, so a run with one survivor in 200 gremlins reads 99%, not 100%.
Stored values (history, JSON and Stryker reports) keep their unrounded numbers; only the displayed text is floored.
"""

from __future__ import annotations

import math

__all__ = ['FLOAT_ERROR_ALLOWANCE', 'floor_percent', 'floor_to']

FLOAT_ERROR_ALLOWANCE = 1e-9


def floor_to(value: float, places: int = 1) -> float:
    """Round *value* down to *places* decimal places, keeping a number for charts.

    Uses the same float-error allowance as :func:`floor_percent`, so the two never disagree.

    Args:
        value: The percentage, for example ``99.95``.
        places: How many decimal places to keep.

    Returns:
        The rounded-down number, for example ``99.9``.

    Raises:
        OverflowError: When *value* is infinite or an integer too large to convert to a float.
        ValueError: When *value* is ``nan``.

    Examples:
        >>> floor_to(99.95)
        99.9
        >>> floor_to(66.67, 0)
        66.0
    """
    scale = 10**places
    return float(math.floor(value * scale + FLOAT_ERROR_ALLOWANCE) / scale)


def floor_percent(value: float | None, places: int = 1) -> str:
    """Format *value* with *places* decimal places, rounded down; ``n/a`` when there is no value.

    The text has no ``%`` sign: the caller adds it where it fits. A tiny allowance absorbs float error, so
    ``28.999999999999996`` reads ``29.0``, while a real shortfall such as ``28.99`` still floors to ``28.9``.

    Args:
        value: The percentage, for example ``99.95``, or ``None`` when the run has none.
        places: How many decimal places to show.

    Returns:
        The text, for example ``'99.9'``.

    Raises:
        OverflowError: When *value* is infinite or an integer too large to convert to a float.
        ValueError: When *value* is ``nan``.

    Examples:
        >>> floor_percent(99.95)
        '99.9'
        >>> floor_percent(100.0, 0)
        '100'
        >>> floor_percent(None)
        'n/a'
    """
    if value is None:
        return 'n/a'
    return f'{floor_to(value, places):.{places}f}'
