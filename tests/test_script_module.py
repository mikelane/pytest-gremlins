"""Loading a script from ``scripts/`` as a module, for the tests that import what it defines."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from tests.script_module import load_script

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.medium
class DescribeLoadScript:
    def it_returns_a_module_named_for_the_file_with_its_definitions(self, tmp_path: Path) -> None:
        script = tmp_path / 'demo_script.py'
        script.write_text('ANSWER = 42\n', encoding='utf-8')

        module = load_script(script)

        assert (module.__name__, module.ANSWER) == ('demo_script', 42)

    def it_registers_the_module_so_its_dataclasses_can_resolve_their_own_names(self, tmp_path: Path) -> None:
        script = tmp_path / 'demo_registered.py'
        script.write_text('X = 1\n', encoding='utf-8')

        module = load_script(script)

        assert sys.modules['demo_registered'] is module

    def it_refuses_a_path_that_is_not_a_python_file(self, tmp_path: Path) -> None:
        with pytest.raises(ImportError, match=r'not-python\.txt'):
            load_script(tmp_path / 'not-python.txt')
