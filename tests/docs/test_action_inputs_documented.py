"""The docs use only inputs that pytest-gremlins-action has, and state the defaults it has (#1255).

``action_inputs_snapshot.json`` records the action's inputs and defaults at one release. ``scripts/
check_action_snapshot.py`` runs weekly and flags a new release whose inputs differ from it, and these tests flag
docs that differ from the snapshot.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.json_documents import (
    JsonObject,
    json_object,
    json_text,
)
from tests.script_module import load_script

from .action_usage import (
    ACTION_REF_PREFIX,
    action_uses_line_count,
    action_with_keys,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_ROOT = REPO_ROOT / 'docs'
SNAPSHOT_PATH = Path(__file__).resolve().parent / 'action_inputs_snapshot.json'
COOKBOOK_CHECKER = REPO_ROOT / 'scripts' / 'check_action_cookbook.py'


def _pages_using_the_action() -> list[Path]:
    candidates = [*sorted(DOCS_ROOT.rglob('*.md')), REPO_ROOT / 'README.md']
    return [page for page in candidates if page.is_file() and ACTION_REF_PREFIX in _read(page).lower()]


def _read(page: Path) -> str:
    return page.read_text(encoding='utf-8')


def _snapshot() -> JsonObject:
    return json_object(json.loads(_read(SNAPSHOT_PATH)))


def _snapshot_inputs() -> dict[str, str]:
    return {name: json_text(default) for name, default in json_object(_snapshot()['inputs']).items()}


PAGES_USING_THE_ACTION = _pages_using_the_action()


@pytest.mark.medium
class DescribeDocsAgainstTheSnapshot:
    def it_looks_for_the_action_the_snapshot_records(self) -> None:
        assert f'{_snapshot()["action"]}@' == ACTION_REF_PREFIX

    def it_finds_the_pages_that_use_the_action(self) -> None:
        assert {DOCS_ROOT / 'cookbook' / 'github-action.md', DOCS_ROOT / 'guide' / 'configuration.md'} <= set(
            PAGES_USING_THE_ACTION
        )

    @pytest.mark.parametrize('page', PAGES_USING_THE_ACTION, ids=lambda page: page.name)
    def it_parses_every_action_step_on_the_page(self, page: Path) -> None:
        text = _read(page)

        assert len(action_with_keys(text)) == action_uses_line_count(text)

    @pytest.mark.parametrize('page', PAGES_USING_THE_ACTION, ids=lambda page: page.name)
    def it_uses_only_inputs_the_action_has(self, page: Path) -> None:
        used = {key for keys in action_with_keys(_read(page)) for key in keys}

        assert sorted(used - _snapshot_inputs().keys()) == [], f'{page} uses inputs the action does not have'

    def it_states_the_snapshot_default_for_each_input_in_the_cookbook(self) -> None:
        cookbook = load_script(COOKBOOK_CHECKER).parse_cookbook(_read(DOCS_ROOT / 'cookbook' / 'github-action.md'))

        assert cookbook.inputs == _snapshot_inputs()
