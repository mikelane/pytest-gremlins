"""A ``<!-- recipe: ... -->`` comment turns the fenced block after it into a step of a runnable recipe."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from .docs_facts import DocsFormatError
from .recipe_markers import (
    ExpectOutput,
    RunCommands,
    WriteFile,
    cookbook_recipes,
    parse_recipes,
    unlisted_recipe_pages,
)

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.small
class DescribeRecipeMarkers:
    """Marked blocks become recipe steps in page order; unmarked blocks are left alone."""

    def it_turns_a_file_marker_into_a_step_that_writes_the_block(self) -> None:
        page = '<!-- recipe: demo file src/app.py -->\n```python\nVALUE = 1\n```\n'

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (WriteFile(path='src/app.py', text='VALUE = 1\n', append=False),)

    def it_removes_the_list_indentation_of_a_block_nested_in_a_list_item(self) -> None:
        page = (
            '1. Write it:\n\n   <!-- recipe: demo file app.py -->\n   ```python\n   def f():\n       return 1\n   ```\n'
        )

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (WriteFile(path='app.py', text='def f():\n    return 1\n', append=False),)

    def it_keeps_indentation_the_code_has_beyond_its_fence(self) -> None:
        page = (
            '1. Add:\n\n'
            '   <!-- recipe: demo append t.py -->\n'
            '   ```python\n'
            '       def test_a(self):\n'
            '           pass\n'
            '   ```\n'
        )

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (
            WriteFile(path='t.py', text='    def test_a(self):\n        pass\n', append=True),
        )

    def it_reads_a_block_fenced_with_tildes(self) -> None:
        page = '<!-- recipe: demo file app.py -->\n~~~python\nVALUE = 1\n~~~\n'

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (WriteFile(path='app.py', text='VALUE = 1\n', append=False),)

    def it_turns_an_append_marker_into_a_step_that_adds_the_block_to_the_file(self) -> None:
        page = '<!-- recipe: demo append tests/test_app.py -->\n```python\nX = 2\n```\n'

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (WriteFile(path='tests/test_app.py', text='X = 2\n', append=True),)

    def it_turns_a_run_marker_into_commands_that_exit_zero_by_default(self) -> None:
        page = '<!-- recipe: demo run -->\n```bash\n# a comment\npytest -x --tb=short\n\npytest --gremlins\n```\n'

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (
            RunCommands(commands=(('pytest', '-x', '--tb=short'), ('pytest', '--gremlins')), exit_code=0),
        )

    def it_reads_the_expected_exit_code_of_a_run_marker(self) -> None:
        page = '<!-- recipe: demo run exit=2 -->\n```bash\npytest -x\n```\n'

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (RunCommands(commands=(('pytest', '-x'),), exit_code=2),)

    def it_turns_an_output_marker_into_the_lines_the_last_run_must_print(self) -> None:
        page = '<!-- recipe: demo output -->\n```text\nZapped: 1 gremlins (50%)\n\nMutation score: 50.0%\n```\n'

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (
            ExpectOutput(lines=('Zapped: 1 gremlins (50%)', 'Mutation score: 50.0%'), rerun=False),
        )

    def it_reads_the_rerun_flag_of_an_output_marker(self) -> None:
        page = '<!-- recipe: demo output rerun -->\n```text\nCache: 7 hits\n```\n'

        recipes = parse_recipes(page, 'page.md')

        assert recipes['demo'].steps == (ExpectOutput(lines=('Cache: 7 hits',), rerun=True),)

    def it_records_the_page_and_marker_line_of_each_step(self) -> None:
        page = (
            '# Title\n\n'
            '<!-- recipe: demo file a.py -->\n```python\nA = 1\n```\n\n'
            '<!-- recipe: demo run -->\n```bash\npytest\n```\n'
        )

        recipes = parse_recipes(page, 'page.md')

        assert [step.location for step in recipes['demo'].steps] == ['page.md:3', 'page.md:8']

    def it_keeps_the_steps_of_each_recipe_apart_and_in_page_order(self) -> None:
        page = (
            '<!-- recipe: one file a.py -->\n```python\nA = 1\n```\n\n'
            '<!-- recipe: two file b.py -->\n```python\nB = 2\n```\n\n'
            '<!-- recipe: one run -->\n```bash\npytest\n```\n'
        )

        recipes = parse_recipes(page, 'page.md')

        assert recipes['one'].steps == (
            WriteFile(path='a.py', text='A = 1\n', append=False),
            RunCommands(commands=(('pytest',),), exit_code=0),
        )
        assert recipes['two'].steps == (WriteFile(path='b.py', text='B = 2\n', append=False),)

    def it_ignores_blocks_without_a_marker(self) -> None:
        page = '```bash\npytest\n```\n\n<!-- cspell:ignore demo -->\n'

        assert parse_recipes(page, 'page.md') == {}

    @pytest.mark.parametrize(
        ('page', 'problem'),
        [
            pytest.param('<!-- recipe: demo run -->\n\n```bash\npytest\n```\n', 'not followed by', id='blank-line'),
            pytest.param('<!-- recipe: demo run -->\nText.\n', 'not followed by', id='no-fence'),
            pytest.param('<!-- recipe: demo build -->\n```bash\npytest\n```\n', 'unknown action', id='action'),
            pytest.param('<!-- recipe: demo file -->\n```python\nA = 1\n```\n', 'one path', id='no-path'),
            pytest.param('<!-- recipe: demo run exit=x -->\n```bash\npytest\n```\n', 'exit=', id='exit-code'),
            pytest.param('<!-- recipe: demo run exit=1x -->\n```bash\npytest\n```\n', 'exit=', id='exit-code-suffix'),
            pytest.param('<!-- recipe: demo run exit=1 extra -->\n```bash\npytest\n```\n', 'exit=', id='extra-word'),
            pytest.param('<!-- recipe: demo run -->\n```bash\npytest\n````\n', 'not closed', id='longer-closing-fence'),
            pytest.param(
                '<!-- recipe: demo run -->\n````bash\npytest\n```\n', 'not closed', id='shorter-closing-fence'
            ),
            pytest.param('<!-- recipe: demo output again -->\n```text\nA\n```\n', 'rerun', id='output-flag'),
            pytest.param('<!-- recipe: demo run -->\n```bash\npytest\n', 'not closed', id='unclosed'),
            pytest.param('<!-- recipe: demo run -->\n```bash\npytest -x && pytest\n```\n', 'one command', id='and'),
            pytest.param('<!-- recipe: demo -->\n```bash\npytest\n```\n', 'name and an action', id='no-action'),
            pytest.param('<!-- recipe demo run -->\n```bash\npytest\n```\n', 'name and an action', id='no-colon'),
            pytest.param('<!-- recipe: demo run\n```bash\npytest\n```\n', 'name and an action', id='unclosed-comment'),
            pytest.param('<!-- recipe: demo run -->\n```bash\n# only a comment\n```\n', 'no command', id='empty-run'),
            pytest.param('<!-- recipe: demo output -->\n```text\n\n```\n', 'no output', id='empty-output'),
            pytest.param('<!-- recipe: demo file ../x.py -->\n```python\nA = 1\n```\n', 'inside', id='parent-dir'),
            pytest.param('<!-- recipe: demo append /tmp/x.py -->\n```python\nA = 1\n```\n', 'inside', id='absolute'),
            pytest.param('<!-- recipe: demo file a/../../x.py -->\n```python\nA = 1\n```\n', 'inside', id='nested-up'),
            pytest.param('<!-- recipe: demo file C:\\x.py -->\n```python\nA = 1\n```\n', 'inside', id='drive'),
            pytest.param('<!-- recipe: demo file ..\\x.py -->\n```python\nA = 1\n```\n', 'inside', id='windows-up'),
        ],
    )
    def it_names_the_page_line_and_problem_of_a_malformed_marker(self, page: str, problem: str) -> None:
        with pytest.raises(DocsFormatError, match=rf'page\.md:1: .*{problem}'):
            parse_recipes(page, 'page.md')


@pytest.mark.medium
class DescribeARecipeThatRunsNothing:
    """A recipe whose run markers were all removed or never added checks nothing."""

    def it_refuses_a_recipe_with_no_run_marker(self, tmp_path: Path) -> None:
        page = tmp_path / 'page.md'
        page.write_text('<!-- recipe: demo file app.py -->\n```python\nraise SystemExit(1)\n```\n', encoding='utf-8')

        with pytest.raises(DocsFormatError, match=r'demo.*run'):
            cookbook_recipes([page])

    def it_names_a_recipe_with_only_output_steps_as_having_no_run_marker(self, tmp_path: Path) -> None:
        page = tmp_path / 'page.md'
        page.write_text('<!-- recipe: demo output -->\n```text\nok\n```\n', encoding='utf-8')

        with pytest.raises(DocsFormatError, match=r"recipe 'demo' has no run marker"):
            cookbook_recipes([page])

    @pytest.mark.parametrize('action', ['file app.py', 'append app.py'])
    def it_refuses_a_recipe_whose_last_step_only_writes_a_file(self, tmp_path: Path, action: str) -> None:
        page = tmp_path / 'page.md'
        page.write_text(
            '<!-- recipe: demo run -->\n```bash\npytest\n```\n\n'
            f'<!-- recipe: demo {action} -->\n```python\nVALUE = 1\n```\n',
            encoding='utf-8',
        )

        with pytest.raises(DocsFormatError, match=r"last step of recipe 'demo'.*run or output"):
            cookbook_recipes([page])

    def it_accepts_a_recipe_that_ends_with_shown_output(self, tmp_path: Path) -> None:
        page = tmp_path / 'page.md'
        page.write_text(
            '<!-- recipe: demo run -->\n```bash\npytest\n```\n\n<!-- recipe: demo output -->\n```text\nok\n```\n',
            encoding='utf-8',
        )

        assert list(cookbook_recipes([page])) == ['demo']


@pytest.mark.medium
class DescribeACookbookPageNobodyListed:
    """A marker on a page outside the list of recipe pages would never run, so it is found and refused."""

    def it_names_a_page_that_has_a_marker_but_is_not_listed(self, tmp_path: Path) -> None:
        listed = tmp_path / 'listed.md'
        unlisted = tmp_path / 'unlisted.md'
        listed.write_text('<!-- recipe: one run -->\n```bash\npytest\n```\n', encoding='utf-8')
        unlisted.write_text('<!-- recipe: two run -->\n```bash\npytest\n```\n', encoding='utf-8')

        assert unlisted_recipe_pages(tmp_path, [listed]) == [unlisted]

    def it_names_a_page_whose_marker_is_misspelled(self, tmp_path: Path) -> None:
        page = tmp_path / 'unlisted.md'
        page.write_text('<!-- Recipe: two run -->\n```bash\npytest\n```\n', encoding='utf-8')

        assert unlisted_recipe_pages(tmp_path, []) == [page]

    @pytest.mark.parametrize('marker', ['- <!-- recipe: two run -->', '<!--- recipe: two run -->'])
    def it_names_a_page_whose_only_marker_the_parser_would_refuse(self, tmp_path: Path, marker: str) -> None:
        page = tmp_path / 'unlisted.md'
        page.write_text(f'{marker}\n```bash\npytest\n```\n', encoding='utf-8')

        assert unlisted_recipe_pages(tmp_path, []) == [page]

    def it_leaves_out_a_page_without_a_marker(self, tmp_path: Path) -> None:
        (tmp_path / 'plain.md').write_text('# Plain\n\n```bash\npytest\n```\n', encoding='utf-8')

        assert unlisted_recipe_pages(tmp_path, []) == []


@pytest.mark.small
class DescribeAMisspelledRecipeMarker:
    """A marker the parser does not read is a step that silently never runs."""

    @pytest.mark.parametrize(
        'marker',
        [
            '<!-- Recipe: demo run -->',
            '<!-- RECIPE: demo run -->',
            '<!-- recipes: demo run -->',
            '- <!-- recipe: demo run -->',
            '1. <!-- recipe: demo run -->',
            '<!--- recipe: demo run -->',
        ],
    )
    def it_refuses_a_marker_that_looks_like_a_recipe_marker(self, marker: str) -> None:
        page = f'{marker}\n```bash\npytest\n```\n'

        with pytest.raises(DocsFormatError, match=r'page\.md:1: .*name and an action'):
            parse_recipes(page, 'page.md')


@pytest.mark.medium
class DescribeCookbookRecipes:
    """Recipes are collected from every page by name, and a name belongs to one page only."""

    def it_refuses_a_recipe_name_marked_on_two_pages(self, tmp_path: Path) -> None:
        marked = '<!-- recipe: demo run -->\n```bash\npytest\n```\n'
        first, second = tmp_path / 'one.md', tmp_path / 'two.md'
        first.write_text(marked, encoding='utf-8')
        second.write_text(marked, encoding='utf-8')

        with pytest.raises(DocsFormatError, match=r"two\.md: recipe 'demo' is also marked on another page"):
            cookbook_recipes([first, second])
