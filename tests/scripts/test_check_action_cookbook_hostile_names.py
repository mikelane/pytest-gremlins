"""Adversarial QA (#1257): drift text from action.yml must not inject workflow commands or break the report's fence."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

SCRIPT = Path(__file__).resolve().parents[2] / 'scripts' / 'check_action_cookbook.py'

HOSTILE_ACTION_YML = """\
name: 'demo'
inputs:
  parallel:
    default: 'true'
  "y\\n::add-mask::true\\nz":
    default: '2'
outputs:
  "o\\n```\\n@someone":
    value: x
"""

COOKBOOK_MD = """\
# GitHub Action

## Action Inputs

| Input | Default | Description |
|-------|---------|-------------|
| `parallel` | `'true'` | Adds `--gremlin-parallel`. |

## Action Outputs

| Output | Description |
|--------|-------------|
| `score` | Mutation score |
"""


def _load_checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location('check_action_cookbook_hostile', SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope='module')
def checker() -> ModuleType:
    return _load_checker()


@pytest.mark.small
class DescribeDriftLinesFromHostileActionNames:
    def it_reports_each_difference_on_a_single_line(self, checker: ModuleType) -> None:
        action = checker.ActionSpec(
            inputs={'parallel': 'true', 'y\n::add-mask::true\nz': '2'}, outputs=frozenset({'o\n```\n@someone'})
        )

        drift = checker.compare(action, checker.parse_cookbook(COOKBOOK_MD))

        assert [line for line in drift if '\n' in line or '\r' in line] == []

    def it_keeps_a_plain_name_in_a_code_span(self, checker: ModuleType) -> None:
        action = checker.ActionSpec(inputs={'parallel': 'true', 'extra': ''}, outputs=frozenset({'score'}))

        assert checker.compare(action, checker.parse_cookbook(COOKBOOK_MD)) == [
            'input `extra` is in action.yml but not in the cookbook'
        ]


@pytest.mark.small
class DescribeParseActionWithHostileNames:
    @pytest.mark.parametrize('name', ['y\\n::add-mask::true', 'a\\rb', 'tab\\there', 'esc\\e[0m'])
    def it_rejects_an_input_name_with_a_control_character(self, checker: ModuleType, name: str) -> None:
        with pytest.raises(checker.ParseError, match='control character'):
            checker.parse_action(f'inputs:\n  "{name}":\n    default: x\n')

    def it_rejects_an_output_name_with_a_control_character(self, checker: ModuleType) -> None:
        with pytest.raises(checker.ParseError, match='control character'):
            checker.parse_action('inputs:\n  a:\n    default: x\noutputs:\n  "o\\n```":\n    value: x\n')

    def it_names_the_offending_name_escaped_on_one_line(self, checker: ModuleType) -> None:
        with pytest.raises(checker.ParseError) as raised:
            checker.parse_action(HOSTILE_ACTION_YML)

        assert "'y\\n::add-mask::true\\nz'" in str(raised.value)


@pytest.mark.medium
class DescribeCommandLineOutputFromHostileActionNames:
    def it_prints_no_line_that_the_runner_reads_as_a_workflow_command(
        self, checker: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        action_yml = tmp_path / 'action.yml'
        cookbook = tmp_path / 'github-action.md'
        action_yml.write_text(HOSTILE_ACTION_YML, encoding='utf-8')
        cookbook.write_text(COOKBOOK_MD, encoding='utf-8')

        checker.main([str(action_yml), str(cookbook)])
        captured = capsys.readouterr()

        assert [line for line in (captured.out + captured.err).splitlines() if line.lstrip().startswith('::')] == []

    def it_exits_two_when_an_action_name_holds_a_control_character(self, checker: ModuleType, tmp_path: Path) -> None:
        action_yml = tmp_path / 'action.yml'
        cookbook = tmp_path / 'github-action.md'
        action_yml.write_text(HOSTILE_ACTION_YML, encoding='utf-8')
        cookbook.write_text(COOKBOOK_MD, encoding='utf-8')

        assert checker.main([str(action_yml), str(cookbook)]) == 2
