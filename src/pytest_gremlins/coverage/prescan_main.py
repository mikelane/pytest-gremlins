"""Entry point of the coverage pre-scan, run as ``coverage run -m pytest_gremlins.coverage.prescan_main``.

It stands in for ``-m pytest`` so the pre-scan's node ids can travel in a file named by
``--gremlins-node-ids-file`` instead of on the command line, which Windows caps at 32,767 characters (#485).
Everything else is what ``python -m pytest`` does: the arguments are pytest's own and the exit code is
pytest's. With ``--gremlins-module-record-dir=<dir>`` it also records, when the session ends, the project modules
it loaded (see :mod:`pytest_gremlins.coverage.module_record`).
"""

from __future__ import annotations

from collections.abc import Sequence
import sys

import pytest

from pytest_gremlins.coverage.module_record import (
    args_without_record_dir,
    write_module_record,
)
from pytest_gremlins.node_id_args import args_with_node_ids_from_file


def main(argv: Sequence[str] | None = None) -> int:
    """Run pytest on ``argv`` (default: ``sys.argv[1:]``) plus the node ids from the file it names.

    Args:
        argv: Arguments for pytest, possibly with ``--gremlins-node-ids-file=<path>`` and
            ``--gremlins-module-record-dir=<dir>``.

    Returns:
        pytest's exit code.
    """
    arguments, record_dir = args_without_record_dir(sys.argv[1:] if argv is None else argv)
    exit_code = int(pytest.main(args_with_node_ids_from_file(arguments)))
    if record_dir is not None:
        write_module_record(record_dir, sys.modules)
    return exit_code


if __name__ == '__main__':
    sys.exit(main())
