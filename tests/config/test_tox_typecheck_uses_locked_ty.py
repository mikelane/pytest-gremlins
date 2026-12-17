"""The tox typecheck env runs the ty locked in uv.lock at both ends of the supported Python range (#1150)."""

from __future__ import annotations

import configparser
from pathlib import Path

import pytest

from tests.ty_gated_paths import (
    TY_PYTHON_VERSIONS,
    locked_ty_check_command,
)

TOX_INI_PATH = Path(__file__).resolve().parents[2] / 'tox.ini'


def _typecheck_env() -> configparser.SectionProxy:
    tox_config = configparser.ConfigParser()
    tox_config.read(TOX_INI_PATH, encoding='utf-8')
    return tox_config['testenv:typecheck']


def _typecheck_commands() -> list[str]:
    return [line.strip() for line in _typecheck_env()['commands'].split('\n') if line.strip()]


@pytest.mark.medium
class DescribeToxTypecheckEnv:
    def it_overrides_the_inherited_testenv_deps_with_an_empty_list(self) -> None:
        assert _typecheck_env().get('deps') == ''

    @pytest.mark.parametrize('python_version', TY_PYTHON_VERSIONS)
    def it_runs_ty_through_the_frozen_lockfile_at_each_python_version(self, python_version: str) -> None:
        assert locked_ty_check_command(python_version) in _typecheck_commands()

    def it_runs_the_typecheck_env_by_default(self) -> None:
        tox_config = configparser.ConfigParser()
        tox_config.read(TOX_INI_PATH, encoding='utf-8')

        assert 'typecheck' in tox_config['tox']['envlist'].split()

    def it_counts_a_ty_failure_as_an_env_failure(self) -> None:
        # ``ignore_outcome`` turns a failure into a warning; ``ignore_errors`` runs on and hides the 3.11 result.
        assert {'ignore_outcome', 'ignore_errors'} & set(_typecheck_env().keys()) == set()

    def it_runs_no_other_type_checker(self) -> None:
        assert [command for command in _typecheck_commands() if 'ty check' not in command] == []
