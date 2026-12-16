"""The reporting factory fixture parameters are typed through their Protocols (issue #1158).

``tests/reporting/fixture_types.py`` exists so a misspelled keyword at a call site fails the type check. A parameter
annotated ``Callable[..., GremlinResult]`` accepts any keyword, so it bypasses that check.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

REPORTING_TESTS = Path(__file__).resolve().parents[1] / 'reporting'
PROTOCOL_BY_FIXTURE = {
    'make_result': 'MakeResult',
    'make_gremlin': 'MakeGremlin',
    'failing_history_write': 'FailHistoryWrite',
}


def _mistyped_factory_parameters(directory: Path) -> list[str]:
    sites: list[str] = []
    for path in sorted(directory.rglob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        sites.extend(
            f'{path.name}:{node.lineno} {node.arg}: {ast.unparse(node.annotation)}'
            for node in ast.walk(tree)
            if isinstance(node, ast.arg)
            and node.arg in PROTOCOL_BY_FIXTURE
            and node.annotation is not None
            and ast.unparse(node.annotation) != PROTOCOL_BY_FIXTURE[node.arg]
        )
    return sites


@pytest.mark.medium
class DescribeReportingFactoryFixtureAnnotations:
    def it_types_every_factory_fixture_parameter_with_its_protocol(self) -> None:
        sites = _mistyped_factory_parameters(REPORTING_TESTS)

        assert sites == [], f'{len(sites)} factory fixture parameters bypass fixture_types.py:\n' + '\n'.join(sites)
