"""Run ``pytest_gremlins.api.run`` in a child interpreter on a small project and read back what it returned."""

from __future__ import annotations

from dataclasses import (
    dataclass,
    field,
)
import json
import sys
from textwrap import dedent
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pytest

CALC = """
def add(a, b):
    return a + b


def is_adult(age):
    return age >= 18
"""

TESTS = """
from calc import add, is_adult


def test_add():
    assert add(2, 3) == 5


def test_is_adult():
    assert is_adult(20)
    assert not is_adult(5)
"""

ARGS = ('--gremlin-targets=calc.py', '--gremlin-operators=arithmetic,comparison', '-p', 'no:cacheprovider')

RESULT_PREFIX = 'API-RESULT:'

_TEMPLATE = """
import json
import sys

from pytest_gremlins import api

{plan_source}

try:
    result = api.run({args!r}, plan=plan, cache_namespace={namespace!r})
except api.ApiError as error:
    print('{prefix}' + json.dumps({{'error': type(error).__name__, 'message': str(error)}}))
    sys.exit(0)

print('{prefix}' + json.dumps({{
    'exit_code': result.exit_code,
    'inventory': None if result.inventory is None else {{
        'gremlin_ids': [gremlin.gremlin_id for gremlin in result.inventory.gremlins],
        'skipped_files': [[skipped.path, skipped.reason] for skipped in result.inventory.skipped_files],
        'test_ids': list(result.inventory.test_ids),
    }},
    'outcomes': [
        {{
            'gremlin_id': outcome.gremlin_id,
            'verdict': outcome.verdict,
            'killing_test': outcome.killing_test,
            'tests': list(outcome.tests),
        }}
        for outcome in result.outcomes
    ],
}}))
"""

NO_PLAN = 'plan = None'


@dataclass(frozen=True)
class Outcome:
    gremlin_id: str
    verdict: str
    killing_test: str | None
    tests: tuple[str, ...]


@dataclass(frozen=True)
class Reply:
    """What the child driver printed: the ``RunResult`` fields, or the ``ApiError`` it caught."""

    exit_code: int = 0
    gremlin_ids: tuple[str, ...] = ()
    skipped_files: tuple[tuple[str, str], ...] = ()
    test_ids: tuple[str, ...] = ()
    outcomes: tuple[Outcome, ...] = ()
    error: str = ''
    message: str = ''
    output: str = ''
    outcome_ids: tuple[str, ...] = field(init=False, default=())

    def __post_init__(self) -> None:
        object.__setattr__(self, 'outcome_ids', tuple(outcome.gremlin_id for outcome in self.outcomes))

    def verdicts(self) -> dict[str, str]:
        return {outcome.gremlin_id: outcome.verdict for outcome in self.outcomes}


def run_api(
    pytester: pytest.Pytester,
    plan_source: str = NO_PLAN,
    *,
    namespace: str = '',
    extra_args: tuple[str, ...] = (),
) -> Reply:
    """Write the sample project and, beside it, a driver around ``plan_source``, run it, and return the driver's JSON.

    ``plan_source`` defines ``plan(inventory)`` (or ``plan = None``) in the child. The reply is either the
    ``RunResult`` fields or ``{'error': <class name>, 'message': ...}`` when ``api.run`` raised an ``ApiError``.
    """
    pytester.makepyfile(calc=CALC, test_calc=TESTS)
    driver = _TEMPLATE.format(
        plan_source=dedent(plan_source),
        args=[*ARGS, *extra_args],
        namespace=namespace,
        prefix=RESULT_PREFIX,
    )
    # Outside the project: the cache key hashes helper modules under the rootdir, so a driver that changes between
    # two runs would make the second run miss for a reason the test is not about.
    driver_path = pytester.path.parent / 'driver.py'
    driver_path.write_text(driver, encoding='utf-8')
    completed = pytester.run(sys.executable, str(driver_path))
    reply = [line for line in completed.outlines if line.startswith(RESULT_PREFIX)]
    assert len(reply) == 1, '\n'.join([*completed.outlines, *completed.errlines])
    output = '\n'.join(completed.outlines)
    parsed = json.loads(reply[0].removeprefix(RESULT_PREFIX))
    if 'error' in parsed:
        return Reply(error=parsed['error'], message=parsed['message'], output=output)
    inventory = parsed['inventory']
    return Reply(
        exit_code=parsed['exit_code'],
        output=output,
        gremlin_ids=tuple(inventory['gremlin_ids']) if inventory else (),
        skipped_files=tuple((path, reason) for path, reason in inventory['skipped_files']) if inventory else (),
        test_ids=tuple(inventory['test_ids']) if inventory else (),
        outcomes=tuple(
            Outcome(item['gremlin_id'], item['verdict'], item['killing_test'], tuple(item['tests']))
            for item in parsed['outcomes']
        ),
    )
