"""Action steps the docs check reads case-insensitively, refuses when ambiguous and skips when not YAML (#1255)."""

from __future__ import annotations

import pytest

from .action_usage import (
    action_uses_line_count,
    action_with_keys,
)


@pytest.mark.small
class DescribeActionStepsTheCheckMisses:
    def it_reads_a_step_whose_owner_differs_in_letter_case(self) -> None:
        # GitHub resolves owner/repo case-insensitively, so this step runs the action with a `bogus` input.
        page = "```yaml\n- uses: MikeLane/pytest-gremlins-action@v1\n  with:\n    bogus: 'x'\n```\n"

        assert action_with_keys(page) == [('bogus',)]

    def it_counts_a_step_whose_owner_differs_in_letter_case(self) -> None:
        page = "```yaml\n- uses: MikeLane/pytest-gremlins-action@v1\n  with:\n    bogus: 'x'\n```\n"

        assert action_uses_line_count(page) == 1

    def it_refuses_a_step_with_two_with_keys(self) -> None:
        # PyYAML keeps the last duplicate key, so the first `with:` (and its `bogus` input) is never checked.
        page = (
            "```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  with:\n    bogus: 'x'\n"
            "  with:\n    workers: '2'\n```\n"
        )

        with pytest.raises(ValueError, match='pytest-gremlins-action'):
            action_with_keys(page)

    def it_skips_a_shell_block_that_names_the_action(self) -> None:
        page = '```bash\n# pin mikelane/pytest-gremlins-action@v1 in the workflow\necho hi: {there\n```\n'

        assert action_with_keys(page) == []


@pytest.mark.small
class DescribeActionStepsTheUniqueKeyLoaderMisreads:
    def it_reads_a_step_whose_inputs_merge_an_anchored_mapping(self) -> None:
        # yaml.safe_load resolves `<<:` merge keys; the duplicate-key loader builds the merge key itself and fails.
        page = (
            "```yaml\ndefaults: &defaults\n  workers: '2'\nsteps:\n"
            "  - uses: mikelane/pytest-gremlins-action@v1\n    with:\n      <<: *defaults\n      bogus: 'x'\n```\n"
        )

        assert action_with_keys(page) == [('workers', 'bogus')]

    def it_counts_a_flow_style_step_so_it_cannot_offset_a_skipped_untagged_step(self) -> None:
        # The untagged block's step is skipped (bogus unchecked) and the flow step is parsed but not counted,
        # so the page-level count guard sees 1 == 1 and passes.
        page = (
            "```\n- uses: mikelane/pytest-gremlins-action@v1\n  with:\n    bogus: 'x'\n```\n\n"
            "```yaml\n- {uses: mikelane/pytest-gremlins-action@v1, with: {workers: '2'}}\n```\n"
        )

        assert action_uses_line_count(page) == 2
