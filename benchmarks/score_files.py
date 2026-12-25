"""Typed views of the scorer's files: the manifest, score files and reference files (#1109).

JSON and TOML parse to ``object``. Each parser here narrows that with ``isinstance`` checks and raises
``ScorerError`` naming the field that is missing or has the wrong type, so a malformed file ends the command with
exit 2 and a message, never a traceback. Nothing here touches the filesystem.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import math
from typing import TypeVar

SCORE_SCHEMA = 3
REFERENCE_SCHEMA = 1
SCENARIOS = ('cold', 'edit_loop')
_T = TypeVar('_T')


class ScorerError(Exception):
    """The scorer could not run; the message says why."""


@dataclass(frozen=True)
class ReferenceVerdicts:
    """The verdicts a faithful run must reproduce, and the gremlins excluded because their verdict is unstable."""

    verdicts: dict[str, str]
    unstable: tuple[str, ...]


@dataclass(frozen=True)
class Edit:
    """The scripted one-line source edit of the edit-loop scenario."""

    file: str
    old: str
    new: str
    description: str


@dataclass(frozen=True)
class Project:
    """One manifest project: where to fetch it, how to run it and which edit to apply."""

    url: str
    tag: str
    commit: str
    requirements: tuple[str, ...]
    gremlin_targets: str
    pytest_args: tuple[str, ...]
    timeout_seconds: int
    env: dict[str, str]
    edit: Edit
    holdout: bool


@dataclass(frozen=True)
class Pin:
    """What a score file records about what it scored: the commit, the edit and the installed packages."""

    url: str
    tag: str
    commit: str
    edit: Edit
    packages: tuple[str, ...]


@dataclass(frozen=True)
class RunRecord:
    """One timed run: wall seconds, how many gremlins were re-tested, the load before it and every verdict."""

    seconds: float
    gremlins_tested: int
    cache_hits: int
    load_avg: float
    verdicts: dict[str, str]


@dataclass(frozen=True)
class ScoreFile:
    """The result of ``score.py run``."""

    schema: int
    ref: str
    ref_sha: str
    node: str
    system: str
    python: str
    started_at: str
    repeats: int
    gremlins_args: tuple[str, ...]
    corpus: dict[str, Pin]
    projects: dict[str, dict[str, tuple[RunRecord, ...]]]


@dataclass(frozen=True)
class ReferenceEnvironment:
    """The Python and the installed packages a reference was made in; ``backfilled`` when read from the venv later."""

    python: str
    packages: tuple[str, ...]
    backfilled: bool


@dataclass(frozen=True)
class ReferenceDocument:
    """A checked-in reference file: the verdicts of an uncached sequential run, per scenario."""

    project: str
    tag: str
    edit: Edit
    scenarios: dict[str, ReferenceVerdicts]
    generated_from: str = ''
    environment: ReferenceEnvironment | None = None


def as_object(value: object, where: str) -> dict[str, object]:
    """Return ``value`` as a mapping with string keys."""
    if not isinstance(value, dict):
        raise ScorerError(f'{where}: expected an object, got {type(value).__name__}')
    bad = [key for key in value if not isinstance(key, str)]
    if bad:
        raise ScorerError(f'{where}: expected string keys, got {bad[0]!r}')
    return {str(key): item for key, item in value.items()}


def _member(obj: Mapping[str, object], key: str, where: str) -> object:
    if key not in obj:
        raise ScorerError(f'{where}: missing field {key!r}')
    return obj[key]


def _typed(value: object, kind: type[_T], where: str, label: str) -> _T:
    if isinstance(value, bool) and kind is not bool:
        raise ScorerError(f'{where}: expected {label}, got a boolean')
    if not isinstance(value, kind):
        raise ScorerError(f'{where}: expected {label}, got {type(value).__name__}')
    return value


def _text(obj: Mapping[str, object], key: str, where: str) -> str:
    return _typed(_member(obj, key, where), str, f'{where}.{key}', 'a string')


def _whole(obj: Mapping[str, object], key: str, where: str) -> int:
    return _typed(_member(obj, key, where), int, f'{where}.{key}', 'an integer')


def _count(obj: Mapping[str, object], key: str, where: str) -> int:
    value = _whole(obj, key, where)
    if value < 0:
        raise ScorerError(f'{where}.{key}: expected a count of 0 or more, got {value}')
    return value


def _number(obj: Mapping[str, object], key: str, where: str) -> float:
    value = _member(obj, key, where)
    if isinstance(value, int) and not isinstance(value, bool):
        return float(value)
    return _typed(value, float, f'{where}.{key}', 'a number')


def _seconds(obj: Mapping[str, object], key: str, where: str) -> float:
    value = _number(obj, key, where)
    if not math.isfinite(value) or value <= 0:
        raise ScorerError(f'{where}.{key}: expected a positive, finite number of seconds, got {value}')
    return value


def _strings(
    obj: Mapping[str, object], key: str, where: str, *, default: tuple[str, ...] | None = None
) -> tuple[str, ...]:
    if key not in obj and default is not None:
        return default
    items = _typed(_member(obj, key, where), list, f'{where}.{key}', 'a list')
    return tuple(_typed(item, str, f'{where}.{key}[{index}]', 'a string') for index, item in enumerate(items))


def _string_map(value: object, where: str) -> dict[str, str]:
    return {key: _typed(item, str, f'{where}.{key}', 'a string') for key, item in as_object(value, where).items()}


def _edit(value: object, where: str) -> Edit:
    obj = as_object(value, where)
    return Edit(
        _text(obj, 'file', where), _text(obj, 'old', where), _text(obj, 'new', where), _text(obj, 'description', where)
    )


def parse_corpus(document: object, where: str) -> dict[str, Project]:
    """Read the manifest's ``[projects.*]`` tables."""
    projects = as_object(_member(as_object(document, where), 'projects', where), f'{where}.projects')
    parsed: dict[str, Project] = {}
    for name, value in projects.items():
        at = f'{where}.projects.{name}'
        obj = as_object(value, at)
        parsed[name] = Project(
            url=_text(obj, 'url', at),
            tag=_text(obj, 'tag', at),
            commit=_text(obj, 'commit', at),
            requirements=_strings(obj, 'requirements', at, default=()),
            gremlin_targets=_text(obj, 'gremlin_targets', at),
            pytest_args=_strings(obj, 'pytest_args', at, default=()),
            timeout_seconds=_whole(obj, 'timeout_seconds', at),
            env=_string_map(obj['env'], f'{at}.env') if 'env' in obj else {},
            edit=_edit(_member(obj, 'edit', at), f'{at}.edit'),
            holdout=_typed(obj['holdout'], bool, f'{at}.holdout', 'a boolean') if 'holdout' in obj else False,
        )
    return parsed


