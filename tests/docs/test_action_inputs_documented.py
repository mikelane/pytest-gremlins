"""The docs use only inputs that pytest-gremlins-action has, and state the defaults it has (#1255).

``action_inputs_snapshot.json`` records the action's inputs and defaults at one release. ``scripts/
check_action_snapshot.py`` runs weekly and flags a new release whose inputs differ from it, and these tests flag
docs that differ from the snapshot.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys
from typing import TYPE_CHECKING

import pytest

from tests.json_documents import (
    JsonObject,
    json_object,
    json_text,
)

from .action_usage import (
    ACTION_REF_PREFIX,
    action_uses_line_count,
    action_with_keys,
)

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
DOCS_ROOT = REPO_ROOT / 'docs'
SNAPSHOT_PATH = Path(__file__).resolve().parent / 'action_inputs_snapshot.json'
COOKBOOK_CHECKER = REPO_ROOT / 'scripts' / 'check_action_cookbook.py'

ONE_STEP = """\
```yaml
steps:
  - uses: mikelane/pytest-gremlins-action@v1
    with:
      parallel: 'true'
      workers: '4'
```
"""


@pytest.mark.small
class DescribeActionWithKeys:
    def it_reads_the_with_keys_of_an_action_step(self) -> None:
        assert action_with_keys(ONE_STEP) == [('parallel', 'workers')]

    def it_reads_an_indented_fragment_of_steps(self) -> None:
        fragment = (
            "```yaml\n      - uses: mikelane/pytest-gremlins-action@v1\n        with:\n          cache: 'true'\n```\n"
        )

        assert action_with_keys(fragment) == [('cache',)]

    def it_reads_a_step_without_with_as_no_keys(self) -> None:
        bare = '```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  id: gremlins\n```\n'

        assert action_with_keys(bare) == [()]

    def it_finds_steps_nested_in_a_full_workflow(self) -> None:
        workflow = (
            '```yaml\njobs:\n  gremlins:\n    steps:\n      - uses: actions/checkout@v4\n'
            "      - uses: mikelane/pytest-gremlins-action@v1\n        with:\n          targets: 'src'\n```\n"
        )

        assert action_with_keys(workflow) == [('targets',)]

    def it_reads_a_fence_indented_inside_an_admonition(self) -> None:
        admonition = (
            '!!! tip\n\n    ```yaml\n    - uses: mikelane/pytest-gremlins-action@v1\n'
            "      with:\n        pr-comment: 'false'\n    ```\n"
        )

        assert action_with_keys(admonition) == [('pr-comment',)]

    def it_reads_a_tilde_fence(self) -> None:
        tilde = "~~~yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  with:\n    workers: '2'\n~~~\n"

        assert action_with_keys(tilde) == [('workers',)]

    def it_skips_blocks_that_do_not_use_the_action(self) -> None:
        other = '```bash\npytest --gremlins | tee out.txt\n```\n\n```yaml\n- uses: actions/checkout@v4\n```\n'

        assert action_with_keys(other) == []

    def it_refuses_a_block_that_uses_the_action_but_is_not_yaml(self) -> None:
        broken = '```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  with: [\n```\n'

        with pytest.raises(ValueError, match='pytest-gremlins-action'):
            action_with_keys(broken)

    def it_refuses_a_with_that_is_not_a_mapping(self) -> None:
        listed = '```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  with: [parallel]\n```\n'

        with pytest.raises(TypeError, match='not a mapping'):
            action_with_keys(listed)


@pytest.mark.small
class DescribeActionUsesLineCount:
    def it_counts_list_and_mapping_uses_lines_but_not_prose(self) -> None:
        page = (
            'Use `mikelane/pytest-gremlins-action@v1`.\n\n'
            '```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  uses: mikelane/pytest-gremlins-action@v1\n```\n'
        )

        assert action_uses_line_count(page) == 2

    @pytest.mark.parametrize('quote', ["'", '"'])
    def it_counts_a_quoted_uses_value_as_the_parser_reads_it(self, quote: str) -> None:
        page = f'```yaml\n- uses: {quote}mikelane/pytest-gremlins-action@v1{quote}\n```\n'

        assert action_uses_line_count(page) == len(action_with_keys(page)) == 1


def _load_cookbook_checker() -> ModuleType:
    spec = importlib.util.spec_from_file_location('check_action_cookbook', COOKBOOK_CHECKER)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _pages_using_the_action() -> list[Path]:
    candidates = [*sorted(DOCS_ROOT.rglob('*.md')), REPO_ROOT / 'README.md']
    return [page for page in candidates if page.is_file() and action_uses_line_count(_read(page)) > 0]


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
        cookbook = _load_cookbook_checker().parse_cookbook(_read(DOCS_ROOT / 'cookbook' / 'github-action.md'))

        assert cookbook.inputs == _snapshot_inputs()
