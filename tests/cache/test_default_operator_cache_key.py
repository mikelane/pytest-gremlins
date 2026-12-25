"""The default built-in sequence keeps its key format: no operator part; only the marker moved to rf23."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.cache.incremental import (
    _DEFAULT_OPERATOR_IDENTITIES,
    IncrementalCache,
)
from pytest_gremlins.cache.store import ResultStore
from pytest_gremlins.instrumentation.transformer import (
    get_default_registry,
    gremlin_file_prefix,
)
from pytest_gremlins.operators.comparison import ComparisonOperator

from .cached_entries import partial_entry

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_gremlins.operators.protocol import GremlinOperator

TEST_HASHES = {'tests/test_x.py::test_a': 'hash_a'}
# Fixed SHA-256 digests of the public synthetic test mapping and the fingerprint
# 'cache-version=1|interpreter=cpython-3.13.1-final.0-gil-darwin-arm64' (the pinned interpreter).
DEFAULT_SEQUENCE_KEY = (
    'g001:src_hash:'
    '0bba2ec2ece7ff84ddcaf45ee587240f8bfb569f101ff8f671884f83c10c807d'  # pragma: allowlist secret
    ':opt=0:reruns=0x0.0:rr=:v='
    '0f3ebc1789bd0c0f3636d189d019b61c347730018bd837cd4cd9eb2485e6fc0a'  # pragma: allowlist secret
    ':rf23'
)


@pytest.fixture(autouse=True)
def no_operator_entry_points(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin supplier metadata so installed third-party plugins cannot change the expected key."""
    monkeypatch.setattr('pytest_gremlins.cache.versions.entry_points', lambda **_kwargs: ())


@pytest.mark.medium
class DescribeDefaultOperatorCacheKey:
    @pytest.mark.parametrize(
        ('pytester_loaded', 'expected'),
        [
            (False, DEFAULT_SEQUENCE_KEY),
            (True, DEFAULT_SEQUENCE_KEY.replace(':rf23', ':pytester-615:rf23')),
        ],
        ids=['without-pytester', 'with-pytester'],
    )
    def it_keeps_the_key_format_without_an_operator_part_and_reads_its_verdict(
        self, tmp_path: Path, pytester_loaded: bool, expected: str
    ) -> None:
        operators = get_default_registry().get_all()
        assert [operator.name for operator in operators] == [
            'comparison',
            'arithmetic',
            'boolean',
            'boundary',
            'return',
        ]
        cache_dir = tmp_path / '.gremlins_cache'
        with ResultStore(cache_dir / 'results.db') as store:
            store.put(expected, partial_entry(status='zapped'))

        with IncrementalCache(cache_dir, iter(operators), pytester_loaded=lambda: pytester_loaded) as cache:
            assert cache._build_cache_key('g001', 'src_hash', TEST_HASHES) == expected
            assert cache.get_cached_result('g001', 'src_hash', TEST_HASHES) == partial_entry(status='zapped')
            cache.cache_result('g002', 'src_hash', TEST_HASHES, partial_entry(status='survived'))

        with ResultStore(cache_dir / 'results.db') as store:
            assert store.get(expected.replace('g001:', 'g002:', 1)) == {'status': 'survived', '_mutant_timeout': None}

    def it_separates_a_reordered_sequence_from_the_default(self, tmp_path: Path) -> None:
        operators = get_default_registry().get_all()
        cache_dir = tmp_path / '.gremlins_cache'
        with ResultStore(cache_dir / 'results.db') as store:
            store.put(DEFAULT_SEQUENCE_KEY, partial_entry(status='zapped'))

        with IncrementalCache(cache_dir, reversed(operators)) as cache:
            key = cache._build_cache_key('g001', 'src_hash', TEST_HASHES)
            assert cache.get_cached_result('g001', 'src_hash', TEST_HASHES) is None
            cache.cache_result('g001', 'src_hash', TEST_HASHES, partial_entry(status='survived'))

        assert key != DEFAULT_SEQUENCE_KEY
        assert ':ops=' in key

        with IncrementalCache(cache_dir, reversed(operators)) as cache:
            assert cache.get_cached_result('g001', 'src_hash', TEST_HASHES) == partial_entry(status='survived')

    def it_uses_a_separate_key_while_a_constructor_fails_and_the_default_key_after_it_recovers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        registry = get_default_registry()

        def raise_import_error(_self: ComparisonOperator) -> None:
            raise ImportError('optional dependency unavailable')

        with monkeypatch.context() as patch:
            patch.setattr(ComparisonOperator, '__init__', raise_import_error)
            with pytest.warns(UserWarning, match='comparison.*ImportError'):
                instantiable_operators = registry.get_all()
            with IncrementalCache(tmp_path / '.gremlins_cache', instantiable_operators) as cache:
                key = cache._build_cache_key('g001', 'src_hash', TEST_HASHES)
            assert key != DEFAULT_SEQUENCE_KEY
            assert ':ops=' in key

        with IncrementalCache(tmp_path / '.gremlins_cache', registry.get_all()) as cache:
            assert cache._build_cache_key('g001', 'src_hash', TEST_HASHES) == DEFAULT_SEQUENCE_KEY

    def it_separates_an_empty_sequence_from_the_default(self, tmp_path: Path) -> None:
        with IncrementalCache(tmp_path / '.gremlins_cache', ()) as cache:
            key = cache._build_cache_key('g001', 'src_hash', TEST_HASHES)

        assert key != DEFAULT_SEQUENCE_KEY
        assert ':ops=' in key