def _run(value: object, where: str) -> RunRecord:
    obj = as_object(value, where)
    return RunRecord(
        seconds=_seconds(obj, 'seconds', where),
        gremlins_tested=_count(obj, 'gremlins_tested', where),
        cache_hits=_count(obj, 'cache_hits', where) if 'cache_hits' in obj else 0,
        load_avg=_number(obj, 'load_avg', where) if 'load_avg' in obj else 0.0,
        verdicts=_string_map(_member(obj, 'verdicts', where), f'{where}.verdicts'),
    )


def _scenarios(value: object, where: str) -> dict[str, tuple[RunRecord, ...]]:
    scenarios = as_object(_member(as_object(value, where), 'scenarios', where), f'{where}.scenarios')
    parsed: dict[str, tuple[RunRecord, ...]] = {}
    for scenario in SCENARIOS:
        at = f'{where}.scenarios.{scenario}'
        entry = as_object(_member(scenarios, scenario, f'{where}.scenarios'), at)
        runs = _typed(_member(entry, 'runs', at), list, f'{at}.runs', 'a list')
        if not runs:
            raise ScorerError(f'{at}.runs: no runs recorded')
        parsed[scenario] = tuple(_run(run, f'{at}.runs[{index}]') for index, run in enumerate(runs))
    return parsed


def _pin(value: object, where: str) -> Pin:
    obj = as_object(value, where)
    return Pin(
        url=_text(obj, 'url', where),
        tag=_text(obj, 'tag', where),
        commit=_text(obj, 'commit', where),
        edit=_edit(_member(obj, 'edit', where), f'{where}.edit'),
        packages=_strings(obj, 'packages', where),
    )


def parse_score_file(document: object, where: str) -> ScoreFile:
    """Read a score file written by ``score.py run``."""
    obj = as_object(document, where)
    schema = _whole(obj, 'schema', where)
    if schema != SCORE_SCHEMA:
        raise ScorerError(f'{where}: score file schema {schema}, expected {SCORE_SCHEMA}; run the scorer again')
    corpus = as_object(_member(obj, 'corpus', where), f'{where}.corpus')
    projects = as_object(_member(obj, 'projects', where), f'{where}.projects')
    return ScoreFile(
        schema=schema,
        ref=_text(obj, 'ref', where),
        ref_sha=_text(obj, 'ref_sha', where),
        node=_text(obj, 'node', where),
        system=_text(obj, 'system', where),
        python=_text(obj, 'python', where),
        started_at=_text(obj, 'started_at', where),
        repeats=_whole(obj, 'repeats', where),
        gremlins_args=_strings(obj, 'gremlins_args', where),
        corpus={name: _pin(pin, f'{where}.corpus.{name}') for name, pin in corpus.items()},
        projects={name: _scenarios(value, f'{where}.projects.{name}') for name, value in projects.items()},
    )


def _reference_environment(value: object, where: str) -> ReferenceEnvironment:
    obj = as_object(value, where)
    return ReferenceEnvironment(
        python=_text(obj, 'python', where),
        packages=_strings(obj, 'packages', where),
        backfilled=_typed(obj['backfilled'], bool, f'{where}.backfilled', 'a boolean')
        if 'backfilled' in obj
        else False,
    )


def parse_reference(document: object, where: str) -> ReferenceDocument:
    """Read a checked-in reference file."""
    obj = as_object(document, where)
    schema = _whole(obj, 'schema', where)
    if schema != REFERENCE_SCHEMA:
        raise ScorerError(f'{where}: reference schema {schema}, expected {REFERENCE_SCHEMA}; regenerate it')
    scenarios = as_object(_member(obj, 'scenarios', where), f'{where}.scenarios')
    parsed: dict[str, ReferenceVerdicts] = {}
    for scenario in SCENARIOS:
        at = f'{where}.scenarios.{scenario}'
        entry = as_object(_member(scenarios, scenario, f'{where}.scenarios'), at)
        verdicts = _string_map(_member(entry, 'verdicts', at), f'{at}.verdicts')
        if not verdicts:
            raise ScorerError(f'{at}.verdicts: the reference has no gremlins; regenerate it')
        parsed[scenario] = ReferenceVerdicts(verdicts=verdicts, unstable=_strings(entry, 'unstable', at))
    return ReferenceDocument(
        project=_text(obj, 'project', where),
        tag=_text(obj, 'tag', where),
        edit=_edit(_member(obj, 'edit', where), f'{where}.edit'),
        scenarios=parsed,
        generated_from=_text(obj, 'generated_from', where) if 'generated_from' in obj else '',
        environment=_reference_environment(obj['environment'], f'{where}.environment')
        if 'environment' in obj
        else None,
    )
