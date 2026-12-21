"""Load a script under ``scripts/`` as a module, so a test can call what it defines."""

from __future__ import annotations

import importlib.util
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path
    from types import ModuleType


def load_script(path: Path) -> ModuleType:
    """Import the Python file at ``path`` under its file name and register it in ``sys.modules``.

    Args:
        path: The script to import, such as ``scripts/check_action_cookbook.py``.

    Returns:
        The executed module, registered in ``sys.modules`` under ``path.stem``.

    Raises:
        ImportError: ``path`` is not a Python file that can be imported.
    """
    spec = importlib.util.spec_from_file_location(path.stem, path)
    if spec is None or spec.loader is None:
        msg = f'cannot load {path} as a Python module'
        raise ImportError(msg)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
