"""Tests for the OperatorRegistry."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING
import warnings

import pytest

from pytest_gremlins.operators.protocol import GremlinOperator
from pytest_gremlins.operators.registry import OperatorRegistry

if TYPE_CHECKING:
    import ast


@pytest.mark.small
class FakeOperator:
    """A fake operator for testing the registry."""

    @property
    def name(self) -> str:
        return 'fake'

    @property
    def description(self) -> str:
        return 'A fake operator for testing'

    def can_mutate(self, node: ast.AST) -> bool:  # noqa: ARG002
        return False

    def mutate(self, node: ast.AST) -> list[ast.AST]:  # noqa: ARG002
        return []


@pytest.mark.small
class AnotherFakeOperator:
    """Another fake operator for testing."""

    @property
    def name(self) -> str:
        return 'another_fake'

    @property
    def description(self) -> str:
        return 'Another fake operator'

    def can_mutate(self, node: ast.AST) -> bool:  # noqa: ARG002
        return False

    def mutate(self, node: ast.AST) -> list[ast.AST]:  # noqa: ARG002
        return []


@pytest.mark.small
class DescribeOperatorRegistry:
    """Test the OperatorRegistry class."""

    def it_register_adds_operator_to_registry(self) -> None:
        registry = OperatorRegistry()

        registry.register(FakeOperator)

        assert 'fake' in registry.available()

    def it_register_uses_explicit_name_when_provided(self) -> None:
        registry = OperatorRegistry()

        registry.register(FakeOperator, name='custom_name')

        assert 'custom_name' in registry.available()
        assert 'fake' not in registry.available()

    def it_returns_operator_instance(self) -> None:
        registry = OperatorRegistry()
        registry.register(FakeOperator)

        operator = registry.get('fake')

        assert isinstance(operator, FakeOperator)
        assert isinstance(operator, GremlinOperator)

    def it_raises_key_error_for_unknown_operator(self) -> None:
        registry = OperatorRegistry()

        with pytest.raises(KeyError, match='unknown'):
            registry.get('unknown')

    def it_returns_all_registered_operators(self) -> None:
        registry = OperatorRegistry()
        registry.register(FakeOperator)
        registry.register(AnotherFakeOperator)

        operators = registry.get_all()

        assert len(operators) == 2
        names = [op.name for op in operators]
        assert 'fake' in names
        assert 'another_fake' in names

    @pytest.mark.parametrize('error_type', [ImportError, ValueError, RuntimeError])
    @pytest.mark.parametrize('enabled', [None, ['fake', 'broken', 'another_fake']])
    def it_skips_an_operator_whose_constructor_raises(
        self, error_type: type[Exception], enabled: list[str] | None
    ) -> None:
        class BrokenOperator(FakeOperator):
            def __init__(self) -> None:
                raise error_type('missing optional dependency')

        registry = OperatorRegistry()
        registry.register(BrokenOperator, name='broken')
        registry.register(FakeOperator)
        registry.register(AnotherFakeOperator)

        with pytest.warns(UserWarning, match=f'broken.*{error_type.__name__}.*missing optional dependency') as caught:
            operators = registry.get_all(enabled=enabled)

        assert [operator.name for operator in operators] == ['fake', 'another_fake']
        assert len(caught) == 1
        assert caught[0].filename == __file__

    def it_does_not_construct_a_disabled_broken_operator(self) -> None:
        class BrokenOperator(FakeOperator):
            def __init__(self) -> None:
                raise ImportError('missing optional dependency')

        registry = OperatorRegistry()
        registry.register(BrokenOperator, name='broken')
        registry.register(FakeOperator)

        assert [operator.name for operator in registry.get_all(enabled=['fake'])] == ['fake']

    def it_returns_an_empty_list_when_every_selected_constructor_fails(self) -> None:
        class BrokenOperator(FakeOperator):
            def __init__(self) -> None:
                raise ImportError('missing optional dependency')

        registry = OperatorRegistry()
        registry.register(BrokenOperator, name='broken')

        with pytest.warns(UserWarning, match="Operator 'broken'"):
            assert registry.get_all() == []

    @pytest.mark.parametrize('error_type', [KeyboardInterrupt, SystemExit])
    def it_propagates_base_exceptions_from_constructors(self, error_type: type[BaseException]) -> None:
        class InterruptedOperator(FakeOperator):
            def __init__(self) -> None:
                raise error_type('stop')

        registry = OperatorRegistry()
        registry.register(InterruptedOperator, name='interrupted')

        with pytest.raises(error_type, match='stop'):
            registry.get_all()

    def it_lets_a_warning_raised_as_an_error_propagate_from_a_constructor(self) -> None:
        class EscalatedOperator(FakeOperator):
            def __init__(self) -> None:
                warnings.warn('deprecated', DeprecationWarning, stacklevel=2)

        registry = OperatorRegistry()
        registry.register(EscalatedOperator, name='escalated')

        with warnings.catch_warnings():
            warnings.simplefilter('error', DeprecationWarning)
            with pytest.raises(DeprecationWarning, match='deprecated'):
                registry.get_all()

    def it_raises_the_constructor_error_when_get_requests_a_single_operator(self) -> None:
        class BrokenOperator(FakeOperator):
            def __init__(self) -> None:
                raise ImportError('missing optional dependency')

        registry = OperatorRegistry()
        registry.register(BrokenOperator, name='broken')

        with pytest.raises(ImportError, match='missing optional dependency'):
            registry.get('broken')

    def it_retries_a_constructor_on_a_later_call(self, monkeypatch: pytest.MonkeyPatch) -> None:
        class RecoveringOperator(FakeOperator):
            def __init__(self) -> None:
                raise ImportError('missing optional dependency')

        registry = OperatorRegistry()
        registry.register(RecoveringOperator, name='recovering')

        with pytest.warns(UserWarning, match="Operator 'recovering'"):
            assert registry.get_all() == []

        monkeypatch.setattr(RecoveringOperator, '__init__', lambda _self: None)

        assert [type(operator) for operator in registry.get_all()] == [RecoveringOperator]

    def it_names_the_class_path_in_the_warning(self) -> None:
        class BrokenOperator(FakeOperator):
            def __init__(self) -> None:
                raise ImportError('missing optional dependency')

        registry = OperatorRegistry()
        registry.register(BrokenOperator, name='broken')

        class_path = f'{BrokenOperator.__module__}.{BrokenOperator.__qualname__}'

        with pytest.warns(UserWarning, match=re.escape(class_path)):
            registry.get_all()

    def it_falls_back_to_the_exception_repr_when_its_message_is_empty(self) -> None:
        class BrokenOperator(FakeOperator):
            def __init__(self) -> None:
                raise RuntimeError

        registry = OperatorRegistry()
        registry.register(BrokenOperator, name='broken')

        with pytest.warns(UserWarning, match=r'RuntimeError: RuntimeError\(\)'):
            registry.get_all()

    def it_returns_only_specified_operators_when_enabled_filter_set(self) -> None:
        registry = OperatorRegistry()
        registry.register(FakeOperator)
        registry.register(AnotherFakeOperator)

        operators = registry.get_all(enabled=['fake'])

        assert len(operators) == 1
        assert operators[0].name == 'fake'

    def it_preserves_enabled_order(self) -> None:
        registry = OperatorRegistry()
        registry.register(FakeOperator)
        registry.register(AnotherFakeOperator)

        operators = registry.get_all(enabled=['another_fake', 'fake'])

        names = [op.name for op in operators]
        assert names == ['another_fake', 'fake']

    def it_ignores_unknown_operators_in_enabled_list(self) -> None:
        registry = OperatorRegistry()
        registry.register(FakeOperator)

        with pytest.warns(UserWarning, match="Unknown operator 'unknown' requested"):
            operators = registry.get_all(enabled=['fake', 'unknown'])

        assert len(operators) == 1
        assert operators[0].name == 'fake'

    def it_emits_warning_for_unknown_operators(self) -> None:
        registry = OperatorRegistry()
        registry.register(FakeOperator)

        with pytest.warns(UserWarning, match="Unknown operator 'unknown_op' requested"):
            registry.get_all(enabled=['fake', 'unknown_op'])

    def it_returns_list_of_registered_names(self) -> None:
        registry = OperatorRegistry()
        registry.register(FakeOperator)
        registry.register(AnotherFakeOperator)

        available = registry.available()

        assert 'fake' in available
        assert 'another_fake' in available

    def it_returns_empty_available_from_empty_registry(self) -> None:
        registry = OperatorRegistry()

        assert registry.available() == []

    def it_register_overwrites_existing_operator_with_same_name(self) -> None:
        """Registering a second operator under the same name silently replaces the first."""
        registry = OperatorRegistry()

        class FirstOp:
            @property
            def name(self) -> str:
                return 'my_op'

            @property
            def description(self) -> str:
                return 'First op'

            def can_mutate(self, node: ast.AST) -> bool:  # noqa: ARG002
                return False

            def mutate(self, node: ast.AST) -> list[ast.AST]:  # noqa: ARG002
                return []

        class SecondOp:
            @property
            def name(self) -> str:
                return 'my_op'

            @property
            def description(self) -> str:
                return 'Second op'

            def can_mutate(self, node: ast.AST) -> bool:  # noqa: ARG002
                return False

            def mutate(self, node: ast.AST) -> list[ast.AST]:  # noqa: ARG002
                return []

        registry.register(FirstOp)
        registry.register(SecondOp)

        assert isinstance(registry.get('my_op'), SecondOp)

    def it_register_decorator_without_explicit_name_uses_operator_name_property(self) -> None:
        """@registry.register_decorator() with no arg uses the operator's .name property as the key."""
        registry = OperatorRegistry()

        @registry.register_decorator()
        class NamedOp:
            @property
            def name(self) -> str:
                return 'from_property'

            @property
            def description(self) -> str:
                return 'Uses name property'

            def can_mutate(self, node: ast.AST) -> bool:  # noqa: ARG002
                return False

            def mutate(self, node: ast.AST) -> list[ast.AST]:  # noqa: ARG002
                return []

        assert 'from_property' in registry.available()
        assert isinstance(registry.get('from_property'), NamedOp)

    def it_get_all_with_empty_enabled_list_returns_empty(self) -> None:
        """get_all(enabled=[]) returns []."""
        registry = OperatorRegistry()
        registry.register(FakeOperator)
        registry.register(AnotherFakeOperator)

        operators = registry.get_all(enabled=[])

        assert operators == []

    def it_register_as_decorator(self) -> None:
        registry = OperatorRegistry()

        @registry.register_decorator('decorated')
        class DecoratedOperator:
            @property
            def name(self) -> str:
                return 'decorated'

            @property
            def description(self) -> str:
                return 'Decorated operator'

            def can_mutate(self, node: ast.AST) -> bool:  # noqa: ARG002
                return False

            def mutate(self, node: ast.AST) -> list[ast.AST]:  # noqa: ARG002
                return []

        assert 'decorated' in registry.available()
        assert isinstance(registry.get('decorated'), DecoratedOperator)
