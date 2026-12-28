"""The explainer when an API plan named every gremlin's tests, so no coverage pre-scan ran."""

from __future__ import annotations

import ast
from contextlib import redirect_stdout
import io

import pytest

from pytest_gremlins.instrumentation.gremlin import Gremlin
from pytest_gremlins.plugin import (
    GremlinSession,
    _emit_selection_explainer,
)

PLANNED_TEST = 'tests/test_target.py::test_zero_case'


@pytest.fixture
def sample_gremlin() -> Gremlin:
    return Gremlin(
        gremlin_id='g001',
        file_path='src/auth.py',
        line_number=42,
        original_node=ast.parse('age >= 18', mode='eval').body,
        mutated_node=ast.parse('age > 18', mode='eval').body,
        operator_name='comparison',
        description='>= to >',
    )


def _explain(gremlin: Gremlin) -> tuple[str, GremlinSession]:
    session = GremlinSession(
        enabled=True,
        gremlins=[gremlin],
        test_node_ids={PLANNED_TEST: PLANNED_TEST},
        explicit_selections={gremlin.gremlin_id: (PLANNED_TEST,)},
        skip_coverage_prescan=True,
        explain_gremlin_id=gremlin.gremlin_id,
    )
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        _emit_selection_explainer(session)
    return buffer.getvalue(), session


@pytest.mark.small
class DescribeExplainerWithoutPrescan:
    def it_says_the_covering_set_is_unknown(self, sample_gremlin: Gremlin) -> None:
        output, _ = _explain(sample_gremlin)

        assert 'Covering set: unknown' in output

    def it_lists_the_tests_the_plan_named(self, sample_gremlin: Gremlin) -> None:
        output, _ = _explain(sample_gremlin)

        assert f'{PLANNED_TEST!r}' in output

    def it_disables_the_session_after_explaining(self, sample_gremlin: Gremlin) -> None:
        _, session = _explain(sample_gremlin)

        assert session.enabled is False
