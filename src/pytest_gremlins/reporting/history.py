"""History management for gremlin mutation testing reports.

Provides functions for persisting per-run mutation scores to a JSON history
file so that trend charts can be rendered across multiple runs.
"""

from __future__ import annotations

from datetime import (
    UTC,
    datetime,
)
import json
import logging
import os
from pathlib import Path
import shutil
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

HistoryEntry = dict[str, Any]  # any: read from a history.json the user may have edited, unvalidated


class HistoryReadError(OSError):
    """The history file could not be read, or is corrupt and could not be replaced.

    The cause is chained from the original error: the read ``OSError``, or the write ``OSError`` when the file
    is corrupt. ``is_corrupt`` tells the two apart.
    """

    def __init__(self, message: str, *, is_corrupt: bool = False) -> None:
        super().__init__(message)
        self.is_corrupt = is_corrupt


class HistoryWriteError(OSError):
    """The history file could not be written; ``entries`` holds the history that would have been written.

    Carries the ``errno``, ``strerror`` and ``filename`` of the write error, and pickles with its ``entries``.
    """

    def __init__(
        self,
        errno: int | None,
        strerror: str | None,
        filename: str | None = None,
        *,
        entries: list[HistoryEntry] | None = None,
    ) -> None:
        if errno is None:
            super().__init__(strerror)
        else:
            super().__init__(errno, strerror, filename)
        self.entries = entries if entries is not None else []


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


def _build_entry(score: MutationScore) -> HistoryEntry:
    """Build one history entry: the score, the evaluation behind it, and the breakdowns.

    A run with no score (every eligible gremlin errored, or none was eligible) records ``None``: a trend must not
    plot it as 0%. Its timestamp, status, counts and completeness stay, so the run is still on record. A file follows
    the same rule: ``by_file`` holds ``None`` for a file whose eligible gremlins all errored or that had none.
    """
    return {
        'timestamp': datetime.now(UTC).isoformat(),
        'score': score.reported_score,
        'evaluation_status': score.evaluation_status.value,
        'eligible': score.eligible,
        'evaluated': score.evaluated,
        'error': score.error,
        'completeness': score.completeness,
        'by_file': {fp: fs.reported_score for fp, fs in score.by_file().items()},
        'by_operator': _build_operator_data(score),
    }


def _read_existing(path: Path) -> tuple[list[HistoryEntry], ValueError | RecursionError | None]:
    """Read the existing history, returning ``([], decode_error)`` when its content cannot be decoded."""
    if not path.exists():
        return [], None
    try:
        return json.loads(path.read_text(encoding='utf-8')), None
    except OSError as error:
        raise HistoryReadError(f'{type(error).__name__}: {error}') from error
    except (ValueError, RecursionError) as error:
        return [], error


def _replace_text(path: Path, text: str) -> None:
    """Write *text* to *path* so that a failed write leaves the existing file as it was.

    The text goes to a temporary file next to the symlink-resolved target, which takes the target's mode and then
    replaces it, so a symlink keeps pointing at the updated file. A new file, a file the user cannot write (so a
    read-only file still refuses the write), or one whose directory does not let a temporary file be created, is
    written in place.
    """
    target = Path(os.path.realpath(path))
    if not target.is_file() or not os.access(target, os.W_OK):
        path.write_text(text, encoding='utf-8')
        return
    try:
        fd, temp_name = tempfile.mkstemp(prefix=f'.{target.name}.', suffix='.tmp', dir=target.parent)
    except PermissionError:
        path.write_text(text, encoding='utf-8')
        return
    os.close(fd)
    temp_path = Path(temp_name)
    try:
        temp_path.write_text(text, encoding='utf-8')
        shutil.copymode(target, temp_path)
        temp_path.replace(target)
    except BaseException:
        temp_path.unlink(missing_ok=True)
        raise


def _write_history(path: Path, entries: list[HistoryEntry], decode_error: ValueError | RecursionError | None) -> None:
    """Write *entries*, mapping a write failure to the error that says what was lost."""
    try:
        _replace_text(path, json.dumps(entries, indent=2))
    except OSError as write_error:
        if decode_error is not None:
            message = (
                f'existing history is corrupt ({type(decode_error).__name__}) and could not be replaced: '
                f'{type(write_error).__name__}: {write_error}'
            )
            raise HistoryReadError(message, is_corrupt=True) from write_error
        raise HistoryWriteError(
            write_error.errno, write_error.strerror or str(write_error), write_error.filename, entries=entries
        ) from write_error
    if decode_error is not None:
        logger.warning(
            'Could not read existing history from %s, starting fresh',
            path,
            exc_info=decode_error,
            extra=TERMINAL_NOTICE,
        )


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
            "score": <float, or null for a failed run>,
            "evaluation_status": "<complete|partial|failed|no_eligible_gremlins>",
            "eligible": <int>,
            "evaluated": <int>,
            "error": <int>,
            "completeness": <float, or null when nothing was eligible>,
            "by_file": {"<path>": <score_float, or null for a file with no score>, ...},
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
        HistoryWriteError: The history file cannot be written although the existing history was read fine. Its
            ``entries`` hold the history that would have been written, and the cause is the write ``OSError``.
    """
    path = history_path or (rootdir / 'coverage' / 'gremlins' / 'history.json')
    path.parent.mkdir(parents=True, exist_ok=True)

    existing, decode_error = _read_existing(path)

    existing.append(_build_entry(score))
    if len(existing) > history_limit:
        existing = existing[-history_limit:]

    _write_history(path, existing, decode_error)
    return path


def load_history(history_path: Path) -> list[HistoryEntry]:
    """Load history entries from the JSON file.

    Args:
        history_path: Path to the history JSON file.

    Returns:
        List of history entry dicts, or empty list if the file is absent, invalid JSON, not valid UTF-8 or nested
        too deeply.
    """
    try:
        if not history_path.exists():
            return []
        decoded = json.loads(history_path.read_text(encoding='utf-8'))
    except (ValueError, RecursionError, OSError):
        logger.warning('Could not load history from %s', history_path, exc_info=True, extra=TERMINAL_NOTICE)
        return []
    if not isinstance(decoded, list):
        logger.warning(
            'History file %s does not hold a JSON list, so it is treated as empty', history_path, extra=TERMINAL_NOTICE
        )
        return []
    return decoded
