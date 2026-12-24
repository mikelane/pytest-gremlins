"""Pure logic of the speed scorer (#1109): verdict keys, reference building and verdict parity.

Nothing here touches the filesystem, the network or a subprocess, so every rule is unit-tested on inline data.
``benchmarks/score.py`` is the command-line shell around it.

Gremlins are keyed by (path relative to the project, line, operator, description), plus an occurrence number when
several share all four. The pytest-gremlins report carries no column, so two gremlins that differ only in column
cannot be told apart by anything but report order. A follow-up issue should add the column to the report.
"""

from __future__ import annotations

from collections.abc import (
    Mapping,
    Sequence,
)
from dataclasses import dataclass
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
from typing import Any

MAX_UNSTABLE_FRACTION = 0.02
_VERDICT_CHANGE_SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'check_verdict_change.py'


def _load_verdict_change() -> ModuleType:
    name = 'check_verdict_change'
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, _VERDICT_CHANGE_SCRIPT)
    if spec is None or spec.loader is None:
        raise ImportError(f'cannot load {_VERDICT_CHANGE_SCRIPT}')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def verdicts_from_report(
    report: Mapping[str, Any],  # any: a pytest-gremlins report is parsed JSON with no fixed shape
    project_root: Path,
) -> dict[str, str]:
    """Map each gremlin in a pytest-gremlins JSON report to its verdict, keyed by location rather than raw id.

    Reuses ``scripts/check_verdict_change.py`` so the scorer and the verdict-change gate name gremlins alike.
    """
    return dict(_load_verdict_change().verdicts_from_report(report, project_root))


class ReferenceRejectedError(Exception):
    """A project has too many unstable gremlins to serve as a corpus project."""


@dataclass(frozen=True)
class ReferenceVerdicts:
    """The verdicts a faithful run must reproduce, and the gremlins excluded because their verdict is unstable."""

    verdicts: dict[str, str]
    unstable: tuple[str, ...]


def build_reference(
    runs: Sequence[Mapping[str, str]], max_unstable_fraction: float = MAX_UNSTABLE_FRACTION
) -> ReferenceVerdicts:
    """Reduce repeated conservative runs to one reference, marking gremlins that do not agree as unstable.

    A gremlin is unstable when its verdict differs between runs or when some runs lack it.

    Raises:
        ValueError: When no run is given.
        ReferenceRejectedError: When more than ``max_unstable_fraction`` of the gremlins are unstable.
    """
    if not runs:
        raise ValueError('a reference needs at least one run')
    every_gremlin = sorted(set().union(*(run.keys() for run in runs)))
    stable: dict[str, str] = {}
    unstable: list[str] = []
    for gremlin in every_gremlin:
        verdicts = {run.get(gremlin, '') for run in runs}
        if len(verdicts) == 1 and '' not in verdicts:
            stable[gremlin] = verdicts.pop()
        else:
            unstable.append(gremlin)
    if len(unstable) > max_unstable_fraction * len(every_gremlin):
        raise ReferenceRejectedError(
            f'{len(unstable)} of {len(every_gremlin)} gremlins are unstable across {len(runs)} runs '
            f'(limit {max_unstable_fraction:.0%}): {", ".join(unstable[:10])}'
        )
    return ReferenceVerdicts(verdicts=stable, unstable=tuple(unstable))


@dataclass(frozen=True)
class ParityResult:
    """How a run's verdicts differ from the reference; unstable gremlins are excluded and listed."""

    changed: tuple[str, ...] = ()
    missing: tuple[str, ...] = ()
    extra: tuple[str, ...] = ()
    unstable_excluded: tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        """Whether every reference gremlin is present with its reference verdict and none is extra."""
        return not (self.changed or self.missing or self.extra)

    def problems(self) -> list[str]:
        """One line per mismatch, prefixed with its kind."""
        return [
            *(f'changed: {change}' for change in self.changed),
            *(f'missing: {gremlin}' for gremlin in self.missing),
            *(f'extra: {gremlin}' for gremlin in self.extra),
        ]


def check_parity(reference: ReferenceVerdicts, run: Mapping[str, str]) -> ParityResult:
    """Compare a run with the reference; any changed, missing or extra gremlin fails parity."""
    unstable = set(reference.unstable)
    expected = reference.verdicts
    seen = {gremlin: verdict for gremlin, verdict in run.items() if gremlin not in unstable}
    return ParityResult(
        changed=tuple(
            f'{gremlin}: {expected[gremlin]} -> {seen[gremlin]}'
            for gremlin in sorted(expected.keys() & seen.keys())
            if expected[gremlin] != seen[gremlin]
        ),
        missing=tuple(sorted(expected.keys() - seen.keys())),
        extra=tuple(sorted(seen.keys() - expected.keys())),
        unstable_excluded=tuple(sorted(unstable)),
    )
