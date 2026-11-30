"""History management for gremlin mutation testing reports.

Provides functions for persisting per-run mutation scores to a JSON history
file so that trend charts can be rendered across multiple runs.
"""

from __future__ import annotations

import contextlib
from datetime import (
    UTC,
    datetime,
)
import json
import logging
from pathlib import Path
import tempfile
from typing import (
    TYPE_CHECKING,
    Any,
)

from pytest_gremlins.notices import TERMINAL_NOTICE
from pytest_gremlins.reporting.results import GremlinResultStatus

if TYPE_CHECKING:
    from pytest_gremlins.reporting.score import MutationScore

logger = logging.getLogger(__name__)


class HistoryReadError(OSError):
    """The history file could not be read, or is corrupt and could not be replaced.

    The cause is chained from the original error: the read ``OSError``, or the write ``OSError`` when the file
    is corrupt.
    """


def _build_operator_data(score: MutationScore) -> dict[str, dict[str, int]]:
    """Aggregate per-operator totals and survivor counts from a MutationScore.

    Args:
        score: The MutationScore whose results are aggregated.

    Returns:
        Mapping of operator name to ``{'total': int, 'survived': int}``.
    """
    op_data: dict[str, dict[str, int]] = {}
    for result in score.results:
        op = result.gremlin.operator_name
        if op not in op_data:
            op_data[op] = {'total': 0, 'survived': 0}
        op_data[op]['total'] += 1
        if result.status == GremlinResultStatus.SURVIVED:
            op_data[op]['survived'] += 1
    return op_data


def _write_atomically(path: Path, text: str) -> None:
    """Write *text* to *path* so a failed write leaves any existing file untouched.

    The text goes to a temporary file in the same directory, which then replaces *path* in one step.
    The temporary file is removed when anything fails.
    """
    with tempfile.NamedTemporaryFile(
        mode='w', encoding='utf-8', dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp', delete=False
    ) as temp_file:
        temp_path = Path(temp_file.name)
        try:
            temp_file.write(text)
            temp_file.close()
            temp_path.replace(path)
        except BaseException:
            with contextlib.suppress(OSError):
                temp_path.unlink()
            raise


def append_history_entry(
    rootdir: Path,
    score: MutationScore,
    history_limit: int = 30,
    history_path: Path | None = None,
) -> Path:
    """Append a history entry to the JSON history file and enforce the cap.

    The history file lives at ``<rootdir>/coverage/gremlins/history.json``
    unless overridden by *history_path*.

    Each entry has the shape::

        {
            "timestamp": "<ISO8601>",
            "score": <float>,
            "by_file": {"<path>": <score_float>, ...},
            "by_operator": {"<op>": {"total": <int>, "survived": <int>}, ...}
        }

    Args:
        rootdir: Project root directory (anchor for default history path).
        score: The MutationScore to record.
        history_limit: Maximum number of history entries to retain (oldest dropped).
        history_path: Override the default history file path.

    Returns:
        Path to the history JSON file.

    Raises:
        HistoryReadError: The existing history file cannot be read, or it is corrupt (invalid JSON, not valid
            UTF-8 or nested too deeply) and cannot be replaced. An ``OSError`` subclass chained from the original
            error. The caller reports it once.
        OSError: The history file cannot be written (the existing history was read fine).
    """
    path = history_path or (rootdir / 'coverage' / 'gremlins' / 'history.json')
    path.parent.mkdir(parents=True, exist_ok=True)

    existing: list[dict[str, Any]] = []
    decode_error: ValueError | RecursionError | None = None
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding='utf-8'))
        except OSError as error:
            raise HistoryReadError(f'{type(error).__name__}: {error}') from error
        except (ValueError, RecursionError) as error:
            decode_error = error

    by_file = {fp: round(fs.percentage, 2) for fp, fs in score.by_file().items()}

    entry = {
        'timestamp': datetime.now(UTC).isoformat(),
        'score': round(score.percentage, 2),
        'by_file': by_file,
        'by_operator': _build_operator_data(score),
    }

    existing.append(entry)
    if len(existing) > history_limit:
        existing = existing[-history_limit:]

    try:
        _write_atomically(path, json.dumps(existing, indent=2))
    except OSError as write_error:
        if decode_error is not None:
            message = (
                f'existing history is corrupt ({type(decode_error).__name__}) and could not be replaced: '
                f'{type(write_error).__name__}: {write_error}'
            )
            raise HistoryReadError(message) from write_error
        raise
    if decode_error is not None:
        logger.warning(
            'Could not read existing history from %s, starting fresh',
            path,
            exc_info=decode_error,
            extra=TERMINAL_NOTICE,
        )
    return path


def load_history(history_path: Path) -> list[dict[str, Any]]:
    """Load history entries from the JSON file.

    Args:
        history_path: Path to the history JSON file.

    Returns:
        List of history entry dicts, or empty list if the file is absent, invalid JSON, not valid UTF-8 or nested
        too deeply.
    """
    if not history_path.exists():
        return []
    try:
        result: list[dict[str, Any]] = json.loads(history_path.read_text(encoding='utf-8'))
    except (ValueError, RecursionError, OSError):
        logger.warning('Could not load history from %s', history_path, exc_info=True, extra=TERMINAL_NOTICE)
        return []
    else:
        return result
