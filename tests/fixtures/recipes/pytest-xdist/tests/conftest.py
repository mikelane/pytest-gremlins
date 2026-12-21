"""Stands in for installing the project (``pip install -e .``), which the page assumes: makes ``src`` importable.

The page's ``pyproject.toml`` sets no ``pythonpath``, and the page shows no install step, so a user's project is
installed in editable mode before these tests run.
"""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
