"""Adversarial probes for operator selection on the controller (#789)."""

from __future__ import annotations

import textwrap

from packaging.version import Version
import pytest

from tests.plugin.test_operator_entry_points import (
    _output,
    _run,
    _write_project,
)

WARNING_CONSTRUCTOR = textwrap.dedent(
    """
    import ast
    import warnings
    from pytest_gremlins.instrumentation.transformer import get_default_registry


    class ChattyOperator:
        name = 'chatty'
        description = 'warns while constructing'

        def __init__(self):
            warnings.warn('chatty uses an old api', DeprecationWarning, stacklevel=2)

        def can_mutate(self, node):
            return False

        def mutate(self, node):
            return []


    get_default_registry().register(ChattyOperator, name='chatty')
    """
)

BREAK_EVERY_BUILT_IN = textwrap.dedent(
    """
    from pytest_gremlins.instrumentation.transformer import get_default_registry


    class Broken:
        def __init__(self):
            raise RuntimeError('broken on purpose')


    _registry = get_default_registry()
    for _name in _registry.available():
        _registry.register(Broken, name=_name)
    """
)

CONFTEST_WARNING_CONSTRUCTOR = textwrap.dedent(
    """
    import warnings
    from pytest_gremlins.instrumentation.transformer import get_default_registry


    class ConftestChattyOperator:
        name = 'chatty'
        description = 'warns from this conftest while constructing'

        def __init__(self):
            warnings.warn('chatty uses an old api', DeprecationWarning, stacklevel=1)

        def can_mutate(self, node):
            return False

        def mutate(self, node):
            return []


    get_default_registry().register(ConftestChattyOperator, name='chatty')
    """
)

OPERATOR_WARNING_SUBCLASS_CONSTRUCTOR = textwrap.dedent(
    """
    import warnings
    from pytest_gremlins.instrumentation.transformer import get_default_registry
    from pytest_gremlins.operators import GremlinOperatorWarning


    class NoticeWarning(GremlinOperatorWarning):
        pass


    class NoticeOperator:
        name = 'notice'
        description = 'works, but warns a GremlinOperatorWarning subclass while constructing'

        def __init__(self):
            warnings.warn('notice operator is experimental', NoticeWarning, stacklevel=1)

        def can_mutate(self, node):
            return False

        def mutate(self, node):
            return []


    get_default_registry().register(NoticeOperator, name='notice')
    """
)

requires_configure_time_warning_filters = pytest.mark.skipif(
    Version(pytest.__version__).release < (9, 2),
    reason='pytest applies -W and filterwarnings during pytest_configure only from 9.2.0',
)


