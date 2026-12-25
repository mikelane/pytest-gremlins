"""Killer controls (#1109 spike, experiment 7): the parent side of checking killing tests on unmutated code.

Before a gremlin may try its last killing test alone, that test must pass alone on unmutated code in this run: the
edit that triggered the run may have changed what the test does. One unmutated child collects the node ids, then
forks once per killing test after collection (see :mod:`pytest_gremlins.parallel.killer_control_child`). Anything
short of a clean pass, a child that cannot start, a run that times out, a missing result, reads as not passed, and
those gremlins take today's path.
"""

from __future__ import annotations

import contextlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import (
    TYPE_CHECKING,
    TypeGuard,
    get_args,
)

from pytest_gremlins import process_tree
from pytest_gremlins.node_id_file import command_with_node_ids_file
from pytest_gremlins.parallel.killer_first import (
    CONTROLS_ENV_VAR,
    ControlOutcome,
)
from pytest_gremlins.parallel.run_temp import private_basetemp

if TYPE_CHECKING:
    from collections.abc import (
        Mapping,
        Sequence,
    )

_OUTCOMES: frozenset[str] = frozenset(get_args(ControlOutcome))


def _is_outcome(value: object) -> TypeGuard[ControlOutcome]:
    return isinstance(value, str) and value in _OUTCOMES


def run_killer_controls(
    command: Sequence[str],
    node_ids: Sequence[str],
    killers: Sequence[str],
    cwd: Path,
    env: Mapping[str, str],
    *,
    timeout: float,
    node_ids_dir: Path | None,
    overall_timeout: float | None = None,
) -> dict[str, ControlOutcome]:
    """Run each killing test alone, unmutated, after one collection of ``node_ids``; return each test's outcome.

    Args:
        command: The base gremlin test command.
        node_ids: The node ids to collect.
        killers: The killing tests to check, as collected node ids.
        cwd: Directory to run in (the project root).
        env: Environment for the child, without an active gremlin.
        timeout: Seconds each killing test may run.
        overall_timeout: Seconds the whole child may run; by default one ``timeout`` per killing test plus one for
            collection.
        node_ids_dir: Directory to hold the node-ids file, or ``None`` to put the ids on the command line.

    Returns:
        One outcome per killing test; only ``'passed'`` lets its gremlins try it first.
    """
    work_dir = tempfile.mkdtemp(prefix='pytest_gremlins_controls_')
    try:
        results_file = Path(work_dir) / 'results.json'
        request_file = Path(work_dir) / 'request.json'
        request_file.write_text(
            json.dumps({'killers': list(killers), 'results': str(results_file), 'timeout': timeout}), encoding='utf-8'
        )
        child_env = {**env, CONTROLS_ENV_VAR: str(request_file)}
        with (
            contextlib.suppress(OSError, subprocess.TimeoutExpired),
            private_basetemp(command_with_node_ids_file(command, node_ids, node_ids_dir), child_env) as (
                run_command,
                run_env,
            ),
        ):
            bound = overall_timeout if overall_timeout is not None else timeout * (len(killers) + 1)
            process_tree.run_bounded(run_command, cwd=str(cwd), env=run_env, timeout=bound)
        reported = _read_outcomes(results_file)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    return {killer: reported.get(killer, 'missing') for killer in killers}


def _read_outcomes(results_file: Path) -> dict[str, ControlOutcome]:
    try:
        document = json.loads(results_file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(document, dict):
        return {}
    return {killer: outcome for killer, outcome in document.items() if isinstance(killer, str) and _is_outcome(outcome)}
