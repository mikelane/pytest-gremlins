"""Duration hints: submit the gremlins that took longest on an earlier run first, so they do not finish the run last.

A hint is how long a gremlin's test run took the last time it ran. Hints live in their own file next to the
incremental cache, keyed by an identity that survives the id shifts an edit causes, so an edit that invalidates
every cached verdict still leaves them readable. They change only the order gremlins are handed to the worker
pool: never a verdict, the selected tests, the timeout, whether a cached verdict is reused, or the report order.
A missing, corrupt or unwritable hint file behaves as no hints.
"""

from __future__ import annotations

from collections import Counter
import contextlib
import json
import math
import os
from pathlib import Path
import statistics
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import (
        Mapping,
        Sequence,
    )

    from pytest_gremlins.instrumentation.gremlin import Gremlin

HINTS_FILE_NAME = 'duration_hints.json'
_FORMAT_VERSION = 1


def gremlin_identities(gremlins: Sequence[Gremlin]) -> dict[str, str]:
    """Map each gremlin id to an identity that survives the id shifts an edit elsewhere causes.

    The identity is the file, the stripped text of the gremlin's source line, the operator and the description,
    plus the gremlin's ordinal among gremlins that share all four. Editing a line changes only that line's
    identities; a gremlin added elsewhere shifts ids but no identity.
    """
    lines_by_file: dict[str, list[str]] = {}
    seen: Counter[str] = Counter()
    identities: dict[str, str] = {}
    for gremlin in gremlins:
        lines = lines_by_file.get(gremlin.file_path)
        if lines is None:
            lines = lines_by_file[gremlin.file_path] = _source_lines(gremlin.file_path)
        line_text = lines[gremlin.line_number - 1].strip() if 0 < gremlin.line_number <= len(lines) else ''
        base = json.dumps([gremlin.file_path, line_text, gremlin.operator_name, gremlin.description])
        identities[gremlin.gremlin_id] = f'{base}#{seen[base]}'
        seen[base] += 1
    return identities


def _source_lines(file_path: str) -> list[str]:
    try:
        return Path(file_path).read_text(encoding='utf-8', errors='replace').splitlines()
    except OSError:
        return []


def order_by_hints(
    gremlins: Sequence[Gremlin], identities: Mapping[str, str], hints: Mapping[str, float]
) -> list[Gremlin]:
    """Return the gremlins longest hint first; ties, and every gremlin when there are no hints, keep their order.

    A gremlin with no hint counts as the median of the known hints: it goes ahead of the known-fast half, since
    it may be slow, but behind the known-slow gremlins, which it could otherwise delay.
    """
    hinted = {
        gremlin.gremlin_id: hints[identity]
        for gremlin in gremlins
        if (identity := identities.get(gremlin.gremlin_id)) is not None and identity in hints
    }
    if not hinted:
        return list(gremlins)
    unknown_estimate = statistics.median(hinted.values())

    def expected_seconds(gremlin: Gremlin) -> float:
        return hinted.get(gremlin.gremlin_id, unknown_estimate)

    return sorted(gremlins, key=expected_seconds, reverse=True)


def load_hints(path: Path) -> dict[str, float]:
    """Read the hints at ``path``; anything missing, unreadable or malformed reads as no hints."""
    try:
        document = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict) or document.get('version') != _FORMAT_VERSION:
        return {}
    durations = document.get('durations')
    if not isinstance(durations, dict):
        return {}
    return {
        identity: float(seconds)
        for identity, seconds in durations.items()
        if isinstance(identity, str) and _is_duration(seconds)
    }


def _is_duration(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def save_hints(
    path: Path,
    previous: Mapping[str, float],
    identities: Mapping[str, str],
    seconds_by_gremlin_id: Mapping[str, float],
) -> None:
    """Write the hints for this run's gremlins: this run's durations over the earlier ones; errors are ignored.

    Hints of gremlins that no longer exist are dropped; gremlins that did not run (their verdict was cached)
    keep their earlier hint.
    """
    current = set(identities.values())
    durations = {identity: seconds for identity, seconds in previous.items() if identity in current}
    for gremlin_id, seconds in seconds_by_gremlin_id.items():
        identity = identities.get(gremlin_id)
        if identity is not None and _is_duration(seconds):
            durations[identity] = float(seconds)
    with contextlib.suppress(OSError, ValueError):
        _write_atomically(path, json.dumps({'version': _FORMAT_VERSION, 'durations': durations}))


def _write_atomically(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp')
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(text)
        Path(temporary).replace(path)
    except BaseException:
        with contextlib.suppress(OSError):
            Path(temporary).unlink()
        raise
