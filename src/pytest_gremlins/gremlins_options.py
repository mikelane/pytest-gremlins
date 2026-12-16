"""Removal of this plugin's own options from the coverage pre-scan, which runs with ``-p no:gremlins``."""

from __future__ import annotations

import argparse
from collections.abc import (
    Callable,
    Mapping,
)
from functools import lru_cache
import shlex
from typing import Any

from pytest_gremlins.addopts import split_addopts

# argparse actions that never consume a value token (``help`` and ``version`` included).
_VALUE_LESS_ACTIONS = frozenset(
    {'store_true', 'store_false', 'store_const', 'append_const', 'count', 'help', 'version'}
)


class _OptionRecorder:
    """Stands in for ``pytest.Parser`` and its option group, recording each ``addoption`` call."""

    def __init__(self) -> None:
        self.options: dict[str, dict[str, object]] = {}

    def getgroup(self, *_args: object, **_kwargs: object) -> _OptionRecorder:
        return self

    def addini(self, *_args: object, **_kwargs: object) -> None:
        """Ini keys are not command-line options, so they are not recorded."""

    def addoption(self, *names: str, **kwargs: object) -> None:
        for name in _spellings_argparse_registers(names, kwargs):
            self.options[name] = kwargs


def _instantiate_action_class(names: tuple[str, ...], kwargs: Mapping[str, object]) -> argparse.Action | None:
    action = kwargs.get('action')
    if not (isinstance(action, type) and issubclass(action, argparse.Action)):
        return None
    try:
        return action(option_strings=list(names), dest='option')
    except TypeError:
        return None


def _spellings_argparse_registers(names: tuple[str, ...], kwargs: Mapping[str, object]) -> list[str]:
    """Return ``names`` plus any extra spelling the action class registers, such as ``--no-foo``."""
    instance = _instantiate_action_class(names, kwargs)
    return list(instance.option_strings) if instance is not None else list(names)


def option_takes_value(addoption_kwargs: Mapping[str, object]) -> bool:
    """Return True if argparse would consume a value token for an option registered with these kwargs.

    Example:
        >>> option_takes_value({'action': 'store_true'})
        False
        >>> option_takes_value({'action': 'append'})
        True
    """
    if addoption_kwargs.get('nargs') == 0:
        return False
    instance = _instantiate_action_class(('--option',), addoption_kwargs)
    if instance is not None:
        return instance.nargs != 0
    return addoption_kwargs.get('action', 'store') not in _VALUE_LESS_ACTIONS


def option_tables_from(
    register: Callable[[Any], None],  # any: pytest_addoption takes pytest's Parser, which this module does not import
) -> tuple[frozenset[str], frozenset[str]]:
    """Run ``register`` (a ``pytest_addoption``) against a recorder and classify what it registers.

    Returns:
        ``(value_options, flag_only_options)``.
    """
    recorder = _OptionRecorder()
    register(recorder)
    value_opts = frozenset(name for name, kwargs in recorder.options.items() if option_takes_value(kwargs))
    return value_opts, frozenset(recorder.options) - value_opts


@lru_cache(maxsize=1)
def _own_option_tables() -> tuple[frozenset[str], frozenset[str]]:
    from pytest_gremlins.plugin import pytest_addoption  # noqa: PLC0415 - plugin imports this module

    return option_tables_from(pytest_addoption)


def __getattr__(name: str) -> frozenset[str]:
    """Serve ``GREMLINS_VALUE_OPTS`` and ``GREMLINS_FLAG_ONLY_OPTS``, derived from ``pytest_addoption`` on first use."""
    if name == 'GREMLINS_VALUE_OPTS':
        return _own_option_tables()[0]
    if name == 'GREMLINS_FLAG_ONLY_OPTS':
        return _own_option_tables()[1]
    msg = f'module {__name__!r} has no attribute {name!r}'
    raise AttributeError(msg)


def addopts_without_gremlins(addopts: str) -> str:
    """Return ``addopts`` with this plugin's options removed.

    The coverage pre-scan runs ``pytest -p no:gremlins``, so these options are not
    registered there.  Left in ``PYTEST_ADDOPTS`` or the project's ``addopts``, any one
    of them is an unrecognized argument: the pre-scan exits 4, records nothing, and every
    gremlin runs the whole suite.  Value-taking options also drop their separate value arg.

    Args:
        addopts: A pytest ``addopts`` string, as written in the ini file or ``PYTEST_ADDOPTS``.

    Returns:
        ``addopts`` re-quoted with every pytest-gremlins option and its value removed.

    Example:
        >>> addopts_without_gremlins('--gremlin-report=json --import-mode=importlib')
        '--import-mode=importlib'
        >>> addopts_without_gremlins('--gremlins --gremlin-workers 4 -v')
        '-v'
    """
    value_opts, flag_only_opts = _own_option_tables()
    args = split_addopts(addopts)
    kept: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg == '--':
            kept.extend(args[index - 1 :])
            break
        name = arg.split('=', 1)[0]
        if name in value_opts:
            if '=' not in arg:
                index += 1
        elif arg not in flag_only_opts:
            kept.append(arg)
    return ' '.join(shlex.quote(arg) for arg in kept)
