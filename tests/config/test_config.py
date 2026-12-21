"""Unit tests for the operator-name check in ``pytest_gremlins.config`` (#1247)."""

from __future__ import annotations

import pytest

from pytest_gremlins.config import _check_operator_names


@pytest.mark.small
class DescribeUnknownOperatorMessage:
    def it_names_every_place_a_custom_operator_can_be_registered(self) -> None:
        with pytest.raises(ValueError, match=r"unknown operator 'nope'") as raised:
            _check_operator_names(['nope'], '--gremlin-operators')

        message = str(raised.value)
        assert 'root conftest.py' in message
        assert 'directory named on the command line or in testpaths' in message
        assert 'entry point' in message

    def it_still_lists_the_valid_operators_before_the_hint(self) -> None:
        with pytest.raises(ValueError, match=r'Valid operators: .*comparison.*\. A custom operator'):
            _check_operator_names(['nope'])
