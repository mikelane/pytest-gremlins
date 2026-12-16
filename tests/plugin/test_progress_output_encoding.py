"""A --gremlins run whose target module name is not encodable on stdout does not crash (#1096)."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.usefixtures('utf8_child_output')

ADD_MODULE_SOURCE = 'def add(a, b):\n    return a + b\n'
TEST_IMPORTING_NON_ASCII_MODULE = (
    'import pytest\nfrom café import add\n\n\n@pytest.mark.small\ndef test_add():\n    assert add(1, 2) == 3\n'
)


def _prepare_non_encodable_run_args(
    pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, encoding: str
) -> tuple[str, ...]:
    monkeypatch.delenv('COVERAGE_PROCESS_START', raising=False)
    monkeypatch.setenv('PYTHONIOENCODING', encoding)
    pytester.makepyfile(café=ADD_MODULE_SOURCE, test_cafe=TEST_IMPORTING_NON_ASCII_MODULE)
    return ('--gremlins', '--gremlin-targets=café.py', '-p', 'no:cacheprovider')


@pytest.mark.medium
class DescribeProgressOutputOnANonUtf8Stdout:
    """An accented module name is outside both ASCII and the Japanese (cp932) code page."""

    @pytest.mark.parametrize('encoding', ['ascii', 'cp932'])
    @pytest.mark.parametrize(
        ('execution_mode_args', 'marker'),
        [
            pytest.param((), '- running', id='serial'),
            pytest.param(('--gremlin-parallel', '--gremlin-workers=2'), 'Starting parallel execution', id='parallel'),
            pytest.param(('--gremlin-batch', '--gremlin-batch-size=2'), 'Starting batch execution', id='batch'),
        ],
    )
    def it_finishes_a_cold_cache_run_whose_target_module_name_is_not_encodable(
        self,
        pytester: pytest.Pytester,
        monkeypatch: pytest.MonkeyPatch,
        encoding: str,
        execution_mode_args: tuple[str, ...],
        marker: str,
    ) -> None:
        args = (*_prepare_non_encodable_run_args(pytester, monkeypatch, encoding), *execution_mode_args)

        result = pytester.runpytest_subprocess(*args)

        assert (
            result.ret,
            'UnicodeEncodeError' in result.stderr.str(),
            'INTERNALERROR' in result.stdout.str(),
            marker in result.stdout.str(),
        ) == (pytest.ExitCode.OK, False, False, True)

    @pytest.mark.parametrize('encoding', ['ascii', 'cp932'])
    def it_finishes_a_warm_cache_run_whose_target_module_name_is_not_encodable(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch, encoding: str
    ) -> None:
        args = _prepare_non_encodable_run_args(pytester, monkeypatch, encoding)
        pytester.runpytest_subprocess(*args)

        result = pytester.runpytest_subprocess(*args)

        assert (result.ret, 'UnicodeEncodeError' in result.stderr.str(), 'INTERNALERROR' in result.stdout.str()) == (
            pytest.ExitCode.OK,
            False,
            False,
        )
