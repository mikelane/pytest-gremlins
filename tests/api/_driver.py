"""Run ``pytest_gremlins.api.run`` in a child interpreter on a small project and read back what it returned."""

from __future__ import annotations

from dataclasses import (
    dataclass,
)
import json
import sys
from textwrap import dedent
from typing import (
    TYPE_CHECKING,
    cast,
)

if TYPE_CHECKING:
    import pytest


def unvalidated_reason(value: object) -> str:
    """Return ``value`` typed as a reason, to hand ``api.Reject`` a deliberately invalid one."""
    # cast: deliberately invalid input, to test that the validation rejects it
    return cast('str', value)


ALL_REPORT_FORMATS = '--gremlin-report=html,json,stryker,sonarqube'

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

from pytest_gremlins import api

{plan_source}

{review_source}


def main():
    try:
        result = api.run(
            {args!r}, plan=plan, review=review, review_batch_size={review_batch_size!r}, cache_namespace={namespace!r}
        )
    except Exception as error:
        print('{prefix}' + json.dumps({{'error': type(error).__name__, 'message': str(error)}}))
        return
    print('{prefix}' + json.dumps({{
        'exit_code': result.exit_code,
        'inventory': None if result.inventory is None else {{
            'gremlin_ids': [gremlin.gremlin_id for gremlin in result.inventory.gremlins],
            'skipped_files': [[skipped.path, skipped.reason] for skipped in result.inventory.skipped_files],
            'tests': list(result.inventory.tests),
        }},
        'outcomes': [
            {{
                'gremlin_id': outcome.gremlin_id,
                'verdict': outcome.verdict,
                'killing_test': outcome.killing_test,
                'tests': list(outcome.tests),
                'failure': None if outcome.failure is None else [outcome.failure.test, outcome.failure.phase],
            }}
            for outcome in result.outcomes
        ],
    }}))


{invocation}
"""

UNGUARDED_INVOCATION = 'main()'

# Worker processes started with spawn or forkserver re-import the main module; behind this guard they do not run it.
GUARDED_INVOCATION = "if __name__ == '__main__':\n    main()"

NO_PLAN = 'plan = None'

NO_REVIEW = 'review = None'

REVIEW_CALL_PREFIX = 'REVIEW-CALL:'


@dataclass(frozen=True)
class Outcome:
    gremlin_id: str
    verdict: str
    killing_test: str | None
    tests: tuple[str, ...]
    failure: tuple[str | None, str] | None = None


@dataclass(frozen=True)
class Reply:
    """What the child driver printed: the ``RunResult`` fields, or the ``ApiError`` it caught."""

    exit_code: int = 0
    gremlin_ids: tuple[str, ...] = ()
    skipped_files: tuple[tuple[str, str], ...] = ()
    tests: tuple[str, ...] = ()
    outcomes: tuple[Outcome, ...] = ()
    error: str = ''
    message: str = ''
    output: str = ''
    error_output: str = ''
    review_calls: tuple[tuple[str, ...], ...] = ()

    @property
    def outcome_ids(self) -> tuple[str, ...]:
        return tuple(outcome.gremlin_id for outcome in self.outcomes)

    def verdicts(self) -> dict[str, str]:
        return {outcome.gremlin_id: outcome.verdict for outcome in self.outcomes}


def run_api(
    pytester: pytest.Pytester,
    plan_source: str = NO_PLAN,
    *,
    namespace: str = '',
    extra_args: tuple[str, ...] = (),
    main_guard: bool = False,
    review_source: str = NO_REVIEW,
    review_batch_size: int | None = None,
) -> Reply:
    """Write the sample project and, beside it, a driver around ``plan_source``, run it, and return the driver's JSON.

    ``plan_source`` defines ``plan(inventory)`` (or ``plan = None``) in the child. The reply is either the
    ``RunResult`` fields or ``{'error': <class name>, 'message': ...}`` when ``api.run`` raised an ``ApiError``.
    With ``main_guard`` the driver calls ``api.run`` only under ``if __name__ == '__main__':``, as a script that runs
    gremlins in worker processes must.
    """
    pytester.makepyfile(calc=CALC, test_calc=TESTS)
    driver = _TEMPLATE.format(
        plan_source=dedent(plan_source),
        review_source=dedent(review_source),
        review_batch_size=review_batch_size,
        args=[*ARGS, *extra_args],
        namespace=namespace,
        prefix=RESULT_PREFIX,
        invocation=GUARDED_INVOCATION if main_guard else UNGUARDED_INVOCATION,
    )
    # Outside the project: the cache key hashes helper modules under the rootdir, so a driver that changes between
    # two runs would make the second run miss for a reason the test is not about.
    driver_path = pytester.path.parent / 'driver.py'
    driver_path.write_text(driver, encoding='utf-8')
    completed = pytester.run(sys.executable, str(driver_path))
    reply = [line for line in completed.outlines if line.startswith(RESULT_PREFIX)]
    assert len(reply) == 1, '\n'.join([*completed.outlines, *completed.errlines])
    output = '\n'.join(completed.outlines)
    error_output = '\n'.join(completed.errlines)
    review_calls = tuple(
        tuple(line.removeprefix(REVIEW_CALL_PREFIX).split(','))
        for line in completed.outlines
        if line.startswith(REVIEW_CALL_PREFIX)
    )
    parsed = json.loads(reply[0].removeprefix(RESULT_PREFIX))
    if 'error' in parsed:
        return Reply(
            error=parsed['error'],
            message=parsed['message'],
            output=output,
            error_output=error_output,
            review_calls=review_calls,
        )
    inventory = parsed['inventory']
    return Reply(
        exit_code=parsed['exit_code'],
        output=output,
        error_output=error_output,
        review_calls=review_calls,
        gremlin_ids=tuple(inventory['gremlin_ids']) if inventory else (),
        skipped_files=tuple((path, reason) for path, reason in inventory['skipped_files']) if inventory else (),
        tests=tuple(inventory['tests']) if inventory else (),
        outcomes=tuple(
            Outcome(
                item['gremlin_id'],
                item['verdict'],
                item['killing_test'],
                tuple(item['tests']),
                None if item['failure'] is None else (item['failure'][0], item['failure'][1]),
            )
            for item in parsed['outcomes']
        ),
    )
