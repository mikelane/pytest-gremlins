"""The one rule for formatting a displayed percentage: round down, never up.

A pessimistic figure beats an inflated one, so a run with one survivor in 200 gremlins reads 99%, not 100%.
Stored values (history, JSON and Stryker reports) keep their unrounded numbers; only the displayed text is floored.
"""

from __future__ import annotations

from decimal import (
    ROUND_FLOOR,
    Decimal,
)

__all__ = ['floor_percent']


def floor_percent(value: float, decimals: int) -> str:
    """Format *value* as a percentage with *decimals* decimal places, rounded down.

    The value is read through its shortest decimal form, so ``1.15`` floors to ``1.15`` at two decimals and not to
    ``1.14`` because of its binary representation.

    Args:
        value: The percentage, for example ``99.95``.
        decimals: How many decimal places to show.

    Returns:
        The text, for example ``'99.9%'``.

    Raises:
        OverflowError: When *value* is an integer too large to convert to a float.
        decimal.InvalidOperation: When *value* is ``nan`` or infinite.

    Examples:
        >>> floor_percent(99.95, 1)
        '99.9%'
        >>> floor_percent(100.0, 0)
        '100%'
    """
    step = Decimal(1).scaleb(-decimals)
    floored = Decimal(repr(float(value))).quantize(step, rounding=ROUND_FLOOR)
    return f'{floored:.{decimals}f}%'
