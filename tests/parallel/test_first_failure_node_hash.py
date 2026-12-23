"""The recorder keeps the collected node id even when an item's hash follows its node id.

pytest before 9.1 hashes a node by its node id (``Node.__hash__`` returns ``hash(self._nodeid)``), and
pytest-test-categories before 1.2.2 rewrites ``item._nodeid`` in ``pytest_collection_modifyitems``. An item that
is a dict key before the rewrite is then not found after it.
"""

from __future__ import annotations

from pathlib import Path
from unittest import mock

import pytest

from pytest_gremlins.parallel.first_failure import (
    FirstFailureRecorder,
    RecordedFailure,
    read_first_failure,
)


def _item_hashed_by_node_id(node_id: str):  # noqa: ANN202
    item = mock.create_autospec(pytest.Item, instance=True)
    item.configure_mock(nodeid=node_id, stash=pytest.Stash())
    type(item).__hash__ = lambda self: hash(self.nodeid)
    return item


@pytest.mark.medium
class DescribeRecorderWithNodeIdHashedItems:
    def it_records_the_collected_node_id_after_a_plugin_rewrites_the_items_node_id(self, tmp_path: Path) -> None:
        record_file = tmp_path / 'first_failure.json'
        recorder = FirstFailureRecorder(record_file)
        item = _item_hashed_by_node_id('test_x.py::test_a')
        recorder.pytest_itemcollected(item)
        item.configure_mock(nodeid='test_x.py::test_a [SMALL]')
        report = pytest.TestReport(item.nodeid, ('test_x.py', 1, 'test_a'), {}, 'failed', None, 'call')

        recorder.pytest_runtest_protocol(item)
        recorder.pytest_runtest_logreport(report)

        assert read_first_failure(record_file) == RecordedFailure('test_x.py::test_a', 'call')
