"""Duration hints: gremlins that were slow last time are submitted first; hints never touch a verdict."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.parallel.duration_hints import (
    gremlin_identities,
    load_hints,
    order_by_hints,
    save_hints,
)

if TYPE_CHECKING:
    from collections.abc import Sequence
    from pathlib import Path


def _gremlin(gremlin_id: str, line_number: int = 1, file_path: str = 'src/sample.py') -> Gremlin:
    return Gremlin(
        gremlin_id=gremlin_id,
        file_path=file_path,
        line_number=line_number,
        original_node=ast.parse('a + b', mode='eval').body,
        mutated_node=ast.parse('a - b', mode='eval').body,
        operator_name='arithmetic',
        description='+ to -',
    )


def _ids(gremlins: Sequence[Gremlin]) -> list[str]:
    return [gremlin.gremlin_id for gremlin in gremlins]


@pytest.mark.small
class DescribeOrderByHints:
    def it_puts_the_gremlin_that_was_slowest_last_time_first(self) -> None:
        gremlins = [_gremlin('g1'), _gremlin('g2'), _gremlin('g3')]
        identities = {'g1': 'a', 'g2': 'b', 'g3': 'c'}

        ordered = order_by_hints(gremlins, identities, {'a': 0.3, 'b': 10.2, 'c': 0.4})

        assert _ids(ordered) == ['g2', 'g3', 'g1']

    def it_keeps_todays_order_without_hints(self) -> None:
        gremlins = [_gremlin('g3'), _gremlin('g1'), _gremlin('g2')]

        assert _ids(order_by_hints(gremlins, {'g1': 'a', 'g2': 'b', 'g3': 'c'}, {})) == ['g3', 'g1', 'g2']

    def it_places_a_gremlin_without_a_hint_between_the_slow_and_the_fast_ones(self) -> None:
        gremlins = [_gremlin('fast'), _gremlin('new'), _gremlin('slow'), _gremlin('medium')]
        identities = {'fast': 'f', 'new': 'n', 'slow': 's', 'medium': 'm'}

        ordered = order_by_hints(gremlins, identities, {'f': 0.1, 's': 10.0, 'm': 0.5})

        assert _ids(ordered) == ['slow', 'new', 'medium', 'fast']

    def it_keeps_todays_order_among_equal_hints(self) -> None:
        gremlins = [_gremlin('g2'), _gremlin('g1'), _gremlin('g3')]
        identities = {'g1': 'a', 'g2': 'b', 'g3': 'c'}

        assert _ids(order_by_hints(gremlins, identities, {'a': 1.0, 'b': 1.0, 'c': 1.0})) == ['g2', 'g1', 'g3']


@pytest.mark.medium
class DescribeGremlinIdentities:
    def it_gives_a_gremlin_the_same_identity_after_an_edit_shifts_ids_and_lines(self, tmp_path: Path) -> None:
        source = tmp_path / 'sample.py'
        source.write_text('def add(a, b):\n    return a + b\n')
        before = gremlin_identities([_gremlin('sample_g001', 2, str(source))])
        source.write_text('def sub(a, b):\n    return a - b\n\n\ndef add(a, b):\n    return a + b\n')

        after = gremlin_identities([_gremlin('sample_g001', 2, str(source)), _gremlin('sample_g002', 6, str(source))])

        assert after['sample_g002'] == before['sample_g001']

    def it_tells_apart_gremlins_that_share_a_line_operator_and_description(self, tmp_path: Path) -> None:
        source = tmp_path / 'sample.py'
        source.write_text('x = a + b + c\n')

        identities = gremlin_identities([_gremlin('g1', 1, str(source)), _gremlin('g2', 1, str(source))])

        assert identities['g1'] != identities['g2']

    def it_does_not_fail_when_the_source_file_is_gone(self, tmp_path: Path) -> None:
        identities = gremlin_identities([_gremlin('g1', 3, str(tmp_path / 'missing.py'))])

        assert list(identities) == ['g1']


@pytest.mark.medium
class DescribeTheHintStore:
    def it_reads_back_what_it_saved(self, tmp_path: Path) -> None:
        path = tmp_path / 'cache' / 'hints.json'

        save_hints(path, {}, {'g1': 'a', 'g2': 'b'}, {'g1': 10.2, 'g2': 0.3})

        assert load_hints(path) == {'a': 10.2, 'b': 0.3}

    def it_keeps_the_hint_of_a_gremlin_that_did_not_run_and_drops_one_that_is_gone(self, tmp_path: Path) -> None:
        path = tmp_path / 'hints.json'

        save_hints(path, {'a': 5.0, 'gone': 9.0, 'b': 1.0}, {'g1': 'a', 'g2': 'b'}, {'g2': 2.0})

        assert load_hints(path) == {'a': 5.0, 'b': 2.0}

    def it_reads_a_missing_store_as_no_hints(self, tmp_path: Path) -> None:
        assert load_hints(tmp_path / 'absent.json') == {}

    @pytest.mark.parametrize(
        'content',
        [
            '{not json',
            '[]',
            '{"version": 99, "durations": {"a": 1.0}}',
            '{"version": 1, "durations": []}',
        ],
    )
    def it_reads_a_corrupt_store_as_no_hints(self, tmp_path: Path, content: str) -> None:
        path = tmp_path / 'hints.json'
        path.write_text(content)

        assert load_hints(path) == {}

    def it_skips_entries_that_are_not_durations(self, tmp_path: Path) -> None:
        path = tmp_path / 'hints.json'
        path.write_text('{"version": 1, "durations": {"a": 1.5, "b": "slow", "c": -1, "d": true, "e": NaN}}')

        assert load_hints(path) == {'a': 1.5}

    def it_reads_undecodable_bytes_as_no_hints(self, tmp_path: Path) -> None:
        path = tmp_path / 'hints.json'
        path.write_bytes(b'\xff\xfe\x00garbage')

        assert load_hints(path) == {}

    def it_saves_nothing_and_raises_nothing_when_the_store_cannot_be_written(self, tmp_path: Path) -> None:
        blocker = tmp_path / 'not-a-directory'
        blocker.write_text('')

        save_hints(blocker / 'hints.json', {}, {'g1': 'a'}, {'g1': 1.0})

        assert blocker.read_text() == ''
