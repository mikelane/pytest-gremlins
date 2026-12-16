"""Type aliases for the reporting factory fixtures."""

from __future__ import annotations

from collections.abc import Callable

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.reporting.results import GremlinResult

# Type aliases for factory fixture return types
MakeGremlinFactory = Callable[..., Gremlin]
MakeResultFactory = Callable[..., GremlinResult]
FailHistoryWrite = Callable[..., None]
