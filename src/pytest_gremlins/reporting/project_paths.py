"""Project-relative file paths for the exported reports.

The Stryker and SonarQube exporters both key their output by file path, and both consumers expect that path relative
to the project root, so the two share one rule for producing it.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

_PATH_MODULE = os.path


def relative_to_project_root(file_path: str, project_root: str | None) -> str:
    r"""Return ``file_path`` relative to ``project_root`` as a POSIX path, or normalized when it is not below it.

    Both paths are normalized first, so ``..`` and ``.`` components are folded away: ``pkg/../mod.py`` is ``mod.py``
    and a file reached through ``../shared`` is never reported as a key that escapes the root. The normalized paths
    are compared by component, so a sibling directory that shares the root's prefix is not inside it. For absolute
    paths, the symlink-resolved paths are compared next, so a root the caller spelled through a symlink (macOS
    ``/var`` for ``/private/var``) still matches a resolved file path. A path that cannot be resolved (a symlink
    loop raises ``OSError`` or, before Python 3.13, ``RuntimeError``) is compared as given. Every returned path uses
    forward slashes on every platform, because Stryker and SonarQube key their reports by it.

    Args:
        file_path: The file path as recorded on the gremlin.
        project_root: The project root, or ``None`` or an empty string to leave the path alone.

    Returns:
        The path relative to the root with forward slashes. A path outside the root comes back normalized (still
        absolute when it was). ``file_path`` comes back as given, apart from its separators becoming forward slashes
        (``C:\\x\\y.py`` is ``C:/x/y.py`` on Windows), when no root is given, or when one path is absolute and the
        other relative.

    Example:
        >>> relative_to_project_root('/home/user/project/pkg/mod.py', '/home/user/project')
        'pkg/mod.py'
        >>> relative_to_project_root('/a/proj2/x.py', '/a/proj')
        '/a/proj2/x.py'
        >>> relative_to_project_root('src/pkg/auth.py', 'src')
        'pkg/auth.py'
    """
    if project_root is None or project_root == '':
        return _with_forward_slashes(file_path)
    path = Path(_PATH_MODULE.normpath(file_path))
    root = Path(_PATH_MODULE.normpath(project_root))
    if path.is_absolute() != root.is_absolute():
        return _with_forward_slashes(file_path)
    for candidate_path, candidate_root in _candidate_pairs(path, root):
        try:
            return candidate_path.relative_to(candidate_root).as_posix()
        except ValueError:
            continue
    return path.as_posix()


def _with_forward_slashes(file_path: str) -> str:
    """Return ``file_path`` with the platform separator replaced by ``/`` (a no-op where that is already ``/``)."""
    return file_path.replace(_PATH_MODULE.sep, '/')


def _candidate_pairs(path: Path, root: Path) -> list[tuple[Path, Path]]:
    """Return the path pairs to compare: as given, then symlink-resolved when the paths are absolute."""
    pairs = [(path, root)]
    if path.is_absolute():
        with contextlib.suppress(OSError, RuntimeError):
            pairs.append((path.resolve(), root.resolve()))
    return pairs
