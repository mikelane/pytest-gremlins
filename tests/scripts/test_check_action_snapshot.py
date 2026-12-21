"""Tests for scripts/check_action_snapshot.py -- the weekly check of the action snapshot against its latest release.

The GitHub API is replaced by a fake ``fetch`` that serves canned JSON, so no test touches the network.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f'{name}.py')
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(SCRIPTS))
try:
    _load('check_ci_passed')
    _load('check_action_cookbook')
    checker = _load('check_action_snapshot')
finally:
    sys.path.remove(str(SCRIPTS))


@pytest.mark.small
class DescribeCompareInputs:
    def it_reports_nothing_when_names_and_defaults_match(self) -> None:
        assert checker.compare_inputs({'parallel': 'true'}, {'parallel': 'true'}) == []

    def it_names_an_input_the_release_added(self) -> None:
        differences = checker.compare_inputs({'parallel': 'true'}, {'parallel': 'true', 'shard': ''})

        assert differences == ['input `shard` is in the release but not in the snapshot']

    def it_names_an_input_the_release_removed(self) -> None:
        differences = checker.compare_inputs({'parallel': 'true', 'workers': ''}, {'parallel': 'true'})

        assert differences == ['input `workers` is in the snapshot but not in the release']

    def it_names_an_input_whose_default_changed(self) -> None:
        differences = checker.compare_inputs({'parallel': 'true'}, {'parallel': 'false'})

        assert differences == ["input `parallel` default: the snapshot has 'true', the release has 'false'"]
