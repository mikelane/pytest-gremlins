"""Killer hints (#1109 spike, experiment 7): the test that last zapped each gremlin, kept across edits."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pytest_gremlins.parallel.exit_codes import (
    COLLECTION_KILLING_TEST,
    UNKNOWN_KILLING_TEST,
)
from pytest_gremlins.parallel.killer_hints import (
    load_killers,
    named_killer,
    save_killers,
)

IDENTITIES = {'g001': 'id-a', 'g002': 'id-b', 'g003': 'id-c'}


@pytest.mark.medium
class DescribeKillerHints:
    def it_reads_back_the_killer_of_each_gremlin_zapped_by_a_named_test(self, tmp_path: Path) -> None:
        path = tmp_path / 'killer_hints.json'

        save_killers(path, {}, IDENTITIES, {'g001': 't.py::k1', 'g002': 't.py::k2'})

        assert load_killers(path) == {'id-a': 't.py::k1', 'id-b': 't.py::k2'}

    def it_forgets_the_killer_of_a_gremlin_that_ran_and_was_not_zapped_by_a_named_test(self, tmp_path: Path) -> None:
        path = tmp_path / 'killer_hints.json'

        save_killers(path, {'id-a': 't.py::k1', 'id-b': 't.py::k2'}, IDENTITIES, {'g001': None})

        assert load_killers(path) == {'id-b': 't.py::k2'}

    def it_keeps_the_killer_of_a_gremlin_that_did_not_run(self, tmp_path: Path) -> None:
        path = tmp_path / 'killer_hints.json'

        save_killers(path, {'id-c': 't.py::k3'}, IDENTITIES, {'g001': 't.py::k1'})

        assert load_killers(path) == {'id-a': 't.py::k1', 'id-c': 't.py::k3'}

    def it_drops_the_killers_of_gremlins_that_no_longer_exist(self, tmp_path: Path) -> None:
        path = tmp_path / 'killer_hints.json'

        save_killers(path, {'id-gone': 't.py::k9'}, IDENTITIES, {})

        assert load_killers(path) == {}

    @pytest.mark.parametrize(
        'content',
        [
            pytest.param('not json', id='not json'),
            pytest.param(json.dumps({'version': 99, 'killers': {'id-a': 't.py::k1'}}), id='other version'),
            pytest.param(json.dumps({'version': 1, 'killers': ['t.py::k1']}), id='killers not a mapping'),
            pytest.param(json.dumps({'version': 1, 'killers': {'id-a': 7}}), id='killer not text'),
        ],
    )
    def it_reads_an_untrusted_file_as_no_killers(self, tmp_path: Path, content: str) -> None:
        path = tmp_path / 'killer_hints.json'
        path.write_text(content, encoding='utf-8')

        assert load_killers(path) == {}

    def it_reads_a_missing_file_as_no_killers(self, tmp_path: Path) -> None:
        assert load_killers(tmp_path / 'killer_hints.json') == {}


@pytest.mark.small
class DescribeNamedKiller:
    @pytest.mark.parametrize(
        ('status', 'killing_test', 'expected'),
        [
            pytest.param('zapped', 't.py::k', 't.py::k', id='zapped by a named test'),
            pytest.param('zapped', COLLECTION_KILLING_TEST, None, id='collection kill'),
            pytest.param('zapped', UNKNOWN_KILLING_TEST, None, id='unknown killer'),
            pytest.param('zapped', None, None, id='no killer'),
            pytest.param('timeout', 't.py::k', None, id='timeout'),
            pytest.param('survived', None, None, id='survivor'),
        ],
    )
    def it_names_only_a_test_that_zapped_the_gremlin(
        self, status: str, killing_test: str | None, expected: str | None
    ) -> None:
        assert named_killer(status, killing_test) == expected
