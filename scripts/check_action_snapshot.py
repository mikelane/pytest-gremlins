#!/usr/bin/env python3
"""Action snapshot check: compare the committed snapshot of the action's inputs with its latest release."""

from __future__ import annotations


def compare_inputs(snapshot: dict[str, str], release: dict[str, str]) -> list[str]:
    """Return one readable line per input difference; empty when they match."""
    return [
        *(f'input `{name}` is in the release but not in the snapshot' for name in sorted(release.keys() - snapshot)),
        *(f'input `{name}` is in the snapshot but not in the release' for name in sorted(snapshot.keys() - release)),
        *(
            f'input `{name}` default: the snapshot has {snapshot[name]!r}, the release has {release[name]!r}'
            for name in sorted(snapshot.keys() & release.keys())
            if snapshot[name] != release[name]
        ),
    ]
