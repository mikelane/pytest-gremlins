"""Entry point of the coverage pre-scan, run as ``coverage run -m pytest_gremlins.coverage.prescan_main``.

It stands in for ``-m pytest`` so the pre-scan's node ids can travel in a file named by
``--gremlins-node-ids-file`` instead of on the command line, which Windows caps at 32,767 characters (#485).
Everything else is what ``python -m pytest`` does: the arguments are pytest's own and the exit code is
pytest's. With ``--gremlins-module-record-dir=<dir>`` it also records, when the session ends, the project modules
it loaded (see :mod:`pytest_gremlins.coverage.module_record`). It writes no record for a session that did not run every
test it collected: one that ended with an exit code other than 0 or 1, or that pytest stopped early (``-x``,
``--maxfail`` or a plugin's ``session.shouldstop``). A missing record makes the run uncacheable, while a record of a
session cut short could leave out a module a later test loads.
"""

from __future__ import annotations

from collections.abc import (
    Generator,
    Sequence,
)
import contextlib
import os
import sys

import pytest

from pytest_gremlins.coverage.module_record import (
    args_without_record_dir,
    write_module_record,
)
from pytest_gremlins.node_id_args import args_with_node_ids_from_file

_FINISHED_EXIT_CODES = frozenset({pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED})


class SessionEnd:
    """A plugin that notes whether the session ran every test it collected, and what was on ``sys.path`` meanwhile.

    ``import_path`` is read once collection ends and around each test's call, after its fixtures were set up and
    before they are undone, because ``monkeypatch.syspath_prepend`` leaves no trace once the test is over.
    """

    def __init__(self) -> None:
        self.ran_every_test = False
        self.import_path: set[str] = set()
        self._last_seen: list[str] = []
        self._holds_a_relative_entry = False

    @pytest.hookimpl(trylast=True)
    def pytest_collection_finish(self) -> None:
        """Note the import path the collected files left behind."""
        self._note_the_import_path()

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(self) -> Generator[None]:
        """Note the import path the test's fixtures set up, and the one its body leaves."""
        self._note_the_import_path()
        yield
        self._note_the_import_path()

    def _note_the_import_path(self) -> None:
        # A relative entry stands for another directory once the working directory changes.
        if sys.path == self._last_seen and not self._holds_a_relative_entry:
            return
        self._last_seen = list(sys.path)
        self._holds_a_relative_entry = not all(os.path.isabs(str(entry)) for entry in sys.path)  # noqa: PTH117
        # The working directory a relative entry starts at may be gone.
        with contextlib.suppress(OSError):
            self.import_path.update(os.path.abspath(str(entry)) for entry in sys.path)  # noqa: PTH100

    @pytest.hookimpl(trylast=True)
    def pytest_sessionfinish(self, session: pytest.Session) -> None:
        """Note the session ran every test unless pytest stopped it early."""
        self.ran_every_test = not (session.shouldstop or session.shouldfail)


def main(argv: Sequence[str] | None = None) -> int:
    """Run pytest on ``argv`` (default: ``sys.argv[1:]``) plus the node ids from the file it names.

    Args:
        argv: Arguments for pytest, possibly with ``--gremlins-node-ids-file=<path>`` and
            ``--gremlins-module-record-dir=<dir>``.

    Returns:
        pytest's exit code.
    """
    arguments, record_dir = args_without_record_dir(sys.argv[1:] if argv is None else argv)
    session_end = SessionEnd()
    exit_code = int(pytest.main(args_with_node_ids_from_file(arguments), plugins=[session_end]))
    if record_dir is not None and exit_code in _FINISHED_EXIT_CODES and session_end.ran_every_test:
        write_module_record(record_dir, sys.modules, session_end.import_path)
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