@pytest.mark.medium
class DescribeOperatorSelectionProbes:
    def it_keeps_an_operator_constructor_deprecation_warning_under_its_own_category(
        self, pytester: pytest.Pytester
    ) -> None:
        _write_project(pytester, conftest_extra=WARNING_CONSTRUCTOR)

        result = _run(pytester, '--gremlin-operators=chatty,comparison', '-W', 'ignore::DeprecationWarning')

        assert 'GremlinOperatorWarning: chatty uses an old api' not in _output(result)

    @requires_configure_time_warning_filters
    def it_still_reports_an_operator_constructor_deprecation_warning_as_a_deprecation_warning(
        self, pytester: pytest.Pytester
    ) -> None:
        _write_project(pytester, conftest_extra=WARNING_CONSTRUCTOR)

        result = _run(pytester, '--gremlin-operators=chatty,comparison')

        assert 'DeprecationWarning: chatty uses an old api' in _output(result)

    def it_words_the_reasons_for_a_stopped_run_without_saying_ignoring(self, pytester: pytest.Pytester) -> None:
        _write_project(pytester, conftest_extra=BREAK_EVERY_BUILT_IN)

        result = _run(pytester)

        assert 'ignoring' not in ''.join(result.errlines)

    def it_stops_with_a_usage_error_when_every_built_in_is_broken(self, pytester: pytest.Pytester) -> None:
        _write_project(pytester, conftest_extra=BREAK_EVERY_BUILT_IN)

        result = _run(pytester)

        assert result.ret == pytest.ExitCode.USAGE_ERROR
        assert 'No operator could be used' in _output(result)

    def it_stops_with_a_usage_error_under_xdist_when_every_built_in_is_broken(self, pytester: pytest.Pytester) -> None:
        pytest.importorskip('xdist')
        _write_project(pytester, conftest_extra=BREAK_EVERY_BUILT_IN)

        result = _run(pytester, '-n', '2')

        assert result.ret == pytest.ExitCode.USAGE_ERROR
        assert 'No operator could be used' in _output(result)

    def it_stops_with_a_usage_error_when_only_unknown_names_are_selected(self, pytester: pytest.Pytester) -> None:
        _write_project(pytester)

        result = _run(pytester, '--gremlin-operators=nosuchop')

        assert result.ret == pytest.ExitCode.USAGE_ERROR

    def it_finishes_the_run_when_a_working_operator_warns_and_operator_warnings_are_errors(
        self, pytester: pytest.Pytester
    ) -> None:
        _write_project(
            pytester,
            conftest_extra=WARNING_CONSTRUCTOR,
            pyproject=(
                '[tool.pytest.ini_options]\n'
                'filterwarnings = ["error::pytest_gremlins.operators.GremlinOperatorWarning"]\n'
            ),
        )

        result = _run(pytester, '--gremlin-operators=chatty,comparison')

        assert result.ret == pytest.ExitCode.OK

    def it_ignores_pythonwarnings_for_constructor_failures(
        self, pytester: pytest.Pytester, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        conftest = (
            '\nfrom pytest_gremlins.instrumentation.transformer import get_default_registry\n'
            '\n\nclass BrokenOperator:\n    def __init__(self):\n        raise ImportError("missing")\n\n\n'
            "get_default_registry().register(BrokenOperator, name='broken-constructor')\n"
        )
        _write_project(pytester, conftest_extra=conftest)
        monkeypatch.setenv('PYTHONWARNINGS', 'error::UserWarning')

        result = _run(pytester, '--gremlin-operators=broken-constructor,comparison')

        assert result.ret == pytest.ExitCode.OK
        assert 'GremlinOperatorWarning' in _output(result)

    def it_lets_a_module_scoped_filter_hide_an_operator_constructor_warning(self, pytester: pytest.Pytester) -> None:
        _write_project(pytester, conftest_extra=CONFTEST_WARNING_CONSTRUCTOR)

        result = _run(pytester, '--gremlin-operators=chatty,comparison', '-W', 'ignore::DeprecationWarning:conftest')

        assert result.ret == pytest.ExitCode.OK
        assert 'chatty uses an old api' not in _output(result)

    @requires_configure_time_warning_filters
    def it_stops_the_run_when_a_working_operators_constructor_warning_is_made_an_error(
        self, pytester: pytest.Pytester
    ) -> None:
        _write_project(
            pytester,
            conftest_extra=WARNING_CONSTRUCTOR,
            pyproject='[tool.pytest.ini_options]\nfilterwarnings = ["error::DeprecationWarning"]\n',
        )

        result = _run(pytester, '--gremlin-operators=chatty,comparison')

        assert result.ret != pytest.ExitCode.OK
        assert "Operator 'chatty' could not be instantiated" not in _output(result)

    def it_keeps_the_category_of_a_working_operators_gremlin_operator_warning_subclass(
        self, pytester: pytest.Pytester
    ) -> None:
        _write_project(pytester, conftest_extra=OPERATOR_WARNING_SUBCLASS_CONSTRUCTOR)

        result = _run(pytester, '--gremlin-operators=notice,comparison')

        assert result.ret == pytest.ExitCode.OK
        assert 'NoticeWarning: notice operator is experimental' in _output(result)
