"""Tests for plugin configuration integration.

These tests verify that pyproject.toml configuration is loaded in
pytest_configure and that CLI arguments properly override file config.
"""

from typing import (
    TYPE_CHECKING,
    cast,
)

import pytest

from pytest_gremlins.config import (
    GremlinConfig,
    merge_configs,
)

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.mark.small
class DescribeMergeConfigs:
    """Tests for merging CLI args with pyproject.toml config."""

    def it_prefers_the_cli_operators_over_the_file_config(self) -> None:
        """CLI --gremlin-operators overrides pyproject.toml operators."""
        file_config = GremlinConfig(operators=['comparison', 'arithmetic'])
        cli_operators = 'boolean,return'

        result = merge_configs(file_config, cli_operators=cli_operators)

        assert result.operators == ['boolean', 'return']

    def it_uses_file_operators_when_cli_is_none(self) -> None:
        """Uses pyproject.toml operators when CLI is not provided."""
        file_config = GremlinConfig(operators=['comparison'])
        cli_operators = None

        result = merge_configs(file_config, cli_operators=cli_operators)

        assert result.operators == ['comparison']

    def it_prefers_the_cli_targets_over_the_file_paths(self) -> None:
        """CLI --gremlin-targets overrides pyproject.toml paths."""
        file_config = GremlinConfig(paths=['src'])
        cli_targets = 'lib,app'

        result = merge_configs(file_config, cli_targets=cli_targets)

        assert result.paths == ['lib', 'app']

    def it_uses_file_paths_when_cli_is_none(self) -> None:
        """Uses pyproject.toml paths when CLI is not provided."""
        file_config = GremlinConfig(paths=['src/mypackage'])
        cli_targets = None

        result = merge_configs(file_config, cli_targets=cli_targets)

        assert result.paths == ['src/mypackage']

    def it_returns_none_when_both_are_none(self) -> None:
        """Returns None when both CLI and file config are None."""
        file_config = GremlinConfig()
        cli_operators = None
        cli_targets = None

        result = merge_configs(file_config, cli_operators=cli_operators, cli_targets=cli_targets)

        assert result.operators is None
        assert result.paths is None

    def it_keeps_the_file_config_exclude_patterns(self) -> None:
        """Exclude patterns from file config are preserved."""
        file_config = GremlinConfig(exclude=['**/migrations/*'])

        result = merge_configs(file_config)

        assert result.exclude == ['**/migrations/*']

    def it_treats_empty_cli_string_as_none(self) -> None:
        """Empty CLI string is treated as not provided."""
        file_config = GremlinConfig(operators=['comparison'])
        cli_operators = ''

        result = merge_configs(file_config, cli_operators=cli_operators)

        assert result.operators == ['comparison']

    def it_trims_whitespace_from_cli_string(self) -> None:
        """CLI values have whitespace trimmed."""
        file_config = GremlinConfig()
        cli_operators = ' boolean , arithmetic '

        result = merge_configs(file_config, cli_operators=cli_operators)

        assert result.operators == ['boolean', 'arithmetic']

    def it_prefers_the_cli_exclude_over_the_toml_exclude(self) -> None:
        """CLI --gremlin-exclude overrides pyproject.toml exclude patterns."""
        file_config = GremlinConfig(exclude=['**/migrations/*'])

        result = merge_configs(file_config, cli_exclude=['**/generated/*'])

        assert result.exclude == ['**/generated/*']

    def it_uses_the_toml_exclude_when_cli_exclude_is_none(self) -> None:
        """TOML exclude patterns used when no CLI --gremlin-exclude provided."""
        file_config = GremlinConfig(exclude=['**/migrations/*', '**/vendor/*'])

        result = merge_configs(file_config, cli_exclude=None)

        assert result.exclude == ['**/migrations/*', '**/vendor/*']

    def it_leaves_exclude_none_when_neither_cli_nor_toml_gives_patterns(self) -> None:
        """Exclude is None when neither CLI nor TOML provides patterns."""
        file_config = GremlinConfig()

        result = merge_configs(file_config, cli_exclude=None)

        assert result.exclude is None

    def it_rejects_cli_values_passed_positionally(self) -> None:
        """CLI values must be passed by keyword so positional order cannot be confused."""
        file_config = GremlinConfig()

        with pytest.raises(TypeError, match='takes 1 positional argument but 2 were given'):
            # cast: the test passes the CLI value positionally on purpose, which the signature forbids
            cast('Callable[..., GremlinConfig]', merge_configs)(file_config, 'boolean,return')


@pytest.mark.small
class DescribeMergeConfigsCliValidation:
    """Tests that CLI list options are validated like the TOML keys."""

    def it_rejects_an_unknown_cli_operator_listing_the_valid_names(self) -> None:
        with pytest.raises(ValueError, match=r"--gremlin-operators has unknown operator 'bogus'.*comparison"):
            merge_configs(GremlinConfig(), cli_operators='bogus')

    def it_rejects_an_unknown_operator_among_valid_ones(self) -> None:
        with pytest.raises(ValueError, match="unknown operator 'bogus'"):
            merge_configs(GremlinConfig(), cli_operators='comparison,bogus')

    @pytest.mark.parametrize(
        'cli_operators', ['comparison,,boolean', 'comparison,boolean,', ',comparison,boolean', 'comparison, ,boolean']
    )
    def it_drops_empty_cli_operator_entries(self, cli_operators: str) -> None:
        merged = merge_configs(GremlinConfig(), cli_operators=cli_operators)

        assert merged.operators == ['comparison', 'boolean']

    @pytest.mark.parametrize(
        ('cli_targets', 'expected'), [('src,', ['src']), (',src', ['src']), ('src, ,lib', ['src', 'lib'])]
    )
    def it_drops_empty_cli_target_entries(self, cli_targets: str, expected: list[str]) -> None:
        merged = merge_configs(GremlinConfig(), cli_targets=cli_targets)

        assert merged.paths == expected

    def it_keeps_a_comma_only_target_list_as_origin_main_did(self) -> None:
        merged = merge_configs(GremlinConfig(), cli_targets=',')

        assert merged.paths == ['', '']

    def it_keeps_a_comma_only_operator_list_as_origin_main_did(self) -> None:
        merged = merge_configs(GremlinConfig(), cli_operators=',')

        assert merged.operators == ['', '']
