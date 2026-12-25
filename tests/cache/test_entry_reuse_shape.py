"""File shapes: what an edit changed, per function body and outside every function body."""

from __future__ import annotations

import pytest

from pytest_gremlins.cache.entry_reuse import (
    OUTSIDE,
    function_of_code,
    shape_of,
)

_SOURCE = """\
import functools

LIMIT = 3


def add(a, b):
    # a comment
    return a + b


def outer(x):
    def inner(y):
        return y * 2

    class Local:
        pass

    return inner(x) + LIMIT


class Box:
    size = 1

    @functools.cache
    def area(self, scale=2):
        return self.size * scale
"""


_PROPERTY = (
    'class C:\n'
    '    @property\n'
    '    def x(self):\n'
    '        return 1\n'
    '\n'
    '    @x.setter\n'
    '    def x(self, v):\n'
    '        self.v = v\n',
    'return 1',
    'return 2',
)
_REDEFINED = (
    'if FLAG:\n    def f():\n        return 1\nelse:\n    def f():\n        return 2\n',
    'return 1',
    'return 3',
)


def _edited(old: str, new: str) -> str:
    assert _SOURCE.count(old) == 1
    return _SOURCE.replace(old, new)


def _changed_functions(old: str, new: str) -> set[str]:
    before, after = shape_of(_SOURCE), shape_of(_edited(old, new))
    assert before is not None
    assert after is not None
    names = set(before.functions) | set(after.functions)
    return {name for name in names if before.functions.get(name) != after.functions.get(name)}


def _outside_changed(old: str, new: str) -> bool:
    before, after = shape_of(_SOURCE), shape_of(_edited(old, new))
    assert before is not None
    assert after is not None
    return before.outside != after.outside


@pytest.mark.small
class DescribeShapeOf:
    def it_names_functions_by_their_code_qualname(self) -> None:
        shape = shape_of(_SOURCE)

        assert shape is not None
        assert set(shape.functions) == {'add', 'outer', 'outer.<locals>.inner', 'Box.area'}

    def it_sees_a_body_edit_in_that_function_only(self) -> None:
        assert _changed_functions('return a + b', 'return a - b') == {'add'}

    def it_leaves_the_outside_unchanged_by_a_body_edit(self) -> None:
        assert not _outside_changed('return a + b', 'return a - b')

    @pytest.mark.parametrize(
        ('old', 'new'),
        [
            pytest.param('return a + b', 'return a + b if a else b', id='a function'),
            pytest.param('return self.size * scale', 'return self.size * scale * 1', id="a class's last method"),
        ],
    )
    def it_leaves_the_outside_unchanged_by_a_longer_last_body_line(self, old: str, new: str) -> None:
        assert not _outside_changed(old, new)

    def it_changes_the_enclosing_function_with_a_nested_one(self) -> None:
        assert _changed_functions('return y * 2', 'return y * 3') == {'outer', 'outer.<locals>.inner'}

    def it_sees_no_change_in_a_comment_only_edit(self) -> None:
        assert (_changed_functions('# a comment', '# another comment'), _outside_changed('# a comment', '# x')) == (
            set(),
            False,
        )

    def it_counts_a_line_shift_as_an_outside_change(self) -> None:
        assert _outside_changed('    return a + b\n', '    total = a + b\n    return total\n')

    def it_counts_a_reformatted_line_as_a_changed_function(self) -> None:
        assert _changed_functions('return a + b', 'return a  +  b') == {'add'}

    @pytest.mark.parametrize(
        ('old', 'new'),
        [
            pytest.param('LIMIT = 3', 'LIMIT = 4', id='module constant'),
            pytest.param('scale=2', 'scale=5', id='default value'),
            pytest.param('@functools.cache', '@functools.lru_cache', id='decorator'),
            pytest.param('size = 1', 'size = 9', id='class body'),
            pytest.param('def add(a, b):', 'def add(a, c):', id='signature'),
        ],
    )
    def it_counts_code_outside_function_bodies_as_outside(self, old: str, new: str) -> None:
        assert (_outside_changed(old, new), _changed_functions(old, new)) == (True, set())

    @pytest.mark.parametrize(
        ('old', 'new'),
        [
            pytest.param('return a + b', 'yield a + b', id='a function becomes a generator'),
            pytest.param('return self.size * scale', 'yield self.size * scale', id='a method becomes a generator'),
            pytest.param('# a comment', '"""Add two numbers."""', id='a docstring is added'),
        ],
    )
    def it_counts_what_a_function_shows_without_being_entered_as_outside(self, old: str, new: str) -> None:
        assert _outside_changed(old, new)

    def it_counts_a_docstring_edit_as_outside(self) -> None:
        documented = _SOURCE.replace('# a comment', '"""Add two numbers."""')
        before, after = shape_of(documented), shape_of(documented.replace('two numbers', 'a and b'))
        assert before is not None
        assert after is not None

        assert before.outside != after.outside

    @pytest.mark.parametrize(
        'definitions',
        [
            pytest.param(_PROPERTY, id='property getter and setter'),
            pytest.param(_REDEFINED, id='conditional redefinition'),
        ],
    )
    def it_sees_an_edit_to_any_def_sharing_a_qualname(self, definitions: tuple[str, str, str]) -> None:
        source, old, new = definitions
        before, after = shape_of(source), shape_of(source.replace(old, new))
        assert before is not None
        assert after is not None
        assert before.functions != after.functions

    def it_returns_none_for_source_that_does_not_parse(self) -> None:
        assert shape_of('def broken(:\n') is None


@pytest.mark.small
class DescribeShapeScopeOfLine:
    @pytest.mark.parametrize(
        ('line', 'scope'),
        [
            pytest.param(8, 'add', id='function body'),
            pytest.param(13, 'outer.<locals>.inner', id='nested body'),
            pytest.param(26, 'Box.area', id='method body'),
            pytest.param(3, None, id='module level'),
            pytest.param(22, None, id='class body'),
            pytest.param(24, None, id='decorator'),
        ],
    )
    def it_names_the_innermost_function_body_holding_a_line(self, line: int, scope: str | None) -> None:
        shape = shape_of(_SOURCE)

        assert shape is not None
        assert shape.scope_of_line(line) == scope


@pytest.mark.small
class DescribeFunctionOfCode:
    @pytest.mark.parametrize(
        ('qualname', 'function'),
        [
            pytest.param('add', 'add', id='plain function'),
            pytest.param('outer.<locals>.inner', 'outer.<locals>.inner', id='nested function'),
            pytest.param('outer.<locals>.<lambda>', 'outer', id='lambda'),
            pytest.param('Box.area.<locals>.<genexpr>', 'Box.area', id='generator expression'),
            pytest.param('add.<locals>.<listcomp>', 'add', id='comprehension'),
            pytest.param('<module>', OUTSIDE, id='module code'),
            pytest.param('Box', OUTSIDE, id='class body'),
            pytest.param('<lambda>', OUTSIDE, id='module-level lambda'),
            pytest.param('Box.<lambda>', OUTSIDE, id='class-level lambda'),
            pytest.param('outer.<locals>.Local', 'outer', id='class body inside a function'),
            pytest.param('outer.<locals>.Local.<lambda>', 'outer', id='lambda in a class body inside a function'),
            pytest.param('helper', None, id='a function the file does not define'),
            pytest.param('Crate.<lambda>', None, id='a class the file does not define'),
        ],
    )
    def it_folds_code_into_the_function_whose_body_holds_it(self, qualname: str, function: str | None) -> None:
        shape = shape_of(_SOURCE)

        assert shape is not None
        assert function_of_code(qualname, shape) == function
