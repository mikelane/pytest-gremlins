"""The one rule for formatting a displayed percentage: round down, never up.

A pessimistic figure beats an inflated one, so a run with one survivor in 200 gremlins reads 99%, not 100%.
Stored values (history, JSON and Stryker reports) keep their unrounded numbers; only the displayed text is floored.
"""

from __future__ import annotations

import math

__all__ = ['floor_percent']

_FLOAT_ERROR_ALLOWANCE = 1e-9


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
        OverflowError: When *value* is an integer too large to convert to a float.
        ValueError: When *value* is ``nan`` or infinite.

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
    scale = 10**places
    floored = math.floor(value * scale + _FLOAT_ERROR_ALLOWANCE) / scale
    return f'{floored:.{places}f}'
