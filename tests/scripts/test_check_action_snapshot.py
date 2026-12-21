"""Tests for scripts/check_action_snapshot.py -- the weekly check of the action snapshot against its latest release.

The GitHub API is replaced by a fake ``fetch`` that serves canned JSON, so no test touches the network.
"""

from __future__ import annotations

import base64
import email.message
import importlib.util
from pathlib import Path
import sys
import textwrap
from typing import TYPE_CHECKING
import urllib.error

import pytest

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Mapping,
    )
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

    def it_lists_additions_then_removals_then_default_changes_each_in_name_order(self) -> None:
        snapshot = {'cache': 'true', 'parallel': 'true', 'workers': '', 'targets': ''}
        release = {'cache': 'false', 'parallel': 'false', 'shard': '', 'baseline': ''}

        differences = checker.compare_inputs(snapshot, release)

        assert differences == [
            'input `baseline` is in the release but not in the snapshot',
            'input `shard` is in the release but not in the snapshot',
            'input `targets` is in the snapshot but not in the release',
            'input `workers` is in the snapshot but not in the release',
            "input `cache` default: the snapshot has 'true', the release has 'false'",
            "input `parallel` default: the snapshot has 'true', the release has 'false'",
        ]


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


def _fake_fetch(answers: Mapping[str, object]) -> Callable[[str], object]:
    def fetch(path: str) -> object:
        return answers[path]

    return fetch


@pytest.mark.small
class DescribeLatestReleaseInputs:
    def it_reads_the_inputs_of_action_yml_at_the_latest_release_tag(self) -> None:
        fetch = _fake_fetch({RELEASE_PATH: {'tag_name': 'v1.4.0'}, _contents_path('v1.4.0'): _encoded(ACTION_YML)})

        release = checker.latest_release_inputs(fetch, REPO)

        assert (release.tag, release.inputs) == ('v1.4.0', {'parallel': 'true', 'workers': ''})

    @pytest.mark.parametrize('tag', ['v1', 'v1.4', 'v2.0.0-rc.1'])
    def it_accepts_a_short_or_prerelease_version_tag(self, tag: str) -> None:
        fetch = _fake_fetch({RELEASE_PATH: {'tag_name': tag}, _contents_path(tag): _encoded(ACTION_YML)})

        assert checker.latest_release_inputs(fetch, REPO).tag == tag

    def it_decodes_base64_content_that_github_wraps_across_lines(self) -> None:
        encoded = _encoded(ACTION_YML)
        wrapped = {**encoded, 'content': '\n'.join(textwrap.wrap(encoded['content'], 60)) + '\n'}
        fetch = _fake_fetch({RELEASE_PATH: {'tag_name': 'v1.4.0'}, _contents_path('v1.4.0'): wrapped})

        assert checker.latest_release_inputs(fetch, REPO).inputs == {'parallel': 'true', 'workers': ''}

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


MATCHING_RELEASE = {RELEASE_PATH: {'tag_name': 'v1.4.0'}, _contents_path('v1.4.0'): _encoded(ACTION_YML)}


@pytest.mark.medium
class DescribeMain:
    def _main(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        fetch: Callable[[str], object],
        snapshot: str = SNAPSHOT_JSON,
    ) -> int:
        snapshot_path = tmp_path / 'snapshot.json'
        snapshot_path.write_text(snapshot, encoding='utf-8')
        monkeypatch.setattr(checker, 'github_fetcher', lambda _token: fetch)
        monkeypatch.setenv('GITHUB_TOKEN', 'token')
        return int(checker.main([str(snapshot_path)]))

    def it_exits_0_and_names_both_tags_when_the_inputs_match(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = self._main(monkeypatch, tmp_path, _fake_fetch(MATCHING_RELEASE))

        assert code == 0
        assert capsys.readouterr().out == 'The snapshot (v1.3.0) matches the inputs of the latest release (v1.4.0).\n'

    def it_exits_1_with_a_diff_line_for_each_difference(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        drifted = SNAPSHOT_JSON.replace('"workers": ""', '"workers": "4"')

        code = self._main(monkeypatch, tmp_path, _fake_fetch(MATCHING_RELEASE), drifted)

        assert code == 1
        assert capsys.readouterr().out.splitlines() == [
            'The inputs of owner/action at its latest release (v1.4.0) differ from the snapshot (v1.3.0). '
            'Update the docs that use the action, then the snapshot:',
            "DIFF: input `workers` default: the snapshot has '4', the release has ''",
        ]

    @pytest.mark.parametrize(
        'error',
        [
            urllib.error.URLError('unreachable'),
            urllib.error.HTTPError('https://api', 404, 'Not Found', email.message.Message(), None),
            OSError('reset'),
            RuntimeError('surprise'),
        ],
    )
    def it_exits_2_when_github_cannot_be_queried(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str], error: Exception
    ) -> None:
        def explode(_path: str) -> object:
            raise error

        code = self._main(monkeypatch, tmp_path, explode)

        assert code == 2
        assert 'could not check' in capsys.readouterr().err

    def it_exits_2_when_the_release_action_yml_is_not_yaml(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        answers = {RELEASE_PATH: {'tag_name': 'v1.4.0'}, _contents_path('v1.4.0'): _encoded('inputs: [')}

        code = self._main(monkeypatch, tmp_path, _fake_fetch(answers))

        assert code == 2
        assert 'could not check the action snapshot: action.yml is not valid YAML' in capsys.readouterr().err

    def it_exits_2_when_the_snapshot_is_malformed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        code = self._main(monkeypatch, tmp_path, _fake_fetch(MATCHING_RELEASE), '{}')

        assert code == 2
        assert 'the snapshot needs an "action" and a "tag" string' in capsys.readouterr().err

    def it_exits_2_when_the_snapshot_file_is_missing(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        monkeypatch.setenv('GITHUB_TOKEN', 'token')

        assert checker.main([str(tmp_path / 'missing.json')]) == 2

    def it_exits_2_when_the_snapshot_file_is_not_utf_8(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        snapshot_path = tmp_path / 'snapshot.json'
        snapshot_path.write_bytes(b'\xff\xfe{}')
        monkeypatch.setenv('GITHUB_TOKEN', 'token')

        code = checker.main([str(snapshot_path)])

        assert code == 2
        assert 'cannot read the snapshot' in capsys.readouterr().err

    def it_exits_2_without_a_github_token(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        snapshot_path = tmp_path / 'snapshot.json'
        snapshot_path.write_text(SNAPSHOT_JSON, encoding='utf-8')
        monkeypatch.delenv('GITHUB_TOKEN', raising=False)

        code = checker.main([str(snapshot_path)])

        assert code == 2
        assert 'GITHUB_TOKEN is not set' in capsys.readouterr().err
