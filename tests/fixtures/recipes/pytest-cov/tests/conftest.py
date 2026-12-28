"""Stands in for installing the project (``pip install -e .``): makes ``src`` importable.

The page's ``pyproject.toml`` sets no ``pythonpath``, and the page installs the project in its CI examples
(``pip install -e ".[dev]"``). The recipe harness does not run that step, so this shim stands in for it.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
