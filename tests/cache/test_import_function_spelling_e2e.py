"""Every spelling Python reads as an import function's name widens a cache key alike (#1329).

Python joins adjacent string literals, decodes escapes and normalizes identifiers before a program runs, so the bytes
``import_module`` need not appear in a file that names it. The walk reads the parsed names, never the raw source.
"""

from __future__ import annotations

import pytest

from tests.cache.source_reach_runs import (
    run,
    write,
)

pytestmark = pytest.mark.usefixtures('utf8_child_output')

_CALC = """
import builtins
import importlib


def allowed(age):
    if age >= 18:
        return True
    return {call}.ALLOW
"""
_PROJECT = {
    'pyproject.toml': '[tool.pytest.ini_options]\npythonpath = ["."]\n',
    'app/__init__.py': '',
    'app/limits.py': 'ALLOW = False\n',
    'tests/test_calc.py': 'from app.calc import allowed\n\n\ndef test_adult():\n    assert allowed(18)\n',
}
_TARGETS = '--gremlin-targets=app/calc.py'
_FULLWIDTH_M = '\N{FULLWIDTH LATIN SMALL LETTER M}'


def _looked_up(name: str) -> str:
    return f"getattr(importlib, {name})('app.limits')"


_CALLS = [
    pytest.param(_looked_up("'import_module'"), id='one literal'),
    pytest.param(_looked_up("'import_' 'module'"), id='adjacent literals'),
    pytest.param(_looked_up("'import_''module'"), id='adjacent literals with no space'),
    pytest.param(_looked_up('\'imp\' r\'ort_\' """module"""'), id='adjacent literals of mixed kinds'),
    pytest.param(_looked_up("'import_'  # joined\n        'module'"), id='adjacent literals on two lines'),
    pytest.param(_looked_up("'\\x69mport_module'"), id='a hexadecimal escape'),
    pytest.param(_looked_up("'\\151mport_module'"), id='an octal escape'),
    pytest.param(_looked_up("'\\u0069mport_module'"), id='a unicode escape'),
    pytest.param(_looked_up("'\\N{LATIN SMALL LETTER I}mport_module'"), id='a named escape'),
    pytest.param(_looked_up("'import_\\\nmodule'"), id='a literal continued on the next line'),
    pytest.param(_looked_up("f'import_' 'module'"), id='an f-string with no field'),
    pytest.param(f"importlib.import_{_FULLWIDTH_M}odule('app.limits')", id='an identifier Python normalizes'),
    pytest.param(
        "getattr(builtins, '__imp' 'ort__')('app.limits', fromlist=['ALLOW'])", id='__import__ in adjacent literals'
    ),
]


@pytest.mark.medium
class DescribeAnImportFunctionNamedInAnySpelling:
    @pytest.mark.parametrize('call', _CALLS)
    def it_reports_the_verdicts_of_a_run_without_the_cache_when_the_module_it_loads_changes(
        self, pytester_with_markers: pytest.Pytester, call: str
    ) -> None:
        write(pytester_with_markers, {**_PROJECT, 'app/calc.py': _CALC.replace('{call}', call)})
        cold = run(pytester_with_markers, _TARGETS)
        write(pytester_with_markers, {'app/limits.py': 'ALLOW = True\n'})

        warm = run(pytester_with_markers, _TARGETS)

        uncached = run(pytester_with_markers, _TARGETS, cache=False)
        assert cold.verdicts != uncached.verdicts
        assert warm.verdicts == uncached.verdicts

    def it_serves_every_verdict_from_the_cache_when_nothing_changed(
        self, pytester_with_markers: pytest.Pytester
    ) -> None:
        calc = _CALC.replace('{call}', _looked_up("'import_' 'module'"))
        write(pytester_with_markers, {**_PROJECT, 'app/calc.py': calc})
        cold = run(pytester_with_markers, _TARGETS)

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.verdicts, warm.hits, warm.misses) == (cold.verdicts, cold.misses, 0)


@pytest.mark.medium
class DescribeALiteralModuleName:
    @pytest.mark.parametrize(
        'call',
        [
            pytest.param("importlib.import_module('app.limits')", id='one literal'),
            pytest.param("importlib.import_module('app.' 'limits')", id='adjacent literals'),
        ],
    )
    def it_keeps_every_cached_verdict_when_a_file_nothing_reaches_changes(
        self, pytester_with_markers: pytest.Pytester, call: str
    ) -> None:
        calc = _CALC.replace('{call}', call)
        write(pytester_with_markers, {**_PROJECT, 'app/calc.py': calc, 'app/unused.py': 'X = 1\n'})
        cold = run(pytester_with_markers, _TARGETS)
        write(pytester_with_markers, {'app/unused.py': 'X = 2\n'})

        warm = run(pytester_with_markers, _TARGETS)

        assert (warm.hits, warm.misses) == (cold.misses, 0)
