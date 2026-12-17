"""Relative path settings resolve the same way in gremlin runs as in the session (#1037).

A gremlin run is given ``-c <session config file>``, or the packaged ``no_config.ini`` when the session read none.
Pytest resolves a relative ``paths`` ini value against the directory of that file, so ``-o pythonpath=src`` from
``PYTEST_ADDOPTS`` pointed inside the installed package and no gremlin run could import the project.
"""

from __future__ import annotations

import shlex
from typing import (
    TYPE_CHECKING,
    cast,
)

import pytest

from pytest_gremlins.plugin import _path_ini_overrides
from tests.rerun_samples import (
    SAMPLE,
    verdicts,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.usefixtures('utf8_child_output')

GREMLIN_ARGS = (
    '--gremlins',
    '--gremlin-targets=src/sample.py',
    '--gremlin-operators=comparison',
    '-p',
    'no:cacheprovider',
)

TEST_FILE = """
from sample import classify


def test_big():
    assert classify(11) == 'big'
    assert classify(10) == 'small'
"""


@pytest.fixture(autouse=True)
def child_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make child output UTF-8 and keep coverage's subprocess hook out of the children."""
    monkeypatch.setenv('PYTHONIOENCODING', 'utf-8')
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)


@pytest.fixture
def src_layout_project(pytester_with_markers: pytest.Pytester) -> Path:
    """A project whose module lives in ``src/`` and which has no config file."""
    root = pytester_with_markers.path
    (root / 'src').mkdir()
    (root / 'src' / 'sample.py').write_text(SAMPLE, encoding='utf-8')
    (root / 'test_sample.py').write_text(TEST_FILE, encoding='utf-8')
    return root


class _ConfigWithoutParser:
    """A config with no private ``_parser``, as on a pytest without the ini type registry."""

    inipath = None


@pytest.mark.medium
@pytest.mark.usefixtures('src_layout_project')
class DescribeASessionWithNoConfigFileAndARelativePathSettingInAddopts:
    def it_resolves_the_path_setting_in_gremlin_runs_as_the_session_did(
        self, pytester_with_markers: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv('PYTEST_ADDOPTS', '-o pythonpath=src')

        run_result = pytester_with_markers.runpytest_subprocess(*GREMLIN_ARGS, '.')

        counts = verdicts(run_result.stdout.str())
        assert counts['Zapped'] + counts['Survived'] > 0, run_result.stdout.str()
        assert counts['Error'] == 0, run_result.stdout.str()


@pytest.mark.medium
@pytest.mark.usefixtures('src_layout_project')
class DescribeASessionWithAConfigFileAndARelativePathSetting:
    def it_resolves_the_path_setting_against_the_config_files_directory(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        (pytester_with_markers.path / 'pytest.ini').write_text('[pytest]\npythonpath = src\n', encoding='utf-8')

        run_result = pytester_with_markers.runpytest_subprocess(*GREMLIN_ARGS, '.')

        counts = verdicts(run_result.stdout.str())
        assert counts['Zapped'] + counts['Survived'] > 0, run_result.stdout.str()
        assert counts['Error'] == 0, run_result.stdout.str()


@pytest.mark.medium
class DescribePathIniOverrides:
    def it_forwards_each_path_in_a_list_setting_as_one_shell_word(self, pytester: pytest.Pytester) -> None:
        config = pytester.parseconfig('-o', 'pythonpath=src "my lib"')

        overrides = _path_ini_overrides(config)

        expected = shlex.join([str(pytester.path / 'src'), str(pytester.path / 'my lib')])
        assert overrides == ['-o', f'pythonpath={expected}']

    def it_forwards_nothing_when_the_session_read_a_config_file(self, pytester: pytest.Pytester) -> None:
        pytester.makeini('[pytest]\npythonpath = src\n')

        assert _path_ini_overrides(pytester.parseconfig()) == []

    def it_forwards_nothing_when_no_path_setting_is_set(self, pytester: pytest.Pytester) -> None:
        assert _path_ini_overrides(pytester.parseconfig()) == []

    def it_forwards_a_path_setting_registered_by_a_plugin(self, pytester: pytest.Pytester) -> None:
        pytester.makeconftest(
            "def pytest_addoption(parser):\n    parser.addini('extra_dirs', 'extra dirs', type='paths', default=[])\n"
        )
        config = pytester.parseconfig('-o', 'extra_dirs=data')

        overrides = _path_ini_overrides(config)

        assert overrides == ['-o', f'extra_dirs={shlex.join([str(pytester.path / "data")])}']

    def it_does_not_forward_a_path_setting_that_only_has_its_default(self, pytester: pytest.Pytester) -> None:
        pytester.makeconftest(
            "def pytest_addoption(parser):\n    parser.addini('plugin_dirs', 'dirs', type='paths', default=['rel'])\n"
        )

        assert _path_ini_overrides(pytester.parseconfig()) == []

    def it_forwards_a_path_setting_the_session_emptied_over_its_default(self, pytester: pytest.Pytester) -> None:
        pytester.makeconftest(
            "def pytest_addoption(parser):\n    parser.addini('plugin_dirs', 'dirs', type='paths', default=['rel'])\n"
        )
        config = pytester.parseconfig('-o', 'plugin_dirs=')

        assert config.getini('plugin_dirs') == []
        assert _path_ini_overrides(config) == ['-o', 'plugin_dirs=']

    def it_forwards_nothing_when_pytest_has_no_ini_type_registry(self) -> None:
        config = _ConfigWithoutParser()

        # cast: pytest.Config is final, so no fake can subclass it; the fake has what _path_ini_overrides reads
        assert _path_ini_overrides(cast('pytest.Config', config)) == []  # ty: ignore[disjoint-cast]  # ty rejects any cast to a final class; the fake has what the code under test reads
