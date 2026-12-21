"""Calculator used by the BDD scenarios."""


class Calculator:
    """Basic arithmetic."""

    def add(self, a: int, b: int) -> int:
        """Return a plus b."""
        return a + b

    def subtract(self, a: int, b: int) -> int:
        """Return a minus b."""
        return a - b

    def divide(self, a: int, b: int) -> float:
        """Return a divided by b."""
        return a / b
