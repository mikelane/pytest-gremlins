"""Killer hints (#1109 spike, experiment 7): the test that last zapped each gremlin, kept across edits.

A hint is the collected node id of the test that zapped a gremlin the last time it ran. Hints live in their own file
next to the incremental cache, keyed by the identity duration hints use (:func:`duration_hints.gremlin_identities`),
so an edit that invalidates every cached verdict still leaves them readable. A hint is never a verdict: it only names
the test a killer-first run tries alone (see :mod:`pytest_gremlins.parallel.killer_first`). A missing, corrupt or
unwritable file behaves as no hints.
"""

from __future__ import annotations

import contextlib
import json
from typing import TYPE_CHECKING

from pytest_gremlins.parallel.duration_hints import _write_atomically
from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    UNKNOWN_KILLING_TEST,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

KILLER_HINTS_FILE_NAME = 'killer_hints.json'
_FORMAT_VERSION = 1


def named_killer(status: str, killing_test: str | None) -> str | None:
    """Return the test that zapped a gremlin, or ``None`` for a collection kill, an unknown killer or no zap.

    ``status`` is the verdict's value (``'zapped'``, ``'survived'``, ...).
    """
    if status != 'zapped' or killing_test in {None, COLLECTION_KILLING_TEST, UNKNOWN_KILLING_TEST}:
        return None
    return killing_test


def load_killers(path: Path) -> dict[str, str]:
    """Read the killers at ``path`` by gremlin identity; anything missing, unreadable or malformed reads as none."""
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict) or document.get('version') != _FORMAT_VERSION:
        return {}
    killers = document.get('killers')
    if not isinstance(killers, dict):
        return {}
    return {identity: node_id for identity, node_id in killers.items() if isinstance(node_id, str)}


def save_killers(
    path: Path,
    previous: Mapping[str, str],
    identities: Mapping[str, str],
    killer_by_gremlin_id: Mapping[str, str | None],
) -> None:
    """Write this run's killers over the earlier ones; errors are ignored.

    ``killer_by_gremlin_id`` holds every gremlin that ran: its killing test when a named test zapped it, else
    ``None``, which forgets its earlier killer. Gremlins that did not run keep theirs, and killers of gremlins that
    no longer exist are dropped.
    """
    current = set(identities.values())
    killers = {identity: node_id for identity, node_id in previous.items() if identity in current}
    for gremlin_id, node_id in killer_by_gremlin_id.items():
        identity = identities.get(gremlin_id)
        if identity is None:
            continue
        if node_id is None:
            killers.pop(identity, None)
        else:
            killers[identity] = node_id
    with contextlib.suppress(OSError, ValueError):
        _write_atomically(path, json.dumps({'version': _FORMAT_VERSION, 'killers': killers}))
