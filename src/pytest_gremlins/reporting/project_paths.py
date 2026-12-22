"""Project-relative file paths for the exported reports.

The Stryker and SonarQube exporters both key their output by file path, and both consumers expect that path relative
to the project root, so the two share one rule for producing it.
"""

from __future__ import annotations

from pathlib import Path


def relative_to_project_root(file_path: str, project_root: str | None) -> str:
    """Return ``file_path`` relative to ``project_root`` as a POSIX path, or unchanged when it is not below it.

    The plain paths are compared first. When that fails, the symlink-resolved paths are compared, so a root the
    caller spelled through a symlink (macOS ``/var`` for ``/private/var``) still matches a resolved file path.
    The comparison is by path component, so a sibling directory that shares the root's prefix is not inside it.

    Args:
        file_path: The file path as recorded on the gremlin.
        project_root: The project root, or ``None`` or an empty string to leave the path alone.

    Returns:
        The path relative to the root with forward slashes, or ``file_path`` when it is relative already, outside
        the root, or no root is given.

    Example:
        >>> relative_to_project_root('/home/user/project/pkg/mod.py', '/home/user/project')
        'pkg/mod.py'
        >>> relative_to_project_root('/a/proj2/x.py', '/a/proj')
        '/a/proj2/x.py'
    """
    path = Path(file_path)
    if project_root is None or project_root == '' or not path.is_absolute():
        return file_path
    root = Path(project_root)
    for candidate_path, candidate_root in ((path, root), (path.resolve(), root.resolve())):
        try:
            return candidate_path.relative_to(candidate_root).as_posix()
        except ValueError:
            continue
    return file_path
