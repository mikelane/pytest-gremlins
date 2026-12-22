"""``api.run`` drives a mutation run in-process and reports what happened to each gremlin."""

from __future__ import annotations

import pytest

from tests.api._driver import run_api


@pytest.mark.medium
class DescribeRunWithoutAPlan:
    def it_reports_a_verdict_for_every_gremlin_the_inventory_lists(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        reply = run_api(pytester_with_markers)

        assert reply.gremlin_ids
        assert reply.outcome_ids == reply.gremlin_ids
        assert set(reply.verdicts().values()) <= {'zapped', 'survived'}
