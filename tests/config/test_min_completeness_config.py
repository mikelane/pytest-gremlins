"""``min-completeness`` under ``[tool.pytest-gremlins]``: read, validated and overridden by the CLI (issue #1196)."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.config import (
    GremlinConfig,
    load_config,
    merge_configs,
)

if TYPE_CHECKING:
    from pathlib import Path


def _write(tmp_path: Path, body: str) -> None:
    tmp_path.joinpath('pyproject.toml').write_text(f'[tool.pytest-gremlins]\n{body}\n', encoding='utf-8')


@pytest.mark.medium
class DescribeMinCompletenessKey:
    """The key accepts a number from 0 to 100 in either spelling."""

    @pytest.mark.parametrize(
        ('toml_line', 'expected'),
        [
            ('min-completeness = 95', 95),
            ('min_completeness = 99.5', 99.5),
            ('min-completeness = 0', 0),
            ('min-completeness = 100', 100),
        ],
    )
    def it_reads_the_threshold(self, tmp_path: Path, toml_line: str, expected: float) -> None:
        _write(tmp_path, toml_line)

        assert load_config(tmp_path).min_completeness == expected

    def it_is_none_when_absent(self, tmp_path: Path) -> None:
        _write(tmp_path, 'batch_size = 7')

        assert load_config(tmp_path).min_completeness is None

    @pytest.mark.parametrize('value', ['-1', '100.5', 'nan', 'inf'])
    def it_rejects_a_value_outside_0_to_100(self, tmp_path: Path, value: str) -> None:
        _write(tmp_path, f'min-completeness = {value}')

        with pytest.raises(ValueError, match=r'min-completeness must be between 0 and 100'):
            load_config(tmp_path)

    @pytest.mark.parametrize('value', ['"95"', 'true'])
    def it_rejects_a_value_that_is_not_a_number(self, tmp_path: Path, value: str) -> None:
        _write(tmp_path, f'min-completeness = {value}')

        with pytest.raises(ValueError, match=r'min-completeness must be a number between 0 and 100'):
            load_config(tmp_path)


@pytest.mark.small
class DescribeMinCompletenessPrecedence:
    """The command line wins over the file."""

    def it_prefers_the_cli_value(self) -> None:
        merged = merge_configs(GremlinConfig(min_completeness=95.0), cli_min_completeness=50.0)

        assert merged.min_completeness == 50.0

    def it_keeps_the_file_value_without_a_cli_value(self) -> None:
        merged = merge_configs(GremlinConfig(min_completeness=95.0))

        assert merged.min_completeness == 95.0
