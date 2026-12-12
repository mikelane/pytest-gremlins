"""The ``@override`` shim adds no runtime dependency and leaves the decorated method untouched (#1147)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from pytest_gremlins._typing_compat import override


@pytest.mark.small
class DescribeOverrideShim:
    def it_returns_the_decorated_method_unchanged(self) -> None:
        class Base:
            def run(self) -> int:
                return 1

        class Child(Base):
            @override
            def run(self) -> int:
                return 2

        assert Child().run() == 2
        assert Child.run.__name__ == 'run'


@pytest.mark.medium
class DescribeOverrideShimDependencies:
    def it_imports_without_typing_extensions_at_runtime(self) -> None:
        code = (
            'import sys\n'
            'sys.modules["typing_extensions"] = None\n'
            'from pytest_gremlins._typing_compat import override\n'
            'def f(): pass\n'
            'assert override(f) is f\n'
        )
        result = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=False)

        assert result.returncode == 0, result.stderr
