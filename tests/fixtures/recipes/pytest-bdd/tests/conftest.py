"""Stands in for installing the project (``pip install -e .``), which the page assumes: makes ``src`` importable."""

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