@pytest.mark.small
class DescribeDefaultOperatorIdentities:
    def it_matches_the_default_registry_in_order(self) -> None:
        registry_identities = tuple(
            (type(operator).__module__, type(operator).__qualname__, operator.name)
            for operator in get_default_registry().get_all()
        )

        assert registry_identities == _DEFAULT_OPERATOR_IDENTITIES

    def it_lists_the_module_qualname_and_name_of_each_default_operator(self) -> None:
        expected = (
            ('pytest_gremlins.operators.comparison', 'ComparisonOperator', 'comparison'),
            ('pytest_gremlins.operators.arithmetic', 'ArithmeticOperator', 'arithmetic'),
            ('pytest_gremlins.operators.boolean', 'BooleanOperator', 'boolean'),
            ('pytest_gremlins.operators.boundary', 'BoundaryOperator', 'boundary'),
            ('pytest_gremlins.operators.return_value', 'ReturnOperator', 'return'),
        )

        assert expected == _DEFAULT_OPERATOR_IDENTITIES


@pytest.mark.medium
class DescribePruningOperatorSequenceKeys:
    @pytest.mark.parametrize('pytester_loaded', [False, True])
    @pytest.mark.parametrize('xdist_loaded', [False, True])
    @pytest.mark.parametrize(
        'indices',
        [(4, 3, 2, 1, 0), (1, 2, 3, 4), (0, 1, 2, 3, 4, 0), ()],
        ids=['reordered', 'subset', 'duplicated', 'empty'],
    )
    def it_preserves_separate_current_verdicts_after_pruning(
        self, tmp_path: Path, indices: tuple[int, ...], pytester_loaded: bool, xdist_loaded: bool
    ) -> None:
        operators = get_default_registry().get_all()
        selected = tuple(operators[index] for index in indices)
        cache_dir = tmp_path / '.gremlins_cache'
        prefix = gremlin_file_prefix('src/example.py')
        gremlin_id = f'{prefix}_g001'
        other_id = f'{gremlin_file_prefix("src/other.py")}_g001'

        def open_cache(active: tuple[GremlinOperator, ...] | list[GremlinOperator]) -> IncrementalCache:
            return IncrementalCache(
                cache_dir,
                iter(active),
                pytester_loaded=lambda: pytester_loaded,
                xdist_loader_loaded=lambda: xdist_loaded,
            )

        def store_verdicts(active: tuple[GremlinOperator, ...] | list[GremlinOperator], status: str) -> None:
            with open_cache(active) as cache:
                cache.cache_result(gremlin_id, 'old', TEST_HASHES, partial_entry(status=status))
                cache.cache_result(gremlin_id, 'current', TEST_HASHES, partial_entry(status=status))
                cache.cache_result(other_id, 'old', TEST_HASHES, partial_entry(status=status))

        def assert_pruned_but_current_kept(
            active: tuple[GremlinOperator, ...] | list[GremlinOperator], status: str
        ) -> None:
            with open_cache(active) as cache:
                assert cache.get_cached_result(gremlin_id, 'old', TEST_HASHES) is None
                assert cache.get_cached_result(gremlin_id, 'current', TEST_HASHES) == partial_entry(status=status)
                assert cache.get_cached_result(other_id, 'old', TEST_HASHES) == partial_entry(status=status)

        store_verdicts(operators, 'zapped')
        store_verdicts(selected, 'survived')
        with IncrementalCache(cache_dir, operators) as cache:
            cache.prune_stale_sources({prefix: {'current'}})
        assert_pruned_but_current_kept(operators, 'zapped')
        assert_pruned_but_current_kept(selected, 'survived')

    @pytest.mark.parametrize('pytester_loaded', [False, True])
    @pytest.mark.parametrize('xdist_loaded', [False, True])
    def it_retains_the_skipped_sequence_verdict_when_the_constructor_recovers(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pytester_loaded: bool, xdist_loaded: bool
    ) -> None:
        registry = get_default_registry()
        cache_dir = tmp_path / '.gremlins_cache'
        prefix = gremlin_file_prefix('src/example.py')
        gremlin_id = f'{prefix}_g001'

        def raise_import_error(_self: ComparisonOperator) -> None:
            raise ImportError('optional dependency unavailable')

        with monkeypatch.context() as patch:
            patch.setattr(ComparisonOperator, '__init__', raise_import_error)
            with pytest.warns(UserWarning, match='comparison.*ImportError'):
                instantiable_operators = registry.get_all()
            with IncrementalCache(
                cache_dir,
                instantiable_operators,
                pytester_loaded=lambda: pytester_loaded,
                xdist_loader_loaded=lambda: xdist_loaded,
            ) as cache:
                cache.cache_result(gremlin_id, 'old', TEST_HASHES, partial_entry(status='survived'))
                cache.cache_result(gremlin_id, 'current', TEST_HASHES, partial_entry(status='survived'))

        with IncrementalCache(
            cache_dir,
            registry.get_all(),
            pytester_loaded=lambda: pytester_loaded,
            xdist_loader_loaded=lambda: xdist_loaded,
        ) as cache:
            cache.prune_stale_sources({prefix: {'current'}})
            assert cache.get_cached_result(gremlin_id, 'current', TEST_HASHES) is None
            cache.cache_result(gremlin_id, 'current', TEST_HASHES, partial_entry(status='zapped'))
        with IncrementalCache(
            cache_dir,
            instantiable_operators,
            pytester_loaded=lambda: pytester_loaded,
            xdist_loader_loaded=lambda: xdist_loaded,
        ) as cache:
            assert cache.get_cached_result(gremlin_id, 'old', TEST_HASHES) is None
            assert cache.get_cached_result(gremlin_id, 'current', TEST_HASHES) == partial_entry(status='survived')
