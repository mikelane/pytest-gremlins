"""Reading the ``with:`` keys of the pytest-gremlins-action steps on a docs page (#1255)."""

from __future__ import annotations

import pytest

from .action_usage import (
    action_uses_line_count,
    action_with_keys,
)

ONE_STEP = """\
```yaml
steps:
  - uses: mikelane/pytest-gremlins-action@v1
    with:
      parallel: 'true'
      workers: '4'
```
"""


@pytest.mark.small
class DescribeActionWithKeys:
    def it_reads_the_with_keys_of_an_action_step(self) -> None:
        assert action_with_keys(ONE_STEP) == [('parallel', 'workers')]

    def it_reads_an_indented_fragment_of_steps(self) -> None:
        fragment = (
            "```yaml\n      - uses: mikelane/pytest-gremlins-action@v1\n        with:\n          cache: 'true'\n```\n"
        )

        assert action_with_keys(fragment) == [('cache',)]

    def it_reads_a_step_without_with_as_no_keys(self) -> None:
        bare = '```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  id: gremlins\n```\n'

        assert action_with_keys(bare) == [()]

    def it_finds_steps_nested_in_a_full_workflow(self) -> None:
        workflow = (
            '```yaml\njobs:\n  gremlins:\n    steps:\n      - uses: actions/checkout@v4\n'
            "      - uses: mikelane/pytest-gremlins-action@v1\n        with:\n          targets: 'src'\n```\n"
        )

        assert action_with_keys(workflow) == [('targets',)]

    def it_reads_a_fence_indented_inside_an_admonition(self) -> None:
        admonition = (
            '!!! tip\n\n    ```yaml\n    - uses: mikelane/pytest-gremlins-action@v1\n'
            "      with:\n        pr-comment: 'false'\n    ```\n"
        )

        assert action_with_keys(admonition) == [('pr-comment',)]

    def it_reads_a_tilde_fence(self) -> None:
        tilde = "~~~yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  with:\n    workers: '2'\n~~~\n"

        assert action_with_keys(tilde) == [('workers',)]

    def it_skips_blocks_that_do_not_use_the_action(self) -> None:
        other = '```bash\npytest --gremlins | tee out.txt\n```\n\n```yaml\n- uses: actions/checkout@v4\n```\n'

        assert action_with_keys(other) == []

    def it_refuses_a_block_that_uses_the_action_but_is_not_yaml(self) -> None:
        broken = '```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  with: [\n```\n'

        with pytest.raises(ValueError, match='pytest-gremlins-action'):
            action_with_keys(broken)

    def it_refuses_a_with_that_is_not_a_mapping(self) -> None:
        listed = '```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  with: [parallel]\n```\n'

        with pytest.raises(TypeError, match='not a mapping'):
            action_with_keys(listed)


@pytest.mark.small
class DescribeActionUsesLineCount:
    def it_counts_list_and_mapping_uses_lines_but_not_prose(self) -> None:
        page = (
            'Use `mikelane/pytest-gremlins-action@v1`.\n\n'
            '```yaml\n- uses: mikelane/pytest-gremlins-action@v1\n  uses: mikelane/pytest-gremlins-action@v1\n```\n'
        )

        assert action_uses_line_count(page) == 2

    @pytest.mark.parametrize('quote', ["'", '"'])
    def it_counts_a_quoted_uses_value_as_the_parser_reads_it(self, quote: str) -> None:
        page = f'```yaml\n- uses: {quote}mikelane/pytest-gremlins-action@v1{quote}\n```\n'

        assert action_uses_line_count(page) == len(action_with_keys(page)) == 1


@pytest.mark.small
class DescribeActionStepsAsGitHubResolvesThem:
    def it_reads_a_step_whose_owner_differs_in_letter_case(self) -> None:
        # GitHub resolves owner/repo case-insensitively, so this step runs the action and its `bogus` input is checked.
        page = "```yaml\n- uses: MikeLane/pytest-gremlins-action@v1\n  with:\n    bogus: 'x'\n```\n"

        assert action_with_keys(page) == [('bogus',)]

    def it_counts_a_step_whose_owner_differs_in_letter_case(self) -> None:
        page = "```yaml\n- uses: MikeLane/pytest-gremlins-action@v1\n  with:\n    bogus: 'x'\n```\n"

        assert action_uses_line_count(page) == 1

    def it_refuses_a_step_with_two_with_keys(self) -> None:
        # PyYAML would keep only the last of two `with:` keys, so the page is refused rather than half read.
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
class DescribeAnchoredAndFlowStyleActionSteps:
    def it_reads_a_step_whose_inputs_merge_an_anchored_mapping(self) -> None:
        # The inputs of a merged mapping count as the step's inputs, as `yaml.safe_load` resolves `<<:`.
        page = (
            "```yaml\ndefaults: &defaults\n  workers: '2'\nsteps:\n"
            "  - uses: mikelane/pytest-gremlins-action@v1\n    with:\n      <<: *defaults\n      bogus: 'x'\n```\n"
        )

        assert action_with_keys(page) == [('workers', 'bogus')]

    def it_counts_a_flow_style_step_so_it_cannot_offset_a_skipped_untagged_step(self) -> None:
        # The count includes a flow-style step, so it cannot offset a step in an untagged block that is not read.
        page = (
            "```\n- uses: mikelane/pytest-gremlins-action@v1\n  with:\n    bogus: 'x'\n```\n\n"
            "```yaml\n- {uses: mikelane/pytest-gremlins-action@v1, with: {workers: '2'}}\n```\n"
        )

        assert action_uses_line_count(page) == 2
