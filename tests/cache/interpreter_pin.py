"""A fixed interpreter identity, so cache keys that tests pin do not depend on the machine running them."""

from __future__ import annotations

from pytest_gremlins.cache.versions import InterpreterIdentity

PINNED_INTERPRETER = InterpreterIdentity(
    implementation='cpython',
    version=(3, 13, 1, 'final', 0),
    implementation_version=(3, 13, 1, 'final', 0),
    free_threaded=False,
    pointer_bits=64,
    platform='darwin',
    machine='arm64',
)
PINNED_INTERPRETER_PART = f'interpreter={PINNED_INTERPRETER.label}'
