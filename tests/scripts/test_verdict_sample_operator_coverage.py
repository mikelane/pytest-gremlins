"""The verdict sample must give every built-in operator family at least one gremlin (#1213).

The release verdict-parity gate and the per-PR verdict check only see what the sample project exercises. A new
operator family that mutates nothing in it would change verdicts with nothing to compare, so adding a family
without extending the sample fails here.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pytest_gremlins.instrumentation.transformer import transform_source
from pytest_gremlins.operators.defaults import DEFAULT_OPERATORS

SAMPLE_SOURCE = Path(__file__).resolve().parents[1] / 'fixtures' / 'verdict_sample' / 'sample.py'


def _operator_families_with_a_gremlin(source: str) -> set[str]:
    gremlins, _ = transform_source(source, 'sample.py')
    return {gremlin.operator_name for gremlin in gremlins}


@pytest.mark.small
class DescribeOperatorRegistry:
    def it_has_families_for_the_sample_to_cover(self) -> None:
        assert len(DEFAULT_OPERATORS) > 0


@pytest.mark.medium
class DescribeVerdictSample:
    @pytest.mark.parametrize('family', [name for _, name in DEFAULT_OPERATORS])
    def it_gives_every_operator_family_a_gremlin(self, family: str) -> None:
        families = _operator_families_with_a_gremlin(SAMPLE_SOURCE.read_text(encoding='utf-8'))

        assert family in families, (
            f'the sample in {SAMPLE_SOURCE.parent} has nothing for the {family!r} operator to mutate'
        )


@pytest.mark.small
class DescribeOperatorFamiliesWithAGremlin:
    def it_leaves_out_a_family_the_source_gives_nothing_to_mutate(self) -> None:
        families = _operator_families_with_a_gremlin('def is_adult(age):\n    return age >= 18\n')

        assert 'arithmetic' not in families
        assert 'comparison' in families
