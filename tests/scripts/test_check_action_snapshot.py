"""Tests for scripts/check_action_snapshot.py -- the weekly check of the action snapshot against its latest release.

The GitHub API is replaced by a fake ``fetch`` that serves canned JSON, so no test touches the network.
"""

from __future__ import annotations

import base64
import importlib.util
from pathlib import Path
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import ModuleType

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f'{name}.py')
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(SCRIPTS))
try:
    _load('check_ci_passed')
    _load('check_action_cookbook')
    checker = _load('check_action_snapshot')
finally:
    sys.path.remove(str(SCRIPTS))


@pytest.mark.small
class DescribeCompareInputs:
    def it_reports_nothing_when_names_and_defaults_match(self) -> None:
        assert checker.compare_inputs({'parallel': 'true'}, {'parallel': 'true'}) == []

    def it_names_an_input_the_release_added(self) -> None:
        differences = checker.compare_inputs({'parallel': 'true'}, {'parallel': 'true', 'shard': ''})

        assert differences == ['input `shard` is in the release but not in the snapshot']

    def it_names_an_input_the_release_removed(self) -> None:
        differences = checker.compare_inputs({'parallel': 'true', 'workers': ''}, {'parallel': 'true'})

        assert differences == ['input `workers` is in the snapshot but not in the release']

    def it_names_an_input_whose_default_changed(self) -> None:
        differences = checker.compare_inputs({'parallel': 'true'}, {'parallel': 'false'})

        assert differences == ["input `parallel` default: the snapshot has 'true', the release has 'false'"]


REPO = 'owner/action'
RELEASE_PATH = f'/repos/{REPO}/releases/latest'

ACTION_YML = """\
name: 'demo'
inputs:
  parallel:
    description: 'Enable parallel execution'
    default: 'true'
  workers:
    description: 'Worker count'
runs:
  using: 'composite'
  steps: []
"""


def _contents_path(tag: str) -> str:
    return f'/repos/{REPO}/contents/action.yml?ref={tag}'


def _encoded(text: str) -> dict[str, str]:
    return {'encoding': 'base64', 'content': base64.b64encode(text.encode()).decode()}


def _fake_fetch(answers: dict[str, object]) -> Callable[[str], object]:
    def fetch(path: str) -> object:
        return answers[path]

    return fetch


@pytest.mark.small
class DescribeLatestReleaseInputs:
    def it_reads_the_inputs_of_action_yml_at_the_latest_release_tag(self) -> None:
        fetch = _fake_fetch({RELEASE_PATH: {'tag_name': 'v1.4.0'}, _contents_path('v1.4.0'): _encoded(ACTION_YML)})

        release = checker.latest_release_inputs(fetch, REPO)

        assert (release.tag, release.inputs) == ('v1.4.0', {'parallel': 'true', 'workers': ''})

    @pytest.mark.parametrize('tag', ['v1.4.0?ref=main', '../v1', '', 'latest'])
    def it_refuses_a_tag_that_is_not_a_version(self, tag: str) -> None:
        fetch = _fake_fetch({RELEASE_PATH: {'tag_name': tag}})

        with pytest.raises(checker.CannotCheckError, match='not a version tag'):
            checker.latest_release_inputs(fetch, REPO)

    @pytest.mark.parametrize('answer', [[], {'name': 'v1.4.0'}, {'tag_name': 140}])
    def it_refuses_a_release_answer_without_a_tag_name(self, answer: object) -> None:
        fetch = _fake_fetch({RELEASE_PATH: answer})

        with pytest.raises(checker.CannotCheckError, match='release'):
            checker.latest_release_inputs(fetch, REPO)

    @pytest.mark.parametrize(
        'contents',
        [[], {'encoding': 'none', 'content': ''}, {'encoding': 'base64'}, {'encoding': 'base64', 'content': '%%%'}],
    )
    def it_refuses_contents_it_cannot_decode(self, contents: object) -> None:
        fetch = _fake_fetch({RELEASE_PATH: {'tag_name': 'v1.4.0'}, _contents_path('v1.4.0'): contents})

        with pytest.raises(checker.CannotCheckError, match=r'action\.yml'):
            checker.latest_release_inputs(fetch, REPO)


SNAPSHOT_JSON = '{"action": "owner/action", "tag": "v1.3.0", "inputs": {"parallel": "true", "workers": ""}}'


@pytest.mark.small
class DescribeParseSnapshot:
    def it_reads_the_action_the_tag_and_the_inputs(self) -> None:
        snapshot = checker.parse_snapshot(SNAPSHOT_JSON)

        assert (snapshot.action, snapshot.tag, snapshot.inputs) == (
            'owner/action',
            'v1.3.0',
            {'parallel': 'true', 'workers': ''},
        )

    @pytest.mark.parametrize(
        'text',
        [
            'not json',
            '[]',
            '{"tag": "v1.3.0", "inputs": {}}',
            '{"action": "owner/action", "inputs": {}}',
            '{"action": "owner/action", "tag": "v1.3.0"}',
            '{"action": "owner/action", "tag": "v1.3.0", "inputs": {}}',
            '{"action": "owner/action", "tag": "v1.3.0", "inputs": {"parallel": true}}',
            '{"action": "owner/action", "tag": "v1.3.0", "inputs": ["parallel"]}',
        ],
    )
    def it_refuses_a_snapshot_without_an_action_a_tag_and_string_defaults(self, text: str) -> None:
        with pytest.raises(checker.CannotCheckError, match='snapshot'):
            checker.parse_snapshot(text)
