"""pytest plugin for gremlin mutation testing.

This module provides the pytest plugin hooks that integrate mutation testing
into the pytest test runner.
"""

from __future__ import annotations

import argparse
import ast
import base64
import collections.abc
from concurrent.futures import (
    FIRST_COMPLETED,
    wait,
)
import contextlib
from dataclasses import (
    dataclass,
    field,
)
from dataclasses import replace as dataclass_replace
import difflib
from enum import Enum
import fnmatch
import functools
import importlib.machinery
import importlib.util
import inspect
from itertools import pairwise
import json
import logging
import math
import os
from pathlib import Path
import pickle  # nosec B403 - only pickles the instrumented tree for its own subprocess; nothing is unpickled here
import re
import shlex
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import tokenize
from typing import (
    TYPE_CHECKING,
    Protocol,
)
import warnings
import zlib

from coverage.exceptions import CoverageException
import pytest

from pytest_gremlins import (
    node_id_args,
    process_tree,
)
from pytest_gremlins.addopts import inherited_addopts_tokens
from pytest_gremlins.argument_files import expand_argument_files
from pytest_gremlins.cache.hasher import ContentHasher
from pytest_gremlins.cache.incremental import (
    NO_RERUNS,
    IncrementalCache,
    RerunBudget,
    subprocess_optimize_level,
)
from pytest_gremlins.cache.periodic_flush import (
    FLUSH_EVERY_SECONDS,
    PeriodicFlusher,
)
from pytest_gremlins.config import (
    DEFAULT_PRESCAN_WORKERS,
    MAX_PRESCAN_WORKERS,
    MAX_TIMEOUT_SECONDS,
    VALID_REPORT_FORMATS,
    GremlinConfig,
    discover_by_importlib_metadata,
    discover_by_project_name,
    discover_by_setup_cfg,
    discover_source_paths,
    load_config,
    merge_configs,
)
from pytest_gremlins.control_run import (
    UNATTRIBUTABLE_MARKER,
    ControlRunOutcome,
    UnmutatedRunOutcome,
    build_diagnostic,
)
from pytest_gremlins.coverage import (
    CoverageCollector,
    PrioritizedSelector,
    TestSelector,
)
from pytest_gremlins.coverage.context_plugin import GremlinContextPlugin
from pytest_gremlins.coverage.module_record import (
    RECORD_DIR_OPTION,
    read_import_path_records,
    read_module_records,
)
from pytest_gremlins.coverage.nodeid_markers import strip_marker_suffix
from pytest_gremlins.coverage.prescan_shards import split_into_shards
from pytest_gremlins.coverage.sharded_prescan import run_sharded_prescan
from pytest_gremlins.gremlins_options import addopts_without_gremlins
from pytest_gremlins.instrumentation import origin_finder
from pytest_gremlins.instrumentation.origin_finder import (
    file_identity,
    normalize_origin,
)
from pytest_gremlins.instrumentation.spawn_hook import (
    SOURCES_FILE_ENV_VAR,
    write_spawn_hook,
)
from pytest_gremlins.instrumentation.switcher import ACTIVE_GREMLIN_ENV_VAR
from pytest_gremlins.instrumentation.transformer import (
    get_default_registry,
    gremlin_file_prefix,
    transform_source,
)
from pytest_gremlins.node_id_file import command_with_node_ids_file
from pytest_gremlins.notices import (
    NOTICE_PREFIX,
    PACKAGE_LOGGER_NAME,
    TERMINAL_NOTICE,
    TerminalNoticeHandler,
    neutralize_control_characters,
)
from pytest_gremlins.operators.entry_points import (
    GremlinEntryPointWarning,
    discard_warning,
    load_entry_point_operators,
)
from pytest_gremlins.operators.registry import GremlinOperatorWarning
from pytest_gremlins.parallel.aggregator import ResultAggregator
from pytest_gremlins.parallel.batch_executor import (
    BatchExecutor,
    CommandGroup,
)
from pytest_gremlins.parallel.exit_codes import GREMLIN_COLLECTION_FAILED_EXIT_CODE
from pytest_gremlins.parallel.lightweight import (
    LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE,
)
from pytest_gremlins.parallel.pool import (
    WATCHDOG_TICK_SECONDS,
    WorkerPool,
)
from pytest_gremlins.parallel.run_temp import (
    RunRootUnavailableError,
    required_run_root,
    run_root_env,
    session_run_root,
)
from pytest_gremlins.reporting.console import (
    completeness_gate_line,
    errored_gremlin_lines,
    evaluation_lines,
)
from pytest_gremlins.reporting.html import (
    HtmlReporter,
    resolve_html_output_path,
)
from pytest_gremlins.reporting.json_reporter import JsonReporter
from pytest_gremlins.reporting.results import (
    COVERAGE_TIMEOUT_RAISE_ADVICE,
    GremlinResult,
    GremlinResultStatus,
    limit_advice,
    limit_is_capped,
    scaled_limit_note,
)
from pytest_gremlins.reporting.score import MutationScore
from pytest_gremlins.reporting.sonarqube_export import SonarQubeExporter
from pytest_gremlins.reporting.stryker_export import StrykerExporter
from pytest_gremlins.rerun_options import (
    RerunIniResolution,
    baseline_rerun_warning,
    mutant_timeout_for_items,
    rerun_cache_settings,
    rerun_ini_as_gremlin_runs_read,
    rerun_keys_set_in,
    rerun_options_in,
    resolve_rerun_ini,
    scaled_mutant_timeout,
    session_rerun_backoff_factor,
    session_rerun_budget,
    unforwarded_rerun_key_warning,
)
from pytest_gremlins.rootdir_mismatch import (
    argument_file_mismatch_message,
    argument_files_only_the_session_can_read,
    node_id_mismatch_message,
    node_ids_that_do_not_resolve,
)
from pytest_gremlins.slow_tests import slow_baseline_warning
from pytest_gremlins.verdicts import (
    _build_test_command,
    _cache_row_from_result,
    _collect_unmutated,
    _confirm_kill,
    _confirm_pooled_result,
    _immediate_result_if_pardoned,
    _immediate_result_if_selection_unrunnable,
    _is_cacheable,
    _launch_failure_result,
    _node_ids_write_failure_output,
    _prefill_collection_kill_confirmations,
    _result_from_cached_row,
    _result_from_worker,
    _test_gremlin,
    pooled_verdict_is_final,
)
from pytest_gremlins.xdist_options import (
    addopts_without_xdist,
    env_with_stripped_addopts,
)

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterable,
        Mapping,
        Sequence,
    )
    from collections.abc import Set as AbstractSet
    from concurrent.futures import Future
    from contextlib import AbstractContextManager

    import coverage

    from pytest_gremlins.instrumentation.gremlin import Gremlin
    from pytest_gremlins.operators import GremlinOperator
    from pytest_gremlins.operators.registry import OperatorRegistry
    from pytest_gremlins.parallel.pool import WorkerResult
    from pytest_gremlins.recording import ResultRecorder


DEFAULT_TEST_FILE_PATTERNS = ('test_*.py', '*_test.py')
_XDIST_AVAILABLE = importlib.util.find_spec('xdist') is not None


logger = logging.getLogger(__name__)

_USAGE_ERROR_EXIT_CODE = pytest.ExitCode.USAGE_ERROR

GREMLIN_SOURCES_ENV_VAR = SOURCES_FILE_ENV_VAR


def _read_int_option(option: object, dest: str) -> int | None:
    """Return the int argparse stored under ``dest``, or ``None`` when the flag was absent or holds anything else."""
    value = getattr(option, dest, None)
    return value if isinstance(value, int) else None


def _read_float_option(option: object, dest: str) -> float | None:
    """Return the number argparse stored under ``dest``, or ``None`` when the flag was absent or holds anything else."""
    value = getattr(option, dest, None)
    return value if isinstance(value, (int, float)) else None


def _get_rootdir(config: pytest.Config) -> Path:
    """Return the rootdir of the pytest session as a Path."""
    return config.rootpath


class CoverageMode(Enum):
    """Coverage collection strategy for mutation testing.

    Attributes:
        PIGGYBACK: Reuse pytest-cov's coverage data (``--cov`` is active).
            No separate pre-scan subprocess; tests run once.
        PRIVATE: Run gremlins' own inline coverage collection.
            No ``--cov`` in the session; no ``.coverage`` file created in rootdir.
    """

    PIGGYBACK = 'piggyback'
    PRIVATE = 'private'


def _detect_coverage_mode(config: pytest.Config) -> CoverageMode:
    """Determine which coverage collection strategy to use.

    Returns PIGGYBACK when pytest-cov's ``_cov`` plugin is registered (i.e.
    the user passed ``--cov``).  Returns PRIVATE otherwise so that gremlins
    manages its own inline coverage without touching ``rootdir/.coverage``.

    Args:
        config: The pytest config object.

    Returns:
        ``CoverageMode.PIGGYBACK`` if ``--cov`` is active, else ``CoverageMode.PRIVATE``.

    Examples:
        >>> from unittest.mock import MagicMock
        >>> config = MagicMock()
        >>> config.pluginmanager.get_plugin.return_value = None
        >>> _detect_coverage_mode(config)
        <CoverageMode.PRIVATE: 'private'>
    """
    cov_plugin = config.pluginmanager.get_plugin('_cov')
    if cov_plugin is not None:
        return CoverageMode.PIGGYBACK
    return CoverageMode.PRIVATE


DEFAULT_COVERAGE_TIMEOUT_SECONDS = 120
DEFAULT_MUTANT_TIMEOUT_SECONDS = 30
DEFAULT_BATCH_SIZE = 10
DEFAULT_REPORT_FORMATS: tuple[str, ...] = ('console',)


class CoveragePrescanTimeoutError(Exception):
    """Raised when the coverage pre-scan subprocess exceeds its time limit (issue #503)."""

    def __init__(self, seconds: int) -> None:
        super().__init__(f'coverage pre-scan exceeded {seconds}s')
        self.seconds = seconds


class CoveragePrescanLaunchError(Exception):
    """Raised when the operating system cannot start the coverage pre-scan subprocess (issue #485)."""

    def __init__(self, cause: OSError) -> None:
        super().__init__(f'coverage pre-scan could not start ({cause})')
        self.cause = cause


@dataclass(frozen=True)
class GateOutcome:
    """What one exit-status gate decided (issue #1204).

    ``terminal_line`` is the line the terminal summary prints, if the gate prints one. ``failure_message`` is what a
    failing gate says on stderr, where pytest writes the message of the ``pytest.exit`` that used to fail the run.
    """

    terminal_line: str | None
    failure_message: str | None
    failed: bool
    emphasized: bool = False


@dataclass(frozen=True)
class _CacheKeyInputs:
    """What the incremental cache's keys are computed from, kept until the coverage pre-scan has run (#1302).

    See :func:`_hash_sources_and_tests_for_cache` for what each field means.
    """

    source_files: dict[str, str]
    rootdir: Path
    test_file_patterns: tuple[str, ...] = DEFAULT_TEST_FILE_PATTERNS
    import_search_directories: tuple[Path, ...] = ()
    import_finders: tuple[object, ...] = ()
    plugin_modules: tuple[str, ...] = ()
    prescan_import_path: tuple[Path, ...] = ()


@dataclass
class GremlinSession:
    """Session state for mutation testing.

    Attributes:
        enabled: Whether mutation testing is enabled.
        operators: List of operators to use for mutation.
        report_formats: List of report formats (console, html, json, stryker, sonarqube).
        gremlins: All gremlins found in the source code.
        results: Results from testing each gremlin.
        source_files: Mapping of file paths to their source code.
        test_files: List of test file paths that were collected.
        instrumented_dir: Temporary directory containing instrumented source files.
        coverage_collector: Collects coverage data per-test.
        test_selector: Selects tests based on coverage data.
        prioritized_selector: Selects tests ordered by specificity (most specific first).
        test_node_ids: Maps test names to their pytest node IDs.
        total_tests: Total number of tests collected.
        cache_enabled: Whether incremental caching is enabled.
        cache: The incremental cache instance (if caching is enabled).
        source_hashes: Content hashes for source files.
        test_hashes: Content hashes for test files, keyed by the file part of their normalized node ids.
        cache_key_inputs: What the cache keys are computed from once the coverage pre-scan has run.
        cache_hits: Number of cache hits in this session.
        cache_misses: Number of cache misses in this session.
        parallel_enabled: Whether parallel execution is enabled.
        parallel_workers: Number of parallel workers (None = CPU count).
        batch_enabled: Whether batch execution mode is enabled.
        batch_size: Number of gremlins per batch in batch mode.
        load_failures_attributable: ``False`` once the unmutated control run failed to load the suite
            in the gremlin subprocess; load failures then say nothing about a mutant (issue #550).
        unmutated_load_checks: Memo of unmutated ``--collect-only`` results keyed by the ordered node ids
            (pytest collects them in command order, and loading can depend on it), so a selection
            shared by many gremlins is checked once.
        unmutated_timeout_checks: Memo of unmutated timed runs keyed by the ordered node ids, so a
            selection shared by many timed-out gremlins is run once (issue #565).
        xdist_item_ids: Test node IDs captured from the first xdist worker after
            collection finishes.  ``None`` until the hook fires; ``[]`` if the
            worker collected nothing.
        coverage_mode: Whether to reuse pytest-cov's coverage (PIGGYBACK) or
            rely on the coverage pre-scan subprocess (PRIVATE).
        exclude_patterns: Glob patterns from ``[tool.pytest-gremlins] exclude``
            used to skip matching files during source discovery.
        test_name_to_node_ids: Reverse index mapping bare function names to
            their full pytest node IDs.  Built at session setup for O(1)
            lookup when resolving coverage contexts.
        coverage_timeout: Seconds the coverage pre-scan may run before it is
            abandoned and coverage-guided test selection is disabled (issue #503).
            Like ``mutant_timeout``, it is the configured limit scaled by the session's
            pytest-rerunfailures budget (issue #673).
        coverage_attempt_timeout: The configured pre-scan limit before scaling, or ``None``
            when the session does not know it (a hand-built session).
        prescan_workers: How many serial processes the coverage pre-scan is sharded across (issue #527);
            1 runs it as a single process.
        mutant_timeout: Seconds one gremlin's test run may take before the gremlin
            is reported as a timeout.  This is the configured limit already scaled by the
            session's pytest-rerunfailures budget (issue #655), so the timeout warning and the
            cache key see the effective value.
        mutant_attempt_timeout: The configured per-gremlin limit before scaling, or ``None``
            when the session does not know it (a hand-built session).
        terminal_notices: Lines for the terminal summary, written directly rather than through
            ``logging`` (which pytest captures) or ``warnings.warn`` (which ``filterwarnings = error``
            turns into a crash).  Add one with :func:`_queue_terminal_notice`.
        skipped_files: Target files dropped because instrumentation raised, mapped to the
            ``ExceptionType: message`` that dropped them (issue #638).
        preserved_addopts: The project's pytest ``addopts`` with pytest-cov flags
            stripped (see :func:`_addopts_without_cov`), threaded into the subprocess
            runs as ``-o addopts=<...>`` so collection-affecting options such as
            ``--import-mode=importlib`` survive (issue #424).  ``''`` clears all addopts.
            xdist options are left intact here; the coverage pre-scan and every per-gremlin
            run strip them (see :func:`pytest_gremlins.xdist_options.addopts_without_xdist`).
        doctest_ini_overrides: The session's resolved doctest ini values as ``-o key=value`` argument pairs,
            passed as top-level arguments because pytest before 9.1 ignores a ``-o`` nested in ``addopts`` (#719).
        selection_hook: Called once the baseline is green and the gremlins are known, before the pre-scan, so
            :mod:`pytest_gremlins.api` can narrow and order what runs. ``None`` for a command-line run.
        explicit_selections: The tests an API plan named for a gremlin, by gremlin id, in the order to run them.
            Such a gremlin ignores coverage-guided selection.
        skip_coverage_prescan: Whether the coverage pre-scan is skipped because every selection is explicit.
        cache_key_namespace: The API caller's cache namespace, added to every cache key; ``''`` for a command-line
            run and for an API run that gave none.
        reports_withheld: Whether the run writes no reports and decides no gates, because a callback of the API run
            raised. The terminal shows only the notices.
        reviewed_run: Whether an API ``review`` callback is active. Such a run with no ``cache_key_namespace`` is
            keyed under :data:`REVIEWED_NAMESPACE_PART`, so it never reads a verdict nobody reviewed.
        review_hook: Called with the session once the mutation phase has produced its results, before they feed the
            score, the reports and the exit code, so :mod:`pytest_gremlins.api` can review them. ``None`` for a
            command-line run.
        recorder: While a review is active, the :class:`~pytest_gremlins.recording.ResultRecorder` that holds every
            cache write until it is decided; ``None`` otherwise, and results are cached as they arrive.
        cache_hit_ids: The ids of gremlins whose verdict was read from the cache, which a review does not see.
        config_file_options: ``-c`` with the session's config file, and its rootdir and ``confcutdir``, so gremlin
            runs and the coverage pre-scan read the config the session read (#951, #1023).
    """

    enabled: bool = False
    operators: list[GremlinOperator] = field(default_factory=list)
    report_formats: list[str] = field(default_factory=lambda: list(DEFAULT_REPORT_FORMATS))
    gremlins: list[Gremlin] = field(default_factory=list)
    results: list[GremlinResult] = field(default_factory=list)
    source_files: dict[str, str] = field(default_factory=dict)
    test_files: list[Path] = field(default_factory=list)
    target_paths: list[Path] = field(default_factory=list)
    instrumented_dir: Path | None = None
    coverage_collector: CoverageCollector | None = None
    test_selector: TestSelector | None = None
    prioritized_selector: PrioritizedSelector | None = None
    test_node_ids: dict[str, str] = field(default_factory=dict)
    total_tests: int = 0
    cache_enabled: bool = False
    cache: IncrementalCache | None = None
    source_hashes: dict[str, str] = field(default_factory=dict)
    test_hashes: dict[str, str] = field(default_factory=dict)
    cache_key_inputs: _CacheKeyInputs | None = None
    cache_hits: int = 0
    cache_misses: int = 0
    parallel_enabled: bool = False
    parallel_workers: int | None = None
    batch_enabled: bool = False
    batch_size: int = DEFAULT_BATCH_SIZE
    xdist_item_ids: list[str] | None = None
    load_failures_attributable: bool = True
    unmutated_load_checks: dict[tuple[str, ...], ControlRunOutcome] = field(default_factory=dict)
    unmutated_timeout_checks: dict[tuple[str, ...], UnmutatedRunOutcome] = field(default_factory=dict)
    xdist_active: bool = False
    xdist_loaded: bool = False
    xdist_loader_options: list[str] = field(default_factory=list)
    xdist_workers: int | None = None
    coverage_mode: CoverageMode = CoverageMode.PRIVATE
    exclude_patterns: list[str] = field(default_factory=list)
    strict_pardons: bool = False
    audit_pardons: bool = False
    max_pardons_pct: float | None = None
    max_pardons: int | None = None
    min_completeness_pct: float | None = None
    gate_outcomes: list[GateOutcome] = field(default_factory=list)
    gate_score: MutationScore | None = None
    report_lines: list[str] = field(default_factory=list)
    json_report_written: bool = False
    deferred_exit_messages: list[str] = field(default_factory=list)
    no_coverage_filter: bool = False
    test_name_to_node_ids: dict[str, list[str]] = field(default_factory=dict)
    unmapped_selections: dict[str, list[str]] = field(default_factory=dict)
    terminal_notices: list[str] = field(default_factory=list)
    skipped_files: dict[str, str] = field(default_factory=dict)
    unrunnable_gremlin_ids: set[str] = field(default_factory=set)
    explain_gremlin_id: str | None = None
    preserved_addopts: str = ''
    doctest_ini_overrides: list[str] = field(default_factory=list)
    config_file_options: list[str] = field(default_factory=list)
    rerun_options: list[str] = field(default_factory=list)
    pytest_cov_options: list[str] = field(default_factory=list)
    rerun_ini_warnings: list[str] = field(default_factory=list)
    baseline_rerun_test_ids: set[str] = field(default_factory=set)
    baseline_test_seconds: dict[str, float] = field(default_factory=dict)
    coverage_timeout: int = DEFAULT_COVERAGE_TIMEOUT_SECONDS
    coverage_attempt_timeout: int | None = None
    prescan_workers: int = DEFAULT_PRESCAN_WORKERS
    basetemp: Path | None = None
    run_root: Path | None = None
    mutant_timeout: int = DEFAULT_MUTANT_TIMEOUT_SECONDS
    mutant_attempt_timeout: int | None = None
    rerun_budget: RerunBudget = NO_RERUNS
    rerun_backoff_factor: float = 1.0
    rerun_cache_settings: str = ''
    collection_errors: int = 0
    baseline_aborted: bool = False
    baseline_failed_test_ids: set[str] = field(default_factory=set)
    selection_hook: collections.abc.Callable[[GremlinSession], None] | None = None
    explicit_selections: dict[str, tuple[str, ...]] = field(default_factory=dict)
    skip_coverage_prescan: bool = False
    cache_key_namespace: str = ''
    reviewed_run: bool = False
    reports_withheld: bool = False
    review_hook: collections.abc.Callable[[GremlinSession], None] | None = None
    recorder: ResultRecorder | None = None
    cache_hit_ids: set[str] = field(default_factory=set)


_gremlin_session: GremlinSession | None = None
_displaced_session_key = pytest.StashKey[GremlinSession | None]()
# sys.path as pytest_configure sees it: the same in an xdist controller and a plain run, before collection
# inserts test directories (#1302).
_configured_import_path_key = pytest.StashKey[tuple[str, ...]]()
_configured_import_finders_key = pytest.StashKey[tuple[object, ...]]()
_own_session_key = pytest.StashKey[GremlinSession]()
_notice_handler_key = pytest.StashKey[TerminalNoticeHandler]()
_configured_configs: list[pytest.Config] = []


def _extract_test_name_from_context(context: str) -> str:
    """Extract the test identifier from a coverage dynamic context string.

    Handles two context formats:

    - **New format** (GremlinContextPlugin): ``{nodeid}|{when}``
      e.g. ``tests/test_foo.py::TestClass::test_bar|run``
      Returns the full node ID (everything before the *last* ``|``),
      preserving the file path and class qualifiers so that tests with the
      same function name in different files are distinguishable.  The split
      uses ``rsplit`` so that parametrize values containing ``|`` (e.g.
      ``test_add[a|b]|run``) are preserved intact.

    - **Old format** (coverage dynamic_context=test_function):
      e.g. ``test_bar`` or ``TestClass.test_method``
      Returns the value as-is (no ``|`` present, no transformation).

    Args:
        context: The raw context string from the coverage database.

    Returns:
        The full node ID for new-format contexts, or the original value
        for old-format contexts.

    Examples:
        >>> _extract_test_name_from_context('tests/test_foo.py::test_bar|run')
        'tests/test_foo.py::test_bar'
        >>> _extract_test_name_from_context('tests/test_foo.py::test_bar|setup')
        'tests/test_foo.py::test_bar'
        >>> _extract_test_name_from_context('tests/test_foo.py::TestFoo::test_bar|run')
        'tests/test_foo.py::TestFoo::test_bar'
        >>> _extract_test_name_from_context('test_bar')
        'test_bar'
        >>> _extract_test_name_from_context('TestClass.test_method')
        'TestClass.test_method'
        >>> _extract_test_name_from_context('tests/test_foo.py::test_func')
        'tests/test_foo.py::test_func'
        >>> _extract_test_name_from_context('tests/test_foo.py::test_add[a|b]|run')
        'tests/test_foo.py::test_add[a|b]'
    """
    if '|' in context:
        return context.rsplit('|', maxsplit=1)[0]
    return context


def _entry_point_warner(config: pytest.Config) -> collections.abc.Callable[[str], None]:
    """Return a warning sink for operator entry points that honours pytest's warning filters.

    Workers stay silent so a broken entry point is reported once, by the controller.
    """
    if _is_xdist_worker(config):
        return discard_warning
    return lambda message: config.issue_config_time_warning(GremlinEntryPointWarning(message), stacklevel=2)


def _select_operators(
    config: pytest.Config, registry: OperatorRegistry, enabled: list[str] | None
) -> list[GremlinOperator]:
    """Instantiate the selected operators, warning about unusable ones from the controller only.

    Every xdist worker repeats this selection, so workers collect skip reasons silently and the controller
    reports each one once. Raises ``pytest.UsageError`` when the selection leaves no operator to run.
    """
    reasons: list[str] = []
    operators = registry.get_all(enabled=enabled or None, on_skipped=reasons.append)
    if _is_xdist_worker(config):
        return operators
    if reasons and not operators:
        stopping_reasons = [reason.replace(', ignoring', '') for reason in reasons]
        raise pytest.UsageError(f'No operator could be used: {"; ".join(stopping_reasons)}')
    for reason in reasons:
        config.issue_config_time_warning(GremlinOperatorWarning(reason), stacklevel=2)
    return operators


def _is_xdist_worker(config: pytest.Config) -> bool:
    """Return True if this process is an xdist worker node.

    xdist workers have a ``workerinput`` attribute on the config object that
    the controller uses to pass per-worker configuration.  Controllers and
    plain (non-xdist) sessions do not have this attribute.

    Args:
        config: The pytest config object.

    Returns:
        True when running inside an xdist worker process, False otherwise.

    Examples:
        >>> import pytest
        >>> from unittest.mock import MagicMock
        >>> worker_config = MagicMock(spec=['workerinput'])
        >>> _is_xdist_worker(worker_config)
        True
        >>> plain_config = MagicMock(spec=[])
        >>> _is_xdist_worker(plain_config)
        False
    """
    return hasattr(config, 'workerinput')


def _read_parallel_config(config: pytest.Config, xdist_workers: int | None = None) -> tuple[bool, int | None]:
    """Determine parallel_enabled and parallel_workers from config options.

    Reads ``--gremlin-parallel`` and ``--gremlin-workers`` from the config
    options.  When neither is set and xdist was active, falls back to using
    the xdist worker count as the default parallel worker count.

    Args:
        config: The pytest config object after option parsing.
        xdist_workers: Resolved integer worker count from xdist ``-n`` flag,
            or None if xdist is not active.  Callers must convert ``'auto'``
            to None before passing (``ProcessPoolExecutor`` rejects strings).
            Used as a fallback when ``--gremlin-workers`` is not explicitly set.

    Returns:
        A tuple of (parallel_enabled, parallel_workers).
    """
    cli_workers = _read_int_option(config.option, 'gremlin_workers')
    if cli_workers is None and xdist_workers is not None:
        return True, xdist_workers
    parallel_enabled = bool(config.option.gremlin_parallel) or cli_workers is not None
    return parallel_enabled, cli_workers


def _get_session() -> GremlinSession | None:
    """Get the current gremlin session."""
    return _gremlin_session


def _set_session(session: GremlinSession | None) -> None:
    """Set the current gremlin session."""
    global _gremlin_session  # noqa: PLW0603
    _gremlin_session = session


# Also used by pytest_gremlins._api_plugin.
def _session_for(config: pytest.Config) -> GremlinSession | None:
    """Return the session ``config`` owns, or None when gremlins never installed one for it."""
    return config.stash.get(_own_session_key, None)


def _install_session(config: pytest.Config, session: GremlinSession) -> None:
    """Make ``session`` the current session and the one ``config`` owns.

    Marked warnings reach the session ``config`` owns when they are logged, so installing a second session
    for the same config (the enabled one replacing the disabled one) needs no second handler.
    """
    config.stash[_own_session_key] = session
    _set_session(session)
    if _notice_handler_key in config.stash:
        return
    notice_handler = TerminalNoticeHandler(
        lambda notice: _queue_terminal_notice(config.stash[_own_session_key], notice),
        lambda: _is_accepting_notices(config),
    )
    config.stash[_notice_handler_key] = notice_handler
    logging.getLogger(PACKAGE_LOGGER_NAME).addHandler(notice_handler)


def _is_accepting_notices(config: pytest.Config) -> bool:
    """Return whether ``config``'s session is the current, enabled one, so it will print what it is given."""
    session = _session_for(config)
    return session is not None and session.enabled and session is _get_session()


def _release_session(config: pytest.Config) -> None:
    """Clean up the session ``config`` owns and hand its place to the session it displaced.

    Configs can unconfigure in any order, so a still-configured Config that displaced this
    one's session is repointed at what this one displaced.
    """
    _configured_configs[:] = [configured for configured in _configured_configs if configured is not config]
    owned = config.stash[_own_session_key]
    displaced = config.stash[_displaced_session_key]
    for configured in _configured_configs:
        if configured.stash[_displaced_session_key] is owned:
            configured.stash[_displaced_session_key] = displaced
    notice_handler = config.stash.get(_notice_handler_key, None)
    if notice_handler is not None:
        logging.getLogger(PACKAGE_LOGGER_NAME).removeHandler(notice_handler)
    try:
        _cleanup_instrumented_dir(owned.instrumented_dir)
        if owned.cache is not None:
            owned.cache.close()
    finally:
        if _get_session() is owned:
            _set_session(displaced)


class _BaselineRecorder:
    """Records one Config's baseline test outcomes into the session that Config owns.

    Report hooks carry no Config, so each Config registers its own recorder: a report
    reaches only the session of the Config whose run produced it.
    """

    def __init__(self, config: pytest.Config) -> None:
        """Bind the recorder to ``config``."""
        self._config = config

    def _enabled_session(self) -> GremlinSession | None:
        gremlin_session = _session_for(self._config)
        if gremlin_session is None or not gremlin_session.enabled:
            return None
        return gremlin_session

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        """Count failed collection reports so a broken baseline can skip mutation testing."""
        gremlin_session = self._enabled_session()
        if gremlin_session is not None and report.failed:
            gremlin_session.collection_errors += 1

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        """Record each test that failed in any phase so the baseline gate sees real test outcomes.

        Node IDs are collected in a set because one test can fail in more than one
        phase (for example call and teardown) and must still count once.
        """
        gremlin_session = self._enabled_session()
        if gremlin_session is None:
            return
        gremlin_session.baseline_test_seconds[report.nodeid] = (
            gremlin_session.baseline_test_seconds.get(report.nodeid, 0.0) + report.duration
        )
        if report.failed:
            gremlin_session.baseline_failed_test_ids.add(report.nodeid)
        elif str(report.outcome) == 'rerun':  # pytest-rerunfailures' outcome is not in pytest's Literal
            gremlin_session.baseline_rerun_test_ids.add(report.nodeid)

    def pytest_keyboard_interrupt(self, excinfo: pytest.ExceptionInfo[BaseException]) -> None:  # noqa: ARG002
        """Record that the baseline session was cut short (``pytest.exit`` or Ctrl-C).

        pytest calls this for every ``pytest.exit`` regardless of its return code, so a
        ``returncode=0`` exit is still recognised as an aborted baseline.
        """
        gremlin_session = self._enabled_session()
        if gremlin_session is not None:
            gremlin_session.baseline_aborted = True


def _workers_type(value: str) -> int:
    """Parse the --gremlin-workers argument, accepting 'auto' or a positive integer.

    Args:
        value: The raw string value from the CLI.

    Returns:
        The number of workers as an integer.

    Raises:
        argparse.ArgumentTypeError: When value is not 'auto' or a valid integer.
    """
    if value == 'auto':
        return os.cpu_count() or 4
    try:
        workers = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f'Invalid workers value: {value!r}') from exc
    if workers <= 0:
        raise argparse.ArgumentTypeError(f'Workers must be a positive integer, got {value!r}')
    return workers


def _parse_cli_report_formats(raw: str | list[str] | None) -> list[str] | None:
    """Parse raw --gremlin-report CLI value into a validated format list.

    Handles both a single comma-separated string and a list of strings
    (from ``action='append'``).  Joins all elements, splits on commas,
    strips whitespace, filters empties, and deduplicates while preserving
    insertion order.

    Args:
        raw: The raw value from ``config.option.gremlin_report``.
            ``None`` when the flag was not passed, a ``list[str]`` when
            passed one or more times via ``action='append'``.

    Returns:
        Deduplicated list of format strings, or ``None`` if *raw* is ``None``.

    Raises:
        SystemExit: Via ``pytest.exit`` when the value is empty after
            filtering or contains unknown formats.
    """
    if raw is None:
        return None

    joined = ','.join(raw) if isinstance(raw, list) else raw
    formats = list(dict.fromkeys(fmt.strip() for fmt in joined.split(',') if fmt.strip()))

    if not formats:
        pytest.exit(
            f'--gremlin-report must contain at least one valid format. Valid: {sorted(VALID_REPORT_FORMATS)}',
            returncode=4,
        )

    invalid = set(formats) - VALID_REPORT_FORMATS
    if invalid:
        pytest.exit(
            f'Unknown --gremlin-report format(s): {sorted(invalid)}. Valid: {sorted(VALID_REPORT_FORMATS)}',
            returncode=4,
        )

    return formats


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add command-line options for pytest-gremlins."""
    group = parser.getgroup('gremlins', 'mutation testing with gremlins')
    group.addoption(
        '--gremlins',
        action='store_true',
        default=False,
        dest='gremlins',
        help='Enable mutation testing (feed the gremlins after midnight)',
    )
    group.addoption(
        '--gremlin-operators',
        action='store',
        default=None,
        dest='gremlin_operators',
        help='Comma-separated list of mutation operators to use',
    )
    group.addoption(
        '--gremlin-report',
        action='append',
        default=None,
        dest='gremlin_report',
        help='Report format(s), comma-separated: console, html, json, stryker, sonarqube (default: console)',
    )
    group.addoption(
        '--gremlin-targets',
        action='store',
        default=None,
        dest='gremlin_targets',
        help='Comma-separated list of source directories/files to mutate',
    )
    group.addoption(
        '--gremlin-exclude',
        action='append',
        default=None,
        dest='gremlin_exclude',
        help='Glob pattern to exclude from mutation (repeatable, overrides pyproject.toml)',
    )
    group.addoption(
        '--gremlin-cache',
        action='store_true',
        default=False,
        dest='gremlin_cache',
        help='Enable incremental analysis cache (skip unchanged code)',
    )
    group.addoption(
        '--gremlin-clear-cache',
        action='store_true',
        default=False,
        dest='gremlin_clear_cache',
        help='Clear the incremental analysis cache before running',
    )
    group.addoption(
        '--gremlin-parallel',
        action='store_true',
        default=False,
        dest='gremlin_parallel',
        help='Enable parallel gremlin execution across multiple workers',
    )
    group.addoption(
        '--gremlin-workers',
        action='store',
        type=_workers_type,
        default=None,
        dest='gremlin_workers',
        help='Number of parallel workers; implies --gremlin-parallel (default: CPU count)',
    )
    group.addoption(
        '--gremlin-batch',
        action='store_true',
        default=False,
        dest='gremlin_batch',
        help='Group gremlins into worker tasks; does not reduce subprocesses (one per gremlin)',
    )
    group.addoption(
        '--gremlin-batch-size',
        action='store',
        type=int,
        default=None,
        dest='gremlin_batch_size',
        help='Number of gremlins per worker task in batch mode (default: 10)',
    )
    group.addoption(
        '--gremlin-coverage-timeout',
        action='store',
        type=int,
        default=None,
        dest='gremlin_coverage_timeout',
        help=(
            'Seconds the coverage pre-scan may run before coverage-guided test selection is '
            f'disabled (default: {DEFAULT_COVERAGE_TIMEOUT_SECONDS}, max: {MAX_TIMEOUT_SECONDS})'
        ),
    )
    group.addoption(
        '--gremlin-prescan-workers',
        action='store',
        type=int,
        default=None,
        dest='gremlin_prescan_workers',
        help=(
            'Number of serial processes the coverage pre-scan is sharded across, whose results are combined '
            f'(default: {DEFAULT_PRESCAN_WORKERS}, max: {MAX_PRESCAN_WORKERS}). Each shard pays its own '
            'interpreter start-up, import and collection, and runs tests concurrently with the others, so use it '
            'for large suites whose tests do not share a database, port or temp file. If any shard fails or times '
            'out, coverage-guided test selection is disabled'
        ),
    )
    group.addoption(
        '--gremlin-mutant-timeout',
        action='store',
        type=int,
        default=None,
        dest='gremlin_mutant_timeout',
        help=(
            "Seconds one attempt of a gremlin's test run may take before the gremlin is reported as a timeout "
            f'(default: {DEFAULT_MUTANT_TIMEOUT_SECONDS}, max: {MAX_TIMEOUT_SECONDS}). '
            'With pytest-rerunfailures active, each rerun adds another attempt plus the --reruns-delay wait: '
            f'limit * (reruns + 1) + ceil(reruns * delay) seconds, capped at {MAX_TIMEOUT_SECONDS}'
        ),
    )
    group.addoption(
        '--gremlins-html-dir',
        action='store',
        default=None,
        dest='gremlins_html_dir',
        help='Custom output directory for the HTML report (default: coverage/gremlins/)',
    )
    group.addoption(
        '--strict-pardons',
        action='store_true',
        default=False,
        dest='strict_pardons',
        help='Treat pardoned gremlins as CI failures',
    )
    group.addoption(
        '--gremlin-audit-pardons',
        action='store_true',
        default=False,
        dest='gremlin_audit_pardons',
        help='List all active suppression pragmas with location, reason, and justification',
    )
    group.addoption(
        '--gremlin-max-pardons-pct',
        action='store',
        type=float,
        default=None,
        dest='gremlin_max_pardons_pct',
        help='Fail if pardoned (pragma-suppressed) gremlins exceed this %% of total (default: disabled)',
    )
    group.addoption(
        '--max-pardons',
        action='store',
        type=int,
        default=None,
        dest='max_pardons',
        help='Fail if absolute pardoned gremlin count exceeds N (default: disabled)',
    )
    group.addoption(
        '--gremlin-min-completeness-pct',
        action='store',
        type=float,
        default=None,
        dest='gremlin_min_completeness_pct',
        help='Fail if fewer than this %% of eligible gremlins reach a verdict (default: disabled)',
    )
    group.addoption(
        '--gremlin-executor',
        default='auto',
        dest='gremlin_executor',
        help=(
            'Execution strategy: auto (default, same as subprocess) or subprocess. '
            'fork and inprocess were removed (https://github.com/mikelane/pytest-gremlins/issues/532).'
        ),
    )
    group.addoption(
        '--gremlin-no-coverage-filter',
        action='store_true',
        default=False,
        dest='gremlin_no_coverage_filter',
        help='Disable coverage-guided test selection (slow but useful for debugging).',
    )
    group.addoption(
        '--gremlin-explain',
        action='store',
        default=None,
        dest='gremlin_explain',
        help=(
            'Diagnose why a gremlin survived: for the given gremlin id (e.g. calculator_e336_g001), '
            'print the covering set, the selected list, their diff, and close-match '
            'suggestions for any dropped tests, then skip the mutation loop so pytest '
            'can finish normally.'
        ),
    )


def _init_cache(
    rootdir: Path,
    cache_enabled: bool,
    clear_cache: bool,
    operators: Sequence[GremlinOperator],
    *,
    pytester_loaded: Callable[[], bool] = lambda: False,
    loaded_conftests: Sequence[Path] = (),
    xdist_loader_loaded: Callable[[], bool] = lambda: False,
    config_file_forwarded: bool = False,
) -> IncrementalCache | None:
    """Initialise the incremental cache when enabled, optionally clearing it first.

    Args:
        rootdir: Project root directory where the cache directory is created.
        cache_enabled: Whether to create a cache instance at all.
        clear_cache: Whether to wipe the cache before use.
        operators: The operators registered for the run, after conftest registration; their owning
            distributions are part of the cache key.
        pytester_loaded: Reports whether the session loads the pytester plugin; such sessions get their own key part.
        loaded_conftests: The ``conftest.py`` files the session has loaded; hashed into the key when an operator is
            defined in a conftest.
        xdist_loader_loaded: Reports whether gremlin runs load xdist themselves (autoload disabled, #668); such
            sessions get their own key part.
        config_file_forwarded: Whether gremlin runs are given the session's ``-c`` file (#951); such sessions get
            their own key part.

    Returns:
        An open IncrementalCache, or None when caching is disabled.
    """
    if not cache_enabled:
        return None
    cache_dir = rootdir / '.gremlins_cache'
    cache = IncrementalCache(
        cache_dir,
        operators,
        project_root=rootdir,
        pytester_loaded=pytester_loaded,
        loaded_conftests=loaded_conftests,
        xdist_loader_loaded=xdist_loader_loaded,
        config_file_forwarded=config_file_forwarded,
    )
    if clear_cache:
        cache.clear()
        _print_to_stdout('pytest-gremlins: cache cleared')
    return cache


def _extract_toml_fields(
    merged_config: object,
) -> tuple[bool | None, int | str | None, list[str] | None, int | None, float | None, int | None]:
    """Extract merged-config fields, guarding against test mock objects.

    Returns (cache, workers, report_formats, batch_size, max_pardons_pct, max_pardons) from
    merged_config only when it is a real GremlinConfig instance; otherwise returns
    all-None so pytest_configure falls back to argparse defaults.

    Args:
        merged_config: The result of merge_configs (GremlinConfig or a test mock).

    Returns:
        Tuple of (cache, workers, report, batch_size, max_pardons_pct, max_pardons),
        each None if unset.
    """
    if not isinstance(merged_config, GremlinConfig):
        return None, None, None, None, None, None
    return (
        merged_config.cache,
        merged_config.workers,
        merged_config.report,
        merged_config.batch_size,
        merged_config.max_pardons_pct,
        merged_config.max_pardons,
    )


def _read_validated_pardon_limits(config: pytest.Config) -> tuple[float | None, int | None]:
    """Read the CLI pardon limits, exiting with a usage error when out of range.

    Args:
        config: The pytest config object.

    Returns:
        Tuple of (max_pardons_pct, max_pardons), each None if unset.
    """
    max_pardons_pct = _read_percentage_option(config, 'gremlin_max_pardons_pct', '--gremlin-max-pardons-pct')

    max_pardons = _read_int_option(config.option, 'max_pardons')
    if max_pardons is not None and max_pardons < 0:
        pytest.exit(f'--max-pardons must be >= 0, got {max_pardons!r}.', returncode=_USAGE_ERROR_EXIT_CODE)
    return max_pardons_pct, max_pardons


def _read_percentage_option(config: pytest.Config, dest: str, flag: str) -> float | None:
    """Read a percentage option, exiting with a usage error unless it is a number from 0 to 100 (``nan`` fails)."""
    value = _read_float_option(config.option, dest)
    if value is not None and not (0 <= value <= 100):  # noqa: PLR2004
        pytest.exit(f'{flag} must be between 0 and 100, got {value!r}.', returncode=_USAGE_ERROR_EXIT_CODE)
    return value


def _resolve_target_paths(rootdir: Path, merged_config: object) -> list[Path]:
    """Resolve the source paths to mutate: configured paths, discovery, then ``src/``.

    Args:
        rootdir: The project root directory.
        merged_config: The result of merge_configs (GremlinConfig or a test mock).

    Returns:
        The existing paths to instrument.
    """
    configured_paths = getattr(merged_config, 'paths', None)
    if configured_paths:
        resolved = (
            rootdir / path_str if not Path(path_str).is_absolute() else Path(path_str) for path_str in configured_paths
        )
        return [path for path in resolved if path.exists()]

    discovered = (
        discover_source_paths(rootdir)
        or discover_by_project_name(rootdir)
        or discover_by_setup_cfg(rootdir)
        or discover_by_importlib_metadata(rootdir)
    )
    if discovered:
        return [rootdir / p for p in discovered]
    src_path = rootdir / 'src'
    if src_path.exists():
        return [src_path]
    logger.warning(
        'No source paths discovered; scanning the entire project root (%s). '
        'This may be slower and include files you did not intend to mutate. '
        'Add paths to pyproject.toml to target only your source code:\n'
        '  [tool.pytest-gremlins]\n'
        '  paths = ["src/your_package"]',
        rootdir,
    )
    return [rootdir]


_NON_RUNNING_MODE_FLAGS: tuple[tuple[str, str], ...] = (
    ('collectonly', '--collect-only'),
    ('setupplan', '--setup-plan'),
    ('setuponly', '--setup-only'),
    ('showfixtures', '--fixtures'),
    ('show_fixtures_per_test', '--fixtures-per-test'),
)


def _maybe_short_circuit_for_inactive_run(config: pytest.Config, config_warnings: list[str] | None = None) -> bool:
    """Disable the session for pytest modes that execute no tests, after configuration is validated.

    ``--collect-only``, ``--setup-plan``, ``--setup-only``, ``--fixtures`` and
    ``--fixtures-per-test`` run no tests, so there is no coverage to pre-scan and
    nothing to mutate against. Config loading and validation still run first so that
    ``pytest --gremlins --collect-only`` reports configuration errors. The skip notice
    names the triggering mode and goes to stderr so ``--collect-only -q`` node-id output
    on stdout stays machine-parseable; it is printed once, by the controller.

    Args:
        config: The pytest config object.
        config_warnings: Configuration warnings to print to stderr, since no terminal summary will carry them.

    Returns:
        True if the session was disabled and configuration should stop.
    """
    mode_flag = next((flag for dest, flag in _NON_RUNNING_MODE_FLAGS if getattr(config.option, dest, False)), None)
    if mode_flag is None:
        return False
    _install_session(config, GremlinSession(enabled=False))
    if not _is_xdist_worker(config):
        for warning in config_warnings or []:
            print(f'pytest-gremlins: warning: {warning}', file=sys.stderr)
        print(f'pytest-gremlins: {mode_flag} detected, skipping mutation testing', file=sys.stderr)
    return True


def _read_cli_prescan_workers(config: pytest.Config) -> int | None:
    """Return the count given to ``--gremlin-prescan-workers``, exiting with a usage error if it is outside 1..MAX."""
    cli_value = _read_int_option(config.option, 'gremlin_prescan_workers')
    if cli_value is not None and not 0 < cli_value <= MAX_PRESCAN_WORKERS:
        pytest.exit(
            f'--gremlin-prescan-workers must be a positive integer no greater than {MAX_PRESCAN_WORKERS}, '
            f'got {cli_value!r}.',
            returncode=4,
        )
    return cli_value


def _read_cli_timeout(config: pytest.Config, flag: str) -> int | None:
    """Return the seconds given to ``flag``, exiting with a usage error if they are outside 1..MAX."""
    dest = flag.removeprefix('--').replace('-', '_')
    cli_value = _read_int_option(config.option, dest)
    if cli_value is not None and not 0 < cli_value <= MAX_TIMEOUT_SECONDS:
        pytest.exit(
            f'{flag} must be a positive integer number of seconds no greater than {MAX_TIMEOUT_SECONDS}, '
            f'got {cli_value!r}.',
            returncode=4,
        )
    return cli_value


REMOVED_EXECUTORS = ('fork', 'inprocess')
SUPPORTED_EXECUTORS = ('auto', 'subprocess')
EXECUTOR_REMOVAL_ISSUE_URL = 'https://github.com/mikelane/pytest-gremlins/issues/532'


def _validate_executor(executor: str) -> None:
    """Fail at startup for a removed or unknown ``--gremlin-executor`` value.

    Raises:
        pytest.UsageError: If ``executor`` is ``fork``, ``inprocess`` or not a known executor.
    """
    if executor in REMOVED_EXECUTORS:
        raise pytest.UsageError(
            f'pytest-gremlins: --gremlin-executor={executor} was removed because it produced '
            'incorrect results (it did not run the mutated code). '
            'Use --gremlin-executor=subprocess (the default). '
            f'Details: {EXECUTOR_REMOVAL_ISSUE_URL}'
        )
    if executor not in SUPPORTED_EXECUTORS:
        raise pytest.UsageError(
            f"pytest-gremlins: unknown executor '{executor}' for --gremlin-executor. "
            f'Choose from: {", ".join(SUPPORTED_EXECUTORS)}.'
        )


# pytester registers under its entry-point name when loaded by name, and under its module path when loaded
# with ``-p _pytest.pytester`` or ``pytest_plugins = ['_pytest.pytester']`` (#891).
PYTESTER_PLUGIN_NAMES = ('pytester', '_pytest.pytester')


def _pytester_loaded(config: pytest.Config) -> bool:
    """Report whether the session loads the pytester plugin under any registration name (#891).

    Args:
        config: The pytest config whose plugin manager is asked.

    Returns:
        True when pytester is registered under any name in ``PYTESTER_PLUGIN_NAMES``.
    """
    return any(config.pluginmanager.has_plugin(name) for name in PYTESTER_PLUGIN_NAMES)


def _loaded_conftests(config: pytest.Config) -> list[Path]:
    """The ``conftest.py`` files registered as plugins so far.

    pytest registers each conftest module with the plugin manager, which ``get_plugins`` lists publicly. At
    ``pytest_configure`` that holds the initial conftests (the rootdir's, and those of the command-line
    arguments); conftests in other directories load during collection, after the cache opens.

    Args:
        config: The pytest config whose plugin manager is asked.

    Returns:
        The path of every registered plugin module whose file is named ``conftest.py``.
    """
    files = (getattr(plugin, '__file__', None) for plugin in config.pluginmanager.get_plugins())
    return [Path(file) for file in files if file is not None and Path(file).name == 'conftest.py']


def pytest_configure(config: pytest.Config) -> None:
    """Configure pytest-gremlins based on command-line options.

    Configuration precedence (highest to lowest):
    1. CLI arguments (--gremlin-operators, --gremlin-targets, --gremlin-exclude,
       --gremlin-workers, --gremlin-report, --gremlin-batch-size, --gremlin-cache)
    2. pyproject.toml [tool.pytest-gremlins] section
    3. Built-in defaults (all operators, src/ directory, console report, batch-size 10)
    """
    config.stash[_displaced_session_key] = _get_session()
    config.stash[_configured_import_path_key] = tuple(sys.path)
    config.stash[_configured_import_finders_key] = tuple(sys.meta_path)
    _configured_configs.append(config)
    _install_session(config, GremlinSession(enabled=False))
    config.pluginmanager.register(_BaselineRecorder(config))
    if not config.option.gremlins:
        return

    _validate_executor(getattr(config.option, 'gremlin_executor', 'auto'))

    # xdist with -n > 0 distributes test items across workers; gremlins runs
    # its mutation phase sequentially after xdist tears down (two-phase mode).
    # -n 0 means "no distribution" — treat it the same as xdist not present.
    xdist_numprocesses = getattr(config.option, 'numprocesses', None)
    xdist_active = xdist_numprocesses not in (None, 0)

    rootdir = _get_rootdir(config)

    cli_max_pardons_pct, cli_max_pardons = _read_validated_pardon_limits(config)
    cli_min_completeness_pct = _read_percentage_option(
        config, 'gremlin_min_completeness_pct', '--gremlin-min-completeness-pct'
    )

    cli_coverage_timeout = _read_cli_timeout(config, '--gremlin-coverage-timeout')
    cli_mutant_timeout = _read_cli_timeout(config, '--gremlin-mutant-timeout')
    cli_prescan_workers = _read_cli_prescan_workers(config)

    cli_report_list = _parse_cli_report_formats(config.option.gremlin_report)

    # Entry-point operators must be registered before load_config validates operator names.
    registry = get_default_registry()
    load_entry_point_operators(registry, warn=_entry_point_warner(config))

    # Load config from pyproject.toml and merge with CLI args
    config_warnings: list[str] = []
    try:
        merged_config = merge_configs(
            load_config(
                rootdir,
                on_warning=config_warnings.append,
                warn_when_operators_empty=not (config.option.gremlin_operators or '').strip(),
            ),
            cli_operators=config.option.gremlin_operators,
            cli_targets=config.option.gremlin_targets,
            cli_exclude=config.option.gremlin_exclude,
            cli_workers=config.option.gremlin_workers,
            cli_cache=config.option.gremlin_cache or None,
            cli_report=cli_report_list,
            cli_batch_size=config.option.gremlin_batch_size,
            cli_max_pardons_pct=cli_max_pardons_pct,
            cli_max_pardons=cli_max_pardons,
            cli_min_completeness_pct=cli_min_completeness_pct,
            cli_coverage_timeout=cli_coverage_timeout,
            cli_prescan_workers=cli_prescan_workers,
            cli_mutant_timeout=cli_mutant_timeout,
        )
    except ValueError as invalid:
        raise pytest.UsageError(f'pytest-gremlins: {invalid}') from invalid

    # Use merged operators or all if none specified
    operators = _select_operators(config, registry, merged_config.operators)

    target_paths = _resolve_target_paths(rootdir, merged_config)

    if _maybe_short_circuit_for_inactive_run(config, config_warnings):
        return

    (
        toml_cache,
        toml_workers,
        toml_report,
        toml_batch_size,
        toml_max_pardons_pct,
        toml_max_pardons,
    ) = _extract_toml_fields(merged_config)

    # Cache: merge_configs already resolved CLI-beats-TOML; default False
    cache_enabled: bool = bool(toml_cache)
    rerun_options = _rerun_options_for(config)
    xdist_loader_options, xdist_loaded = _xdist_options_for(config, rerun_options)
    cache: IncrementalCache | None = _init_cache(
        rootdir,
        cache_enabled,
        config.option.gremlin_clear_cache,
        operators,
        pytester_loaded=lambda: _pytester_loaded(config),
        loaded_conftests=_loaded_conftests(config),
        xdist_loader_loaded=lambda: bool(xdist_loader_options),
        config_file_forwarded=_session_was_given_config_file(config) and bool(_config_file_options(config)),
    )

    xdist_worker_int: int | None = xdist_numprocesses if isinstance(xdist_numprocesses, int) else None
    xdist_workers_for_parallel = xdist_worker_int if xdist_active else None
    parallel_enabled, parallel_workers = _read_parallel_config(config, xdist_workers=xdist_workers_for_parallel)
    merged_workers = toml_workers if isinstance(toml_workers, int) else None
    if parallel_workers is None and merged_workers is not None:
        parallel_workers = merged_workers
        parallel_enabled = True

    # Batch and report: merge_configs already resolved CLI-beats-TOML
    batch_enabled = config.option.gremlin_batch
    batch_size: int = toml_batch_size if toml_batch_size is not None else DEFAULT_BATCH_SIZE
    coverage_timeout = merged_config.coverage_timeout or DEFAULT_COVERAGE_TIMEOUT_SECONDS
    mutant_attempt_timeout = merged_config.mutant_timeout or DEFAULT_MUTANT_TIMEOUT_SECONDS
    report_formats: list[str] = toml_report if toml_report is not None else list(DEFAULT_REPORT_FORMATS)

    _install_session(
        config,
        GremlinSession(
            enabled=True,
            terminal_notices=[f'{NOTICE_PREFIX}{warning}' for warning in config_warnings],
            operators=operators,
            report_formats=report_formats,
            target_paths=target_paths,
            exclude_patterns=(merged_config.exclude or []),
            cache_enabled=cache_enabled,
            cache=cache,
            parallel_enabled=parallel_enabled,
            parallel_workers=parallel_workers,
            batch_enabled=batch_enabled,
            batch_size=batch_size,
            coverage_mode=_detect_coverage_mode(config),
            strict_pardons=bool(config.option.strict_pardons),
            audit_pardons=bool(config.option.gremlin_audit_pardons),
            max_pardons_pct=toml_max_pardons_pct,
            max_pardons=toml_max_pardons,
            min_completeness_pct=merged_config.min_completeness_pct,
            no_coverage_filter=bool(getattr(config.option, 'gremlin_no_coverage_filter', False)),
            explain_gremlin_id=getattr(config.option, 'gremlin_explain', None),
            xdist_active=xdist_active,
            xdist_loaded=xdist_loaded,
            xdist_loader_options=xdist_loader_options,
            xdist_workers=xdist_worker_int if xdist_active else None,
            preserved_addopts=_addopts_for_gremlin_runs(config),
            doctest_ini_overrides=_doctest_ini_overrides(config),
            config_file_options=_config_file_options(config),
            rerun_options=rerun_options,
            pytest_cov_options=_pytest_cov_options_for(config, rerun_options),
            rerun_ini_warnings=_rerun_ini_warnings_for(config),
            coverage_timeout=_rerun_scaled_timeout(config, coverage_timeout, label='Coverage pre-scan'),
            coverage_attempt_timeout=coverage_timeout,
            prescan_workers=merged_config.prescan_workers or DEFAULT_PRESCAN_WORKERS,
            basetemp=_session_basetemp(config),
            mutant_timeout=_rerun_scaled_timeout(config, mutant_attempt_timeout, label='Mutant'),
            mutant_attempt_timeout=mutant_attempt_timeout,
            rerun_budget=_gremlin_run_rerun_budget(config),
            rerun_backoff_factor=_gremlin_run_rerun_backoff_factor(config),
            rerun_cache_settings=_gremlin_run_rerun_cache_settings(config),
        ),
    )


def _is_running_on_sysmon(cov: coverage.Coverage) -> bool:
    """Report whether ``cov`` measures with coverage's sysmon core.

    sysmon ignores contexts set through ``switch_context`` (and warns about it
    since coverage 7.15.3), so attaching ``GremlinContextPlugin`` would be useless
    and, under ``filterwarnings = error``, fatal. Uses the public ``sys_info()``,
    which reports the core of a started instance.

    Args:
        cov: The coverage instance pytest-cov is measuring with.

    Returns:
        True only when the core is positively identified as sysmon; a failed probe
        returns False so the context plugin is still attached.
    """
    try:
        return bool(dict(cov.sys_info()).get('core') == 'SysMonitor')
    except (TypeError, ValueError, CoverageException):
        return False


def pytest_sessionstart(session: pytest.Session) -> None:
    """At session start, register GremlinContextPlugin for coverage context tracking.

    In PIGGYBACK mode (``--cov`` is active), attaches a
    :class:`~pytest_gremlins.coverage.context_plugin.GremlinContextPlugin`
    to the pytest-cov coverage instance so that every test phase is tagged
    with ``{nodeid}|{when}`` in the coverage database.

    In PRIVATE mode nothing is registered: the pre-scan subprocess collects the
    coverage that gremlins reads, so no inline instance is needed.

    Args:
        session: The pytest session object.
    """
    gremlin_session = _session_for(session.config)
    if gremlin_session is None or not gremlin_session.enabled:
        return

    if gremlin_session.coverage_mode == CoverageMode.PIGGYBACK:
        cov_plugin = session.config.pluginmanager.get_plugin('_cov')
        if cov_plugin is None or cov_plugin.cov_controller is None:
            return
        cov_instance = cov_plugin.cov_controller.cov
        if _is_running_on_sysmon(cov_instance):
            logger.debug('pytest-cov coverage runs on sysmon; skipping per-test context switching')
            return
        context_plugin = GremlinContextPlugin(cov_instance)
        session.config.pluginmanager.register(context_plugin)


class _ControllerReportingNode(Protocol):
    """The part of xdist's ``WorkerController`` gremlins reads: the controller Config it reports to."""

    config: pytest.Config


if _XDIST_AVAILABLE:

    @pytest.hookimpl(optionalhook=True)
    def pytest_xdist_node_collection_finished(node: _ControllerReportingNode, ids: list[str]) -> None:
        """Capture item IDs reported by the first xdist worker after it finishes collection.

        xdist workers each collect all test items independently and report them
        via this hook.  All workers collect identically, so we only store the
        first worker's list and ignore subsequent calls.

        Args:
            node: The xdist worker node; its Config is the controller's, which owns the session.
            ids: The list of test node IDs collected by this worker.
        """
        gremlin_session = _session_for(node.config)
        if gremlin_session is None or not gremlin_session.enabled:
            return

        if gremlin_session.xdist_item_ids is not None:
            return

        gremlin_session.xdist_item_ids = list(ids)
        if not ids:
            logger.warning(
                'pytest_xdist_node_collection_finished: first worker reported zero collected items; '
                'Phase 2 gremlin generation will have no tests to run against'
            )
        else:
            logger.debug('pytest_xdist_node_collection_finished: captured %d item IDs from first worker', len(ids))


def _is_gremlin_finder(finder: object) -> bool:
    """Report whether a ``sys.meta_path`` entry is a gremlin finder; a hostile ``__getattr__`` counts as no."""
    try:
        return bool(getattr(finder, 'is_gremlin_finder', False))
    except Exception:
        return False


@pytest.hookimpl(hookwrapper=True)
def pytest_load_initial_conftests() -> collections.abc.Generator[None, None, None]:
    """Keep an installed gremlin finder ahead of the assertion-rewrite hook this session just installed.

    An in-process pytester session (``runpytest()``, ``inline_run()``) runs ``pytest.main`` inside a gremlin
    subprocess; its rewrite hook lands at the front of ``sys.meta_path`` and would serve, uninstrumented, every
    target it claims that is first imported in that session (#615).
    """
    for finder in [finder for finder in sys.meta_path if _is_gremlin_finder(finder)]:
        sys.meta_path.remove(finder)
        sys.meta_path.insert(0, finder)
    yield


def pytest_collection_finish(session: pytest.Session) -> None:
    """After test collection, discover source files and generate gremlins.

    In xdist mode the controller has zero items; this hook records test files
    and normalises node IDs but skips gremlin generation — that happens in
    ``pytest_sessionfinish`` once worker item IDs are available.
    """
    gremlin_session = _session_for(session.config)
    if gremlin_session is None or not gremlin_session.enabled:
        return

    if _is_xdist_worker(session.config):
        return

    test_files = [Path(item.fspath) for item in session.items if hasattr(item, 'fspath')]
    gremlin_session.test_files = list(set(test_files))

    gremlin_session.total_tests = len(session.items)
    if session.items and _rerunfailures_is_loaded(session.config):
        gremlin_session.mutant_timeout = mutant_timeout_for_items(
            gremlin_session.mutant_attempt_timeout or gremlin_session.mutant_timeout,
            gremlin_session.mutant_timeout,
            session.items,
        )

    # Normalize node IDs for subprocess execution.
    # In some contexts (e.g. pytester) node IDs can include absolute paths, and
    # some plugins (e.g. pytest-test-categories) add display suffixes like
    # "[SMALL]" which are not valid when passed back to pytest.
    rootdir = _get_rootdir(session.config)
    node_ids = [item.nodeid for item in session.items]
    normalized_node_ids = _make_node_ids_relative(node_ids, rootdir)
    gremlin_session.test_node_ids = {node_id: node_id for node_id in normalized_node_ids}

    name_to_nodes: dict[str, list[str]] = {}
    for node_id in normalized_node_ids:
        func_name = node_id.split('::')[-1]
        name_to_nodes.setdefault(func_name, []).append(node_id)
    gremlin_session.test_name_to_node_ids = name_to_nodes

    source_files = _discover_source_files(session, gremlin_session)
    gremlin_session.source_files = source_files
    if source_files:
        _reject_argument_files_gremlin_runs_cannot_read(session.config, rootdir)
        tests = [(item.path, node_id) for item, node_id in zip(session.items, normalized_node_ids, strict=True)]
        _reject_node_ids_gremlin_runs_cannot_resolve(tests, rootdir)

    gremlin_session.cache_key_inputs = _cache_key_inputs(gremlin_session, session.config, source_files, rootdir)

    if gremlin_session.xdist_active and not session.items:
        logger.debug(
            'pytest_collection_finish: xdist controller has zero items; '
            'deferring gremlin generation to pytest_sessionfinish'
        )
        return

    _generate_gremlins(gremlin_session, source_files, rootdir)


def _reject_node_ids_gremlin_runs_cannot_resolve(tests: Sequence[tuple[Path, str]], rootdir: Path) -> None:
    """Stop a run that has sources to mutate when no test has a node id naming its file from the rootdir (#690).

    ``tests`` pairs each test's file with the node id gremlin runs are given for it.
    """
    unresolved = node_ids_that_do_not_resolve(rootdir, tests)
    if tests and len(unresolved) == len(tests):
        raise pytest.UsageError(node_id_mismatch_message(unresolved, rootdir))


def _cache_key_inputs(
    gremlin_session: GremlinSession, config: pytest.Config, source_files: dict[str, str], rootdir: Path
) -> _CacheKeyInputs | None:
    """Gather at collection what the cache keys need, so they can be computed once the pre-scan has run."""
    if not gremlin_session.cache_enabled:
        return None
    return _CacheKeyInputs(
        source_files=source_files,
        rootdir=rootdir,
        test_file_patterns=_test_file_patterns(gremlin_session, config),
        import_search_directories=_import_search_directories(gremlin_session, config),
        import_finders=_editable_install_finders(config),
        plugin_modules=_plugin_manager_modules(config),
    )


def _key_the_cache(
    gremlin_session: GremlinSession, recorded_modules: Mapping[str, frozenset[tuple[str, str]]] | None
) -> None:
    """Hash every source and test file for the cache keys, with the modules the pre-scan recorded, then prune.

    Nothing reads the hashes or prunes before this runs, so no key is computed without the record (#1302).
    """
    inputs = gremlin_session.cache_key_inputs
    if inputs is None:
        return
    files_by_name, digests = (
        (None, None) if recorded_modules is None else _recorded_paths(inputs.rootdir, recorded_modules)
    )
    _hash_sources_and_tests_for_cache(
        gremlin_session,
        inputs.source_files,
        inputs.rootdir,
        inputs.test_file_patterns,
        inputs.import_search_directories,
        import_finders=inputs.import_finders,
        plugin_modules=inputs.plugin_modules,
        prescan_import_path=inputs.prescan_import_path,
        recorded_modules=files_by_name,
        recorded_digests=digests,
    )
    _prune_stale_cache_rows(gremlin_session)


def _recorded_paths(
    rootdir: Path, recorded_modules: Mapping[str, frozenset[tuple[str, str]]]
) -> tuple[dict[str, frozenset[Path]], dict[Path, str]]:
    """Return the recorded files as the walk spells them, and the digests the pre-scan took of them.

    A file under ``rootdir`` is spelled through it. Every digest a file was recorded with is kept, sorted, so the
    order the pre-scan shards wrote in cannot change a key.
    """
    real_rootdir = Path(os.path.realpath(rootdir))

    def as_walked(file: str) -> Path:
        real = Path(os.path.realpath(file))
        return rootdir / real.relative_to(real_rootdir) if real.is_relative_to(real_rootdir) else real

    files_by_name: dict[str, frozenset[Path]] = {}
    digests_by_file: dict[Path, set[str]] = {}
    for name, entries in recorded_modules.items():
        walked = [(as_walked(file), digest) for file, digest in entries]
        files_by_name[name] = frozenset(path for path, _ in walked)
        for path, digest in walked:
            digests_by_file.setdefault(path, set()).add(digest)
    return files_by_name, {path: '+'.join(sorted(digests)) for path, digests in digests_by_file.items()}


def _names_outside_rootdir(rootdir: Path, recorded_modules: Mapping[str, frozenset[Path]]) -> dict[Path, str]:
    """Return each recorded file outside ``rootdir`` with the module names it was loaded as, sorted and joined."""
    names_by_file: dict[Path, set[str]] = {}
    for name, files in recorded_modules.items():
        for path in files:
            if not path.is_relative_to(rootdir):
                names_by_file.setdefault(path, set()).add(name)
    return {path: ','.join(sorted(names)) for path, names in names_by_file.items()}


def _follow_import_path_changes(rootdir: Path, memo: _KeyMemo) -> None:
    """Note the project files an import could load instead of what the walk resolved, and what they reach.

    When a reached file changes the import path, an import can load any file of its name, even one the walk resolved
    elsewhere or not at all, and a gremlin that takes a branch the pre-scan never took can import a name the record
    does not hold (#1302). Every project file that an imported name could name, other than a file every importer of
    the name resolved it to, goes into every key with its reach; their own imports are followed in turn. An import
    that exists nowhere adds nothing. Without a pre-scan record the gremlins whose reach changes the import path are
    not cached instead. A directory link gives the files behind it a second module name that the index of names does
    not hold, so with one in the project every file a computed import can load goes into every key too (#1329).

    The other sweeps skip hidden directories, but the directory a file adds to the path may be one. Its name may be
    computed, and the file that adds it may be one no walk reaches, because only a computed import loads it. So once an
    import can load a file the walk did not resolve, every hidden directory is swept. When they hold more files than
    are worth parsing, every key covers all of them by content instead, which needs no parsing to be sound.
    """
    can_load_an_alternative = _any_import_can_load_an_alternative(memo)
    if not can_load_an_alternative and not memo.files_with_unresolved_imports:
        return
    if can_load_an_alternative:
        _walk_alternative_imports(rootdir, memo)
    _sweep_hidden_directories(memo)
    if not can_load_an_alternative or memo.is_hidden_search_over_its_limit:
        return
    are_too_many_to_follow = memo.python_files_by_hidden_directory.total() > _HIDDEN_FILES_TO_FOLLOW
    if not are_too_many_to_follow:
        _walk_alternative_imports(rootdir, memo)
    if memo.directory_links or are_too_many_to_follow:
        memo.reach_of_import_path_changes |= _files_a_computed_import_can_load(rootdir, memo)


def _walk_alternative_imports(rootdir: Path, memo: _KeyMemo) -> None:
    while True:
        alternatives = {
            path
            for name, resolved in list(memo.files_every_importer_resolved.items())
            for path in _project_files_named(rootdir, name, memo)
            if path not in resolved
        } - memo.alternative_import_files
        if not alternatives:
            return
        memo.alternative_import_files |= alternatives
        memo.reach_of_import_path_changes |= _project_reach(rootdir, sorted(alternatives), memo)


_VERSION_CONTROL_DIRECTORY_NAMES = frozenset({'.git', '.hg', '.svn', '.jj'})


# Hidden directories can be large: a checkout of this project with 20 worktrees in .worktrees holds 10,000 Python files.
# Parsing a file takes about 0.7 ms and hashing one about 0.1 ms, so beyond the first limit files are only hashed, and
# beyond either of the others the gremlins that depend on the search are not cached.
_HIDDEN_FILES_TO_FOLLOW = 1_000
_HIDDEN_FILES_TO_READ = 20_000
_HIDDEN_ENTRIES_TO_LIST = 200_000


def _sweep_hidden_directories(memo: _KeyMemo) -> None:
    """Add every hidden directory the sweeps skipped to them, with the hidden ones inside it, up to the limits (#1329).

    Version control directories and virtual environments stay out, and so does the environment this run uses, which
    has no ``pyvenv.cfg`` when conda or pixi made it.
    """
    while not memo.is_hidden_search_over_its_limit:
        found = sorted(
            directory
            for directory in memo.skipped_directories.difference(memo.swept_hidden_directories)
            if directory.name not in _VERSION_CONTROL_DIRECTORY_NAMES
            and directory not in memo.running_environments
            and not _is_file(directory / 'pyvenv.cfg')
        )
        if not found:
            return
        memo.swept_hidden_directories = (*memo.swept_hidden_directories, *found)
        memo.sweeps_of_rootdir = None
        memo.project_files_by_module_name = None
        for directory in found:
            memo.entries_by_hidden_directory[directory] = 0
            _sweep((directory, True), memo)


def _note_hidden_entries(directory: Path, subdirectories: list[str], files: list[str], memo: _KeyMemo) -> None:
    """Count what a sweep of the hidden ``directory`` listed, and note the largest one once a limit is passed."""
    if memo.is_hidden_search_over_its_limit:
        return
    memo.entries_by_hidden_directory[directory] += len(subdirectories) + len(files)
    memo.python_files_by_hidden_directory[directory] += sum(name.endswith('.py') for name in files)
    for counts, limit, kind in (
        (memo.python_files_by_hidden_directory, _HIDDEN_FILES_TO_READ, 'Python files'),
        (memo.entries_by_hidden_directory, _HIDDEN_ENTRIES_TO_LIST, 'files and directories'),
    ):
        if counts.total() > limit:
            largest = counts.most_common(1)[0][0]
            memo.missed_at_the_top[largest] = f'hidden directories hold more than {limit:,} {kind}, this one the most'
            memo.is_hidden_search_over_its_limit = True
            return


def _running_environments(rootdir: Path) -> tuple[Path, ...]:
    """Return the real directories under rootdir that the running interpreter is installed in."""
    real_rootdir = Path(os.path.realpath(rootdir))
    prefixes = {Path(os.path.realpath(sys.prefix)), Path(os.path.realpath(sys.base_prefix))}
    return tuple(prefix for prefix in prefixes if prefix != real_rootdir and prefix.is_relative_to(real_rootdir))


def _hidden_import_directories(rootdir: Path, import_path: Iterable[Path], memo: _KeyMemo) -> tuple[Path, ...]:
    """Return the directories on ``import_path`` that hold project code and that the sweeps would skip (#1329).

    Such a directory is under rootdir, in or below one a sweep skips. Installed code is not project code: a virtual
    environment, ``site-packages``, or the running interpreter when it is installed under rootdir (a conda or pixi
    environment has no ``pyvenv.cfg``).
    """
    real_rootdir = Path(os.path.realpath(rootdir))
    interpreters = _running_environments(rootdir)
    hidden: dict[Path, None] = {}
    for entry in import_path:
        real = Path(os.path.realpath(entry))
        if not real.is_relative_to(real_rootdir) or any(real.is_relative_to(prefix) for prefix in interpreters):
            continue
        directory = rootdir / real.relative_to(real_rootdir)
        below_rootdir = _directories_to_rootdir(rootdir, directory, memo)[:-1]
        if (
            any(_is_skipped_directory(part) for part in below_rootdir)
            and not _holds_installed_code(rootdir, directory, memo)
            and os.path.isdir(directory)  # noqa: PTH112 - Path.is_dir raises below a directory that cannot be searched
        ):
            hidden[directory] = None
    return tuple(hidden)


def _any_import_can_load_an_alternative(memo: _KeyMemo) -> bool:
    """Whether some file changes the import path, in a run whose pre-scan record lets every key allow for that."""
    return bool(memo.files_changing_the_import_path) and not memo.has_no_prescan_record


def _project_files_named(rootdir: Path, name: tuple[str, ...], memo: _KeyMemo) -> list[Path]:
    """Return the files under rootdir that an import of ``name`` could load, its parent packages' included."""
    if memo.project_files_by_module_name is None:
        memo.project_files_by_module_name = _project_files_by_module_name(rootdir, memo)
    found: list[Path] = []
    for path in memo.project_files_by_module_name.get(name[-1], ()):
        module_directory = path.parent if path.name == '__init__.py' else path.with_suffix('')
        if module_directory.parts[-len(name) :] != name:
            continue
        found.append(path)
        package = module_directory.parent
        for _ in name[:-1]:
            if _is_listed_file(str(package / '__init__.py'), memo):
                found.append(package / '__init__.py')
            package = package.parent
    return found


def _project_files_by_module_name(rootdir: Path, memo: _KeyMemo) -> dict[str, tuple[Path, ...]]:
    """Index every ``.py`` file the sweeps of rootdir see by the last part of the module name it can be."""
    index: dict[str, list[Path]] = {}
    for sweep in _sweeps_of_rootdir(rootdir, memo):
        for path in _swept_files(sweep, memo):
            index.setdefault(path.parent.name if path.name == '__init__.py' else path.stem, []).append(path)
    return {name: tuple(paths) for name, paths in index.items()}


def _report_links_the_keys_do_not_cover(rootdir: Path, memo: _KeyMemo) -> None:
    links = ', '.join(_path_in_a_key(rootdir, link) for link in _links_the_sweeps_do_not_cover(rootdir, memo))
    links = _neutralize_control_characters(links)
    _report_diagnostic(
        f'pytest-gremlins: a directory link leads to code the cache keys do not cover ({links}), so the gremlins an '
        'import through it could affect are neither read from nor written to the cache. Verdicts are not affected; '
        'those gremlins are run again.'
    )


_DIRECTORIES_NAMED_IN_A_NOTICE = 5


def _report_directories_the_scans_missed(rootdir: Path, missed: Mapping[Path, str]) -> None:
    named = [f'{_path_in_a_key(rootdir, path)}: {reason}' for path, reason in sorted(missed.items())]
    beyond = len(named) - _DIRECTORIES_NAMED_IN_A_NOTICE
    listed = '; '.join(named[:_DIRECTORIES_NAMED_IN_A_NOTICE]) + (f'; and {beyond} more' if beyond > 0 else '')
    listed = _neutralize_control_characters(listed)
    _report_diagnostic(
        f'pytest-gremlins: could not list every directory the cache keys depend on ({listed}), so the gremlins that '
        'code in there could affect are neither read from nor written to the cache. Verdicts are not affected; those '
        'gremlins are run again.'
    )


def _report_an_uncacheable_run() -> None:
    _report_diagnostic(
        'pytest-gremlins: the coverage pre-scan left no complete record of the modules it loaded, so no gremlin result '
        'is read from or written to the cache in this run. Verdicts are not affected; every gremlin is run again.'
    )


def _hash_sources_and_tests_for_cache(
    gremlin_session: GremlinSession,
    source_files: dict[str, str],
    rootdir: Path,
    test_file_patterns: tuple[str, ...] = DEFAULT_TEST_FILE_PATTERNS,
    import_search_directories: tuple[Path, ...] = (),
    *,
    import_finders: tuple[object, ...] = (),
    plugin_modules: tuple[str, ...] = (),
    prescan_import_path: tuple[Path, ...] = (),
    recorded_modules: Mapping[str, frozenset[Path]] | None = None,
    recorded_digests: Mapping[Path, str] | None = None,
) -> None:
    """Record content hashes of the source and test files that key the incremental cache.

    Without these hashes the cache can neither store nor replay a verdict, so every gremlin runs again. Test hashes are
    keyed by the file part of the normalized node ids, so a test binds to its own file's hash by exact lookup and the
    keys are the same with or without xdist. ``test_file_patterns`` are the ``python_files`` globs that tell a test file
    from a helper; ``import_search_directories`` holds the directories under rootdir an absolute import can resolve in
    besides rootdir itself: the ini ``pythonpath`` entries and the ``sys.path`` entries under rootdir when pytest was
    configured (``PYTHONPATH``, a ``.pth`` file's directories); ``import_finders`` are the ``sys.meta_path`` finders an
    editable install added, asked where a top-level module lives; ``plugin_modules`` are the modules the plugin manager
    imports by name (``-p``, ``PYTEST_PLUGINS``), whose reach is in every key; ``prescan_import_path`` holds the
    directories the coverage pre-scan saw on ``sys.path``; ``recorded_modules`` holds each module name the coverage
    pre-scan loaded with the project files it came from. An import of a recorded name also reaches those files, and a
    recorded file no walk reaches is in every key. ``recorded_digests`` holds the digest the pre-scan
    took of each recorded file. A recorded file outside rootdir enters a key as its module names and that digest, never
    its path, which a temporary directory changes every run.
    """
    if not gremlin_session.cache_enabled:
        return
    hasher = ContentHasher()
    test_files = {node_id.split('::')[0] for node_id in gremlin_session.test_node_ids}
    memo = _KeyMemo(
        import_search_directories=tuple(Path(os.path.normpath(entry)) for entry in import_search_directories),
        import_finders=import_finders,
        recorded_files_by_name=dict(recorded_modules or {}),
        recorded_files=frozenset[Path]().union(*(recorded_modules or {}).values()),
        recorded_digests=dict(recorded_digests or {}),
        names_outside_rootdir=_names_outside_rootdir(rootdir, recorded_modules or {}),
        has_no_prescan_record=recorded_modules is None,
    )
    real_rootdir = Path(os.path.realpath(rootdir))
    memo.running_environments = frozenset(
        rootdir / environment.relative_to(real_rootdir) for environment in _running_environments(rootdir)
    )
    memo.swept_hidden_directories = _hidden_import_directories(
        rootdir, [*memo.import_search_directories, *prescan_import_path], memo
    )
    memo.import_search_directories = tuple(
        dict.fromkeys([*memo.import_search_directories, *memo.swept_hidden_directories])
    )
    # A file part pytest left empty (a test outside rootdir) cannot say which file the test lives in.
    hashed_test_files = [test_file for test_file in test_files if test_file and (rootdir / test_file).is_file()]
    # The order is required: test files, plugin files, the run's reach, import path changes, then the keys. Every key
    # reads what the whole walk noted (files with unresolved imports, files changing the import path, the files every
    # importer of a name resolved), so no key may be computed before the last file is walked. The run's reach
    # includes the plugin files and every test file's reach, so both are walked before it is taken.
    _walk_every_test_file_under_rootdir(rootdir, hashed_test_files, test_file_patterns, memo)
    memo.plugin_files = _plugin_module_files(rootdir, plugin_modules, memo)
    memo.run_reach = _project_reach(
        rootdir, [*(Path(file_path) for file_path in source_files), *memo.plugin_files], memo
    ).union(*memo.reach_by_test_file.values())
    _follow_import_path_changes(rootdir, memo)
    for test_file in hashed_test_files:
        if _misses_a_helper(rootdir, test_file, memo) or _cannot_be_keyed(
            _test_file_reach(rootdir, test_file, test_file_patterns, memo), rootdir, memo
        ):
            continue
        gremlin_session.test_hashes[test_file] = _hash_test_file_with_conftests(
            hasher, rootdir, test_file, test_file_patterns, memo
        )
    _hash_sources_with_their_reach(gremlin_session, source_files, rootdir, hasher, memo)
    if memo.a_link_left_a_file_without_a_key:
        _report_links_the_keys_do_not_cover(rootdir, memo)
    if memo.missed_directories_that_cost_a_key:
        _report_directories_the_scans_missed(rootdir, memo.missed_directories_that_cost_a_key)


def _walk_every_test_file_under_rootdir(
    rootdir: Path, test_files: list[str], test_file_patterns: tuple[str, ...], memo: _KeyMemo
) -> None:
    """Walk every test file under rootdir by name, not just the selected ones (#1302).

    Which targets no test reaches, and the static reach a computed-name import widens a key to, then do not depend
    on which tests or test roots a run selected, so a run of one test root reads the keys a full run wrote.
    """
    sweeps = sorted(
        {*(_helper_sweep(rootdir, test_file) for test_file in test_files), *_sweeps_of_rootdir(rootdir, memo)}
    )
    swept = [
        path.relative_to(rootdir).as_posix()
        for sweep in sweeps
        for path in _swept_test_files(sweep, test_file_patterns, memo)
    ]
    for test_file in dict.fromkeys([*test_files, *swept]):
        _test_file_reach(rootdir, test_file, test_file_patterns, memo)


def _hash_sources_with_their_reach(
    gremlin_session: GremlinSession,
    source_files: dict[str, str],
    rootdir: Path,
    hasher: ContentHasher,
    memo: _KeyMemo,
) -> None:
    """Hash each target with the project files it reaches and with every target no test reaches (#1302).

    A target that no test file, conftest or helper reaches through static imports is loaded some way the walk
    cannot see, so it and its own reach go into every key, as does a plugin module the plugin manager imports. A
    reach that holds a computed-name import also holds every target, every file the run reaches statically and every
    file the sweeps of rootdir see (#1329).
    """
    reached_by_tests = frozenset[Path]().union(*memo.reach_by_test_file.values())
    unreached_targets = [Path(file_path) for file_path in source_files if Path(file_path) not in reached_by_tests]
    loaded_unseen = sorted(memo.recorded_files - memo.run_reach)
    in_every_key = _project_reach(rootdir, [*unreached_targets, *memo.plugin_files, *loaded_unseen], memo)
    in_every_key |= memo.reach_of_import_path_changes
    for file_path, source in source_files.items():
        target = Path(file_path)
        # A whole import cycle shares one reach, so its targets share one digest; the target's own part is harmless.
        reached = _project_reach(rootdir, [target], memo) | in_every_key
        if _cannot_be_keyed(reached, rootdir, memo):
            continue
        parts = [hasher.hash_string(source)]
        if reached - {target} or _holds_an_unresolved_import(reached, memo):
            parts.append(_widened_reach_digest(hasher, rootdir, reached, reached, memo))
        if _any_import_can_load_an_alternative(memo):
            parts.append(f'{_CHANGED_IMPORT_PATH_KEY_POLICY}|{_directory_links_part(rootdir, memo)}')
        gremlin_session.source_hashes[file_path] = hasher.hash_string('|'.join(parts)) if len(parts) > 1 else parts[0]


def _cannot_be_keyed(reached: frozenset[Path], rootdir: Path, memo: _KeyMemo) -> bool:
    """Whether no key over ``reached`` would be sound, so what it keys is neither read from nor written to the cache.

    That is so when it needs the pre-scan's record. It is also so when an import could load any file the sweeps of
    rootdir see, but they did not see everything: a directory could not be listed, or a directory link leads to one
    no sweep listed. An edit there would change no key (#1329).
    """
    if _needs_the_record(reached, rootdir, memo):
        return True
    depends_on_the_sweeps = _holds_an_unresolved_import(reached, memo) or _any_import_can_load_an_alternative(memo)
    if not depends_on_the_sweeps:
        return False
    missed = _directories_the_sweeps_missed(rootdir, memo)
    memo.missed_directories_that_cost_a_key.update(missed)
    leads_out = bool(_links_the_sweeps_do_not_cover(rootdir, memo))
    memo.a_link_left_a_file_without_a_key |= leads_out
    return bool(missed) or leads_out


def _misses_a_helper(rootdir: Path, test_file: str, memo: _KeyMemo) -> bool:
    """Whether the sweep for the helpers in every key of ``test_file`` could not list a directory (#1329)."""
    missed = _sweep(_helper_sweep(rootdir, test_file), memo).missed
    memo.missed_directories_that_cost_a_key.update(missed)
    return bool(missed)


def _needs_the_record(reached: frozenset[Path], rootdir: Path, memo: _KeyMemo) -> bool:
    """Whether a key over ``reached`` would be unsound without the pre-scan's record, so it must not be computed.

    A file that changes the import path can make an import load a file no static walk names. A reach that holds a
    computed import is widened to every file such an import can load, so a change anywhere in them counts.
    """
    if not memo.has_no_prescan_record or not memo.files_changing_the_import_path:
        return False
    widened = (
        reached | _files_a_computed_import_can_load(rootdir, memo)
        if _holds_an_unresolved_import(reached, memo)
        else reached
    )
    return not widened.isdisjoint(memo.files_changing_the_import_path)


def _holds_an_unresolved_import(reached: frozenset[Path], memo: _KeyMemo) -> bool:
    return not reached.isdisjoint(memo.files_with_unresolved_imports)


def _plugin_manager_modules(config: pytest.Config) -> tuple[str, ...]:
    """Return the modules the plugin manager imports by name; only cache keys need them.

    These are the ``-p`` and ``PYTEST_PLUGINS`` names, then the ``pytest11`` entry-point plugins pytest loaded, so
    ``PYTEST_DISABLE_PLUGIN_AUTOLOAD`` and ``-p no:<name>`` are respected. Only names that resolve to project files
    are walked, so a plugin installed in site-packages adds nothing to a key.
    """
    named = _plugin_manager_module_names(getattr(config.option, 'plugins', None), os.environ)
    return tuple(dict.fromkeys([*named, *_entry_point_plugin_modules(config)]))


def _entry_point_plugin_modules(config: pytest.Config) -> list[str]:
    """Return the modules of the ``pytest11`` entry-point plugins the plugin manager loaded, other than ours.

    The module is the part of the entry point's value before the colon, so an entry point that names an object
    (``pkg.plugin:PLUGIN``) gives the module that builds it, wherever the object's class lives. pluggy registers each
    entry-point plugin under the entry point's name, and lists only those it loaded, so one that ``-p no:<name>``
    blocks is left out. pytest-gremlins' own modules are left out too, as the pre-scan record leaves them out.
    """
    plugin_manager = config.pluginmanager
    modules = [
        entry_point.module
        for plugin, distribution in plugin_manager.list_plugin_distinfo()
        for entry_point in distribution.entry_points
        if entry_point.group == 'pytest11' and entry_point.name == plugin_manager.get_name(plugin)
    ]
    return [module for module in modules if module.partition('.')[0] != 'pytest_gremlins']


def _plugin_manager_module_names(
    option_plugins: Sequence[str] | None, environment: Mapping[str, str]
) -> tuple[str, ...]:
    """Return the ``-p`` names that are not ``no:`` blocks, then the ``PYTEST_PLUGINS`` names, each once."""
    named = [name for name in option_plugins or () if not name.startswith('no:')]
    from_environment = [name.strip() for name in environment.get('PYTEST_PLUGINS', '').split(',')]
    return tuple(dict.fromkeys(name for name in [*named, *from_environment] if name))


def _plugin_module_files(rootdir: Path, plugin_modules: tuple[str, ...], memo: _KeyMemo) -> tuple[Path, ...]:
    """Return the project files the plugin manager's module names resolve to, looked up as rootdir would.

    A name that resolves into a virtual environment under rootdir is an installed package, keyed by nothing.
    """
    importer = rootdir / '__plugin_manager__.py'
    resolved = (path for name in plugin_modules for path in _module_files(rootdir, importer, name.split('.'), 0, memo))
    return tuple(dict.fromkeys(path for path in resolved if _is_project_file(rootdir, path, memo)))


# Part of every digest over a reach that holds a computed import. v1.19.0 widened such a digest to the run's static
# reach only, so a digest without this tag can equal one it wrote. The rf24 marker retires every row v1.19.0 wrote.
# Change this tag or the marker whenever what the digest covers grows, or when a key that used to be computed no longer
# is: what an older key left out may be gone by the first run that would have noticed it (#1329).
_COMPUTED_IMPORT_KEY_POLICY = 'computed-import-hidden-directories-1329'
# The same for every target's key when a file changes the import path: v1.19.0 left directory links out of it.
_CHANGED_IMPORT_PATH_KEY_POLICY = 'changed-import-path-hidden-directories-1329'


def _widened_reach_digest(
    hasher: ContentHasher, rootdir: Path, reached: frozenset[Path], walked: frozenset[Path], memo: _KeyMemo
) -> str:
    """Digest ``reached``, or with every file a computed import can load when a ``walked`` file holds one (#1329).

    That whole set is digested once per run and shared, so widening many keys costs one pass over it. The digest also
    holds where each directory link leads, because pointing one elsewhere changes no file.
    """
    if not _holds_an_unresolved_import(walked, memo):
        return _reach_digest(hasher, rootdir, reached, memo)
    loadable = _files_a_computed_import_can_load(rootdir, memo)
    beyond_loadable = reached - loadable
    whole = _reach_digest(hasher, rootdir, loadable, memo)
    beyond = f'|{_reach_digest(hasher, rootdir, beyond_loadable, memo)}' if beyond_loadable else ''
    links = _directory_links_part(rootdir, memo)
    return hasher.hash_string(f'{_COMPUTED_IMPORT_KEY_POLICY}|{links}|{whole}{beyond}')


def _directory_links_part(rootdir: Path, memo: _KeyMemo) -> str:
    """Return every directory link the sweeps met with the directory it finally leads to, as JSON."""
    real_rootdir = Path(os.path.realpath(rootdir))
    links = {
        _path_in_a_key(rootdir, link): _path_in_a_key(real_rootdir, target)
        for link, target in memo.directory_links.items()
    }
    return json.dumps(links, sort_keys=True)


def _path_in_a_key(rootdir: Path, path: Path) -> str:
    return (path.relative_to(rootdir) if path.is_relative_to(rootdir) else path).as_posix()


def _links_the_sweeps_do_not_cover(rootdir: Path, memo: _KeyMemo) -> tuple[Path, ...]:
    """Return the directory links that lead to a directory no sweep of rootdir listed, in path order.

    A sweep never goes through a link it meets, so links cannot send it in a loop or out of the project. The target
    must then have been listed under its own path, or below a top-level directory of rootdir that is itself a link.
    """
    if memo.links_the_sweeps_do_not_cover is None:
        listed = frozenset[Path]().union(*(_sweep(sweep, memo).listed for sweep in _sweeps_of_rootdir(rootdir, memo)))
        memo.links_the_sweeps_do_not_cover = tuple(
            sorted(link for link, target in memo.directory_links.items() if target not in listed)
        )
    return memo.links_the_sweeps_do_not_cover


def _directories_the_sweeps_missed(rootdir: Path, memo: _KeyMemo) -> dict[Path, str]:
    """Return each directory the sweeps of rootdir should have listed and did not, with the reason."""
    sweeps = _sweeps_of_rootdir(rootdir, memo)
    missed = dict(memo.missed_at_the_top)
    for sweep in sweeps:
        missed.update(_sweep(sweep, memo).missed)
    return missed


def _files_a_computed_import_can_load(rootdir: Path, memo: _KeyMemo) -> frozenset[Path]:
    """Return the run's static reach and every ``.py`` file the sweeps of rootdir see (#1329).

    A computed name can load a project module that nothing else reaches and the pre-scan never loaded, because only a
    mutated branch runs the import. The swept files are hashed, not walked: walking them would add to what the walk
    notes for keys that hold no computed import. What they import is among them, unless it is in a directory the sweeps
    skip.
    """
    if memo.files_a_computed_import_can_load is None:
        swept = {path for sweep in _sweeps_of_rootdir(rootdir, memo) for path in _swept_files(sweep, memo)}
        in_view = memo.run_reach.union(swept)
        memo.files_a_computed_import_can_load = in_view | _reach_into_skipped_directories(rootdir, in_view, memo)
    return memo.files_a_computed_import_can_load


def _reach_into_skipped_directories(rootdir: Path, in_view: frozenset[Path], memo: _KeyMemo) -> frozenset[Path]:
    """Return what the files ``in_view`` reach outside it by naming a directory the sweeps skip, as ``env.limits`` does.

    The walk already followed the run's reach, so only the other files are read, and only an import that leaves
    ``in_view`` is followed: every file in it is read here for itself. Only a file whose text could import such a
    directory is parsed. The walk has a memo of its own, so what it notes does not affect the keys that hold no
    computed import.
    """
    names = sorted(name.encode() for name in memo.names_of_visible_skipped_directories)
    if not names:
        return frozenset()
    imports_a_name = _import_of_any(names)
    own_memo = _KeyMemo(
        import_search_directories=memo.import_search_directories,
        import_finders=memo.import_finders,
        recorded_files_by_name=memo.recorded_files_by_name,
        recorded_files=memo.recorded_files,
        file_bytes=memo.file_bytes,
    )
    outside: set[Path] = set()
    for path in sorted(in_view - memo.run_reach):
        source = _source_or_nothing(path, memo)
        if any(name in source for name in names) and imports_a_name.search(source):  # the first check is the fast one
            outside |= _import_targets_under(rootdir, None, path, own_memo) - in_view
    return _project_reach(rootdir, sorted(outside), own_memo)


def _import_of_any(names: Iterable[bytes]) -> re.Pattern[bytes]:
    """Return a pattern that finds the text of every import of one of ``names``, and little else.

    A name counts before a dot and another name, before ``import``, after ``import`` on the same logical line or inside
    the same parentheses, and as a whole string, which ``runpy.run_module`` can take. A bare mention does
    not: a tox environment can be called ``docs`` or ``lint``.
    """
    name = rb'(?<![A-Za-z0-9_])(?:' + b'|'.join(map(re.escape, names)) + rb')(?![A-Za-z0-9_])'
    gap = rb'(?:\s|\\)*+'
    rest_of_the_line = rb'(?:[^\n\\]|\\\r?\n|\\)*?'
    inside_parentheses = rb'(?:[^)#]|#[^\n]*+)*?'
    imports = (
        name + gap + rb'\.' + gap + rb'[^\W\d]',
        name + gap + rb'import(?![A-Za-z0-9_])',
        rb'import' + rest_of_the_line + name,
        rb'import\w*+' + gap + rb'\(' + inside_parentheses + name,
        rb'[\'"]' + name + rb'[\'"]',
    )
    return re.compile(b'|'.join(imports))


def _source_or_nothing(path: Path, memo: _KeyMemo) -> bytes:
    try:
        return _file_bytes(path, memo)
    except OSError:
        return b''


def _reach_digest(hasher: ContentHasher, rootdir: Path, reached: frozenset[Path], memo: _KeyMemo) -> str:
    """Hash the paths and contents of ``reached``; tests that reach the same files share one digest."""
    if reached not in memo.reach_digests:
        parts = sorted(_hash_part(hasher, rootdir, path, memo) for path in reached)
        memo.reach_digests[reached] = hasher.hash_string('|'.join(parts))
    return memo.reach_digests[reached]


def _prune_stale_cache_rows(gremlin_session: GremlinSession) -> None:
    """Drop cached rows that an edit stranded: same file, older source hash (#930).

    Runs in the controller only, after the coverage pre-scan, once the keys are computed (see ``_key_the_cache``).
    """
    if gremlin_session.cache is None:
        return
    hashes_by_prefix: dict[str, set[str]] = {}
    for file_path, source_hash in gremlin_session.source_hashes.items():
        hashes_by_prefix.setdefault(gremlin_file_prefix(file_path), set()).add(source_hash)
    gremlin_session.cache.prune_stale_sources(hashes_by_prefix)


def _test_file_patterns(gremlin_session: GremlinSession, config: pytest.Config) -> tuple[str, ...]:
    """Return the ``python_files`` globs pytest uses to collect test files; only the cache key needs them."""
    if not gremlin_session.cache_enabled:
        return DEFAULT_TEST_FILE_PATTERNS
    configured = config.getini('python_files')
    if not isinstance(configured, list) or not configured:
        return DEFAULT_TEST_FILE_PATTERNS
    return tuple(str(pattern) for pattern in configured)


def _import_search_directories(gremlin_session: GremlinSession, config: pytest.Config) -> tuple[Path, ...]:
    """Return the directories under rootdir an import can resolve in; only the cache key needs them.

    These are the ini ``pythonpath`` entries and every ``sys.path`` entry under rootdir when pytest was configured,
    which holds ``PYTHONPATH`` and the directories a path-style editable install's ``.pth`` file adds (#1302).
    """
    if not gremlin_session.cache_enabled:
        return ()
    entries = config.getini('pythonpath')
    ini_entries = [config.rootpath / str(entry) for entry in entries] if isinstance(entries, list) else []
    import_path = [Path(entry or os.curdir).absolute() for entry in config.stash.get(_configured_import_path_key, ())]
    under_rootdir = [entry for entry in import_path if entry.is_relative_to(config.rootpath)]
    return tuple(dict.fromkeys([*ini_entries, *under_rootdir]))


_STANDARD_FINDER_PACKAGES = frozenset(
    {
        '_frozen_importlib',
        '_frozen_importlib_external',
        'importlib',
        '_pytest',
        'pytest_gremlins',
        'six',
        '_virtualenv',
        '_distutils_hack',
    }
)


def _editable_install_finders(config: pytest.Config) -> tuple[object, ...]:
    """Return the ``sys.meta_path`` finders at configure time that are not Python's, pytest's or ours.

    A finder-style editable install (setuptools, hatch, scikit-build) maps a top-level name to its source tree with
    one of these instead of a ``sys.path`` entry (#1302). Only the cache key needs them. setuptools' distutils
    finder is not an install's and swaps distutils in or out when asked about ``distutils`` or ``pip``, so it is never
    asked.
    """
    return _finders_an_install_added(config.stash.get(_configured_import_finders_key, ()))


def _finders_an_install_added(finders: tuple[object, ...]) -> tuple[object, ...]:
    return tuple(
        finder for finder in finders if _finder_module(finder).partition('.')[0] not in _STANDARD_FINDER_PACKAGES
    )


def _finder_module(finder: object) -> str:
    owner = finder if isinstance(finder, type) else type(finder)
    return owner.__module__ or ''


@dataclass(frozen=True)
class _SweepResult:
    """What one sweep saw: its ``.py`` files, the real paths of the directories it listed, and those it could not.

    A directory that cannot be listed may still hold files Python can import, so a key that rests on a sweep must not
    be computed while ``missed`` holds one (#1329).
    """

    files: tuple[Path, ...]
    listed: frozenset[Path]
    missed: dict[Path, str]


@dataclass
class _KeyMemo:
    """Per-run memo: each test root is swept once, each file is parsed and hashed once, each import resolved once.

    Some fields are complete only after the walk in ``_hash_sources_and_tests_for_cache`` has visited every test
    file, plugin file and target: ``files_with_unresolved_imports``, ``files_changing_the_import_path``,
    ``files_every_importer_resolved``, ``names_a_finder_failed_on``, ``reach_by_test_file``, ``plugin_files``,
    ``run_reach``, ``directory_links``, ``skipped_directories``, ``names_of_visible_skipped_directories`` and
    ``missed_at_the_top``. The import-path pass that follows the walk adds to the last four, and only after it are
    ``alternative_import_files``, ``reach_of_import_path_changes``, ``swept_hidden_directories``,
    ``files_a_computed_import_can_load`` and ``links_the_sweeps_do_not_cover`` complete.
    Reading any of them earlier sees part of the run.
    """

    import_search_directories: tuple[Path, ...] = ()
    import_finders: tuple[object, ...] = ()
    finder_locations: dict[str, tuple[Path, ...]] = field(default_factory=dict)
    names_a_finder_failed_on: set[str] = field(default_factory=set)
    helpers_by_sweep: dict[tuple[Path, bool], tuple[Path, ...]] = field(default_factory=dict)
    results_by_sweep: dict[tuple[Path, bool], _SweepResult] = field(default_factory=dict)
    sweeps_of_rootdir: list[tuple[Path, bool]] | None = None
    missed_at_the_top: dict[Path, str] = field(default_factory=dict)
    helper_reach_by_sweep: dict[tuple[Path, bool], frozenset[Path]] = field(default_factory=dict)
    import_targets_by_file: dict[Path, frozenset[Path]] = field(default_factory=dict)
    import_targets_under_root: dict[tuple[Path, Path | None], frozenset[Path]] = field(default_factory=dict)
    reachable_from: dict[tuple[Path, Path | None], frozenset[Path]] = field(default_factory=dict)
    virtual_environments: dict[Path, bool] = field(default_factory=dict)
    installed_code_directories: dict[Path, bool] = field(default_factory=dict)
    files_named_in_an_environment: set[Path] = field(default_factory=set)
    project_files: dict[Path, bool] = field(default_factory=dict)
    files_by_directory: dict[str, frozenset[str] | None] = field(default_factory=dict)
    reach_by_test_file: dict[Path, frozenset[Path]] = field(default_factory=dict)
    reach_digests: dict[frozenset[Path], str] = field(default_factory=dict)
    files_with_unresolved_imports: set[Path] = field(default_factory=set)
    files_changing_the_import_path: set[Path] = field(default_factory=set)
    has_no_prescan_record: bool = False
    run_reach: frozenset[Path] = frozenset()
    test_file_names: dict[Path, bool] = field(default_factory=dict)
    module_files: dict[tuple[Path, tuple[str, ...], int], tuple[Path, ...]] = field(default_factory=dict)
    directories_to_rootdir: dict[Path, tuple[Path, ...]] = field(default_factory=dict)
    conftests_by_directory: dict[Path, tuple[Path, ...]] = field(default_factory=dict)
    file_hashes: dict[Path, str] = field(default_factory=dict)
    file_bytes: dict[Path, bytes] = field(default_factory=dict)
    dunder_all_by_file: dict[Path, tuple[str, ...] | None] = field(default_factory=dict)
    hash_parts: dict[Path, str] = field(default_factory=dict)
    plugin_files: tuple[Path, ...] = ()
    recorded_files_by_name: dict[str, frozenset[Path]] = field(default_factory=dict)
    recorded_files: frozenset[Path] = frozenset()
    recorded_digests: dict[Path, str] = field(default_factory=dict)
    names_outside_rootdir: dict[Path, str] = field(default_factory=dict)
    files_every_importer_resolved: dict[tuple[str, ...], frozenset[Path]] = field(default_factory=dict)
    alternative_import_files: set[Path] = field(default_factory=set)
    reach_of_import_path_changes: set[Path] = field(default_factory=set)
    running_environments: frozenset[Path] = frozenset()
    swept_hidden_directories: tuple[Path, ...] = ()
    skipped_directories: set[Path] = field(default_factory=set)
    names_of_visible_skipped_directories: set[str] = field(default_factory=set)
    entries_by_hidden_directory: collections.Counter[Path] = field(default_factory=collections.Counter)
    python_files_by_hidden_directory: collections.Counter[Path] = field(default_factory=collections.Counter)
    is_hidden_search_over_its_limit: bool = False
    project_files_by_module_name: dict[str, tuple[Path, ...]] | None = None
    files_a_computed_import_can_load: frozenset[Path] | None = None
    directory_links: dict[Path, Path] = field(default_factory=dict)
    links_the_sweeps_do_not_cover: tuple[Path, ...] | None = None
    a_link_left_a_file_without_a_key: bool = False
    missed_directories_that_cost_a_key: dict[Path, str] = field(default_factory=dict)


_UNREADABLE_FILE_HASH = 'unreadable'


def _file_hash(hasher: ContentHasher, path: Path, memo: _KeyMemo) -> str:
    """Hash ``path`` from the bytes the import walk read, so a file is read once and both see the same content.

    A file that cannot be read gets a marker no content hash can equal, so the key changes when it becomes
    unreadable and again when it is readable.
    """
    if path not in memo.file_hashes:
        try:
            memo.file_hashes[path] = hasher.hash_bytes(_file_bytes(path, memo))
        except OSError:
            memo.file_hashes[path] = _UNREADABLE_FILE_HASH
    return memo.file_hashes[path]


def _file_bytes(path: Path, memo: _KeyMemo) -> bytes:
    if path not in memo.file_bytes:
        memo.file_bytes[path] = path.read_bytes()
    return memo.file_bytes[path]


def _hash_part(hasher: ContentHasher, rootdir: Path, path: Path, memo: _KeyMemo) -> str:
    """Return ``<path>:<content hash>``, the path relative to rootdir when it is under it (a target may not be)."""
    if path not in memo.hash_parts:
        memo.hash_parts[path] = (
            _loaded_module_part(hasher, path, memo)
            if path in memo.names_outside_rootdir
            else f'{(path.relative_to(rootdir) if path.is_relative_to(rootdir) else path).as_posix()}:'
            f'{_file_hash(hasher, path, memo)}'
        )
    return memo.hash_parts[path]


def _loaded_module_part(hasher: ContentHasher, path: Path, memo: _KeyMemo) -> str:
    """Return ``<module names>:<digest>`` for a recorded file outside rootdir, whose path may change every run.

    The digest is the one the pre-scan took when it wrote the record, because the file may be gone by now.
    """
    digest = memo.recorded_digests.get(path) or _file_hash(hasher, path, memo)
    return f'module {memo.names_outside_rootdir[path]}:{digest}'


def _directories_to_rootdir(rootdir: Path, directory: Path, memo: _KeyMemo) -> tuple[Path, ...]:
    """Return ``directory`` and each parent up to rootdir, nearest first; empty when it is outside rootdir."""
    if directory not in memo.directories_to_rootdir:
        chain: list[Path] = []
        if directory.is_relative_to(rootdir):
            current = directory
            while current != rootdir:
                chain.append(current)
                current = current.parent
            chain.append(rootdir)
        memo.directories_to_rootdir[directory] = tuple(chain)
    return memo.directories_to_rootdir[directory]


def _conftests_on_path(rootdir: Path, directory: Path, memo: _KeyMemo) -> tuple[Path, ...]:
    if directory not in memo.conftests_by_directory:
        candidates = (d / 'conftest.py' for d in _directories_to_rootdir(rootdir, directory, memo))
        memo.conftests_by_directory[directory] = tuple(path for path in candidates if path.is_file())
    return memo.conftests_by_directory[directory]


def _hash_test_file_with_conftests(
    hasher: ContentHasher,
    rootdir: Path,
    test_file: str,
    test_file_patterns: tuple[str, ...] = DEFAULT_TEST_FILE_PATTERNS,
    memo: _KeyMemo | None = None,
) -> str:
    """Hash a test file with its conftests, the helper modules in its test root and the test files it imports.

    A fixture edited in a conftest changes what the test does, so it must change the key (#702). So does an edit
    to a helper module the test or a conftest imports (#760), or to another test file they import (#910).
    ``memo`` lets a run read each test root once, not once per test file.
    """
    memo = memo if memo is not None else _KeyMemo()
    test_path = rootdir / test_file
    parts = [_file_hash(hasher, test_path, memo)]
    conftests = _conftests_on_path(rootdir, test_path.parent, memo)
    parts.extend(_hash_part(hasher, rootdir, conftest, memo) for conftest in conftests)
    sweep = _helper_sweep(rootdir, test_file)
    helpers = _helper_modules(sweep, test_file_patterns, memo)
    parts.extend(_hash_part(hasher, rootdir, helper, memo) for helper in helpers)
    imported = _imported_test_files(rootdir, sweep[0], [test_path, *conftests], test_file_patterns, memo)
    parts.extend(sorted(_hash_part(hasher, rootdir, path, memo) for path in imported - {test_path}))
    reached = _test_file_reach(rootdir, test_file, test_file_patterns, memo)
    imports = reached - {test_path}
    if imports or _holds_an_unresolved_import(reached, memo):
        parts.append(_widened_reach_digest(hasher, rootdir, imports, reached, memo))
    return hasher.hash_string('|'.join(parts)) if len(parts) > 1 else parts[0]


def _test_file_reach(
    rootdir: Path, test_file: str, test_file_patterns: tuple[str, ...], memo: _KeyMemo
) -> frozenset[Path]:
    """Return the project files a test file, its conftests and its test root's helpers reach (#1302)."""
    test_path = rootdir / test_file
    if test_path not in memo.reach_by_test_file:
        conftests = _conftests_on_path(rootdir, test_path.parent, memo)
        sweep = _helper_sweep(rootdir, test_file)
        helpers = _helper_modules(sweep, test_file_patterns, memo)
        memo.reach_by_test_file[test_path] = _project_reach(rootdir, [test_path, *conftests], memo) | _helper_reach(
            rootdir, sweep, helpers, memo
        )
    return memo.reach_by_test_file[test_path]


def _helper_reach(
    rootdir: Path, sweep: tuple[Path, bool], helpers: tuple[Path, ...], memo: _KeyMemo
) -> frozenset[Path]:
    """Return what the swept helpers reach; a ``pytest_plugins`` entry or ``-p`` can load one no test imports."""
    if sweep not in memo.helper_reach_by_sweep:
        memo.helper_reach_by_sweep[sweep] = _project_reach(rootdir, helpers, memo)
    return memo.helper_reach_by_sweep[sweep]


def _project_reach(rootdir: Path, entry_points: Iterable[Path], memo: _KeyMemo) -> frozenset[Path]:
    """Return the entry points and every project file they reach through static imports (#1302)."""
    reached: set[Path] = set()
    for entry_point in entry_points:
        reached |= _reachable_from(rootdir, None, entry_point, memo)
    return frozenset(reached)


def _helper_sweep(rootdir: Path, test_file: str) -> tuple[Path, bool]:
    """Return the directory to sweep for helpers and whether to recurse into it.

    The test root is the top-level directory under rootdir that holds the test file. A test file that sits
    directly in rootdir, or a rootdir that is the filesystem root, has no safe directory to sweep recursively,
    so the test file's own directory is read without recursing.
    """
    parts = Path(test_file).parts
    if len(parts) > 1 and rootdir != rootdir.parent:
        return rootdir / parts[0], True
    return (rootdir / test_file).parent, False


def _helper_modules(sweep: tuple[Path, bool], test_file_patterns: tuple[str, ...], memo: _KeyMemo) -> tuple[Path, ...]:
    """Return every helper ``.py`` file in the swept directory, in sorted path order (#760).

    A ``pytest_plugins`` module or a helper a test or conftest imports is not named by the test file, so the
    coarse rule hashes every helper there: an edit re-runs gremlins for every test file under that root, never
    replays a stale verdict. A helper is any Python file whose name matches no ``python_files`` pattern, that is
    not a ``conftest.py`` and is not under ``__pycache__``. Which files pytest collected in this run decides
    nothing (#910); test files reach a key only through the imports that name them.
    """
    if sweep not in memo.helpers_by_sweep:
        memo.helpers_by_sweep[sweep] = tuple(
            path for path in _swept_files(sweep, memo) if _is_helper_module(path, test_file_patterns)
        )
    return memo.helpers_by_sweep[sweep]


def _sweeps_of_rootdir(rootdir: Path, memo: _KeyMemo) -> list[tuple[Path, bool]]:
    """Return a sweep for rootdir's own files, each visible top-level directory and each hidden one added so far."""
    if memo.sweeps_of_rootdir is None:
        directories = [*_top_level_directories(rootdir, memo), *memo.swept_hidden_directories]
        memo.sweeps_of_rootdir = [(rootdir, False), *((directory, True) for directory in directories)]
    return memo.sweeps_of_rootdir


def _top_level_directories(rootdir: Path, memo: _KeyMemo) -> list[Path]:
    """Return the directories to sweep, noting a skipped one that is a link, or why there are none.

    A rootdir that is the filesystem root has no safe directory to sweep recursively, so only its own files are read.
    """
    if rootdir == rootdir.parent:
        memo.missed_at_the_top[rootdir] = 'directories below the filesystem root are not searched'
        return []
    try:
        entries = sorted(rootdir.iterdir())
    except OSError as error:
        memo.missed_at_the_top[rootdir] = _why_not_listed(error)
        return []
    directories: list[Path] = []
    for entry in entries:
        if not os.path.isdir(entry):  # noqa: PTH112 - Path.is_dir raises for a link into a locked directory
            continue
        if _is_skipped_directory(entry):
            _note_a_directory_link(entry, memo)
            _note_a_skipped_directory(entry, memo)
        else:
            directories.append(entry)
    return directories


def _why_not_listed(error: OSError) -> str:
    return error.strerror or type(error).__name__


_SKIPPED_DIRECTORY_NAMES = frozenset({'__pycache__', 'site-packages', 'dist-packages', 'node_modules'})


def _is_skipped_directory(directory: Path) -> bool:
    """Whether a sweep skips ``directory``: a hidden one, a virtual environment, or one that holds installed code."""
    return (
        directory.name.startswith('.')
        or directory.name in _SKIPPED_DIRECTORY_NAMES
        or _is_file(directory / 'pyvenv.cfg')
    )


def _swept_test_files(sweep: tuple[Path, bool], test_file_patterns: tuple[str, ...], memo: _KeyMemo) -> list[Path]:
    """Return every test file in the swept directory by name, whether or not this run selected it (#1302)."""
    return [path for path in _swept_files(sweep, memo) if _is_test_file_name(path, test_file_patterns)]


def _swept_files(sweep: tuple[Path, bool], memo: _KeyMemo) -> tuple[Path, ...]:
    """Return every ``.py`` file in the swept directory outside ``__pycache__``, in sorted path order."""
    return _sweep(sweep, memo).files


def _sweep(sweep: tuple[Path, bool], memo: _KeyMemo) -> _SweepResult:
    """List the directory of ``sweep`` once per run, with everything below it when the sweep is recursive.

    A directory a sweep skips is not entered. Neither is a link to a directory: it is noted in
    ``memo.directory_links``, even when a sweep would skip its target. The search through hidden directories stops at
    its limits, and leaves out the environment this run uses.
    """
    if sweep not in memo.results_by_sweep:
        directory, is_recursive = sweep
        is_limited = directory in memo.entries_by_hidden_directory
        real_directory = Path(os.path.realpath(directory))
        found: list[Path] = []
        listed: set[Path] = set()
        missed: dict[Path, str] = {}

        def _note_missed(error: OSError) -> None:
            missed[Path(error.filename or directory)] = _why_not_listed(error)

        for current, subdirectories, files in os.walk(directory, onerror=_note_missed):
            here = Path(current)
            listed.add(real_directory / here.relative_to(directory))
            found.extend(here / name for name in files if name.endswith('.py'))
            if is_limited:
                _note_hidden_entries(directory, subdirectories, files, memo)
            if not is_recursive or (is_limited and memo.is_hidden_search_over_its_limit):
                break
            for name in subdirectories:
                _note_a_directory_link(here / name, memo)
            skipped = {name for name in subdirectories if _is_skipped_directory(here / name)}
            for name in skipped:
                _note_a_skipped_directory(here / name, memo)
            if is_limited:
                skipped |= {name for name in subdirectories if here / name in memo.running_environments}
            subdirectories[:] = [name for name in subdirectories if name not in skipped]
        python_files = tuple(sorted(path for path in found if _is_file(path) and '__pycache__' not in path.parts))
        memo.results_by_sweep[sweep] = _SweepResult(python_files, frozenset(listed), missed)
    return memo.results_by_sweep[sweep]


def _note_a_skipped_directory(directory: Path, memo: _KeyMemo) -> None:
    """Note a hidden directory by its path, and any other that an import statement can name by its name."""
    if _is_directory_link(str(directory)):
        return
    if directory.name.startswith('.'):
        memo.skipped_directories.add(directory)
    elif directory.name.isidentifier() and directory.name != '__pycache__':
        memo.names_of_visible_skipped_directories.add(directory.name)


def _note_a_directory_link(directory: Path, memo: _KeyMemo) -> None:
    """Note where ``directory`` leads if it is a link, unless it is a hidden link to a virtual environment.

    No import names a hidden directory, and an environment holds installed code, so a linked ``.venv`` costs no key.
    """
    if not _is_directory_link(str(directory)):
        return
    if directory.name.startswith('.') and _is_file(directory / 'pyvenv.cfg'):
        return
    memo.directory_links[directory] = Path(os.path.realpath(directory))


# Windows junctions, which os.walk follows on Python 3.11, where the files behind one are swept under its own path.
_is_junction = getattr(os.path, 'isjunction', None)


def _is_directory_link(directory: str) -> bool:
    """Whether ``os.walk`` lists ``directory`` without going into it: a symbolic link, or a junction from 3.12 on."""
    return os.path.islink(directory) or (_is_junction is not None and bool(_is_junction(directory)))  # noqa: PTH114


def _is_test_file_name(path: Path, test_file_patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(path.name, pattern) for pattern in test_file_patterns)


def _is_helper_module(path: Path, test_file_patterns: tuple[str, ...]) -> bool:
    return (
        not _is_test_file_name(path, test_file_patterns)
        and path.name != 'conftest.py'
        and '__pycache__' not in path.parts
    )


def _imported_test_files(
    rootdir: Path,
    test_root: Path,
    entry_points: list[Path],
    test_file_patterns: tuple[str, ...],
    memo: _KeyMemo,
) -> frozenset[Path]:
    """Return the test files reachable from ``entry_points`` through static imports under ``test_root`` (#910).

    Imports that only run at call time (``importlib.import_module`` with a computed name) are not followed.
    """
    reachable: set[Path] = set()
    for entry_point in entry_points:
        reachable |= _reachable_from(rootdir, test_root, entry_point, memo)
    return frozenset(path for path in reachable if _is_known_test_file(path, test_file_patterns, memo))


def _reachable_from(rootdir: Path, scope: Path | None, start: Path, memo: _KeyMemo) -> frozenset[Path]:
    """Return ``start`` and every file it reaches through imports under ``scope``, or to any project file for None.

    Every file the walk visits gets its own reach recorded, so a file many entry points import is walked once.
    """
    if (start, scope) not in memo.reachable_from:
        _ReachClosure(rootdir, scope, memo).close_from(start)
    return memo.reachable_from[start, scope]


class _ReachClosure:
    """Record the reach of every file reachable from a start, one import cycle at a time (Tarjan's algorithm).

    The files of one cycle reach the same files, and a cycle closes only after every cycle it imports, so its
    reach is its own files plus the recorded reach of what they import. Each file and import is visited once.
    """

    def __init__(self, rootdir: Path, scope: Path | None, memo: _KeyMemo) -> None:
        self._rootdir = rootdir
        self._scope = scope
        self._memo = memo
        self._order: dict[Path, int] = {}
        self._lowest: dict[Path, int] = {}
        self._open: list[Path] = []
        self._walk: list[tuple[Path, collections.abc.Iterator[Path]]] = []

    def close_from(self, start: Path) -> None:
        self._enter(start)
        while self._walk:
            path, imports = self._walk[-1]
            unvisited = next(
                (target for target in imports if self._note_import_and_check_unvisited(path, target)), None
            )
            if unvisited is not None:
                self._enter(unvisited)
                continue
            self._walk.pop()
            if self._walk:
                parent = self._walk[-1][0]
                self._lowest[parent] = min(self._lowest[parent], self._lowest[path])
            if self._lowest[path] == self._order[path]:
                self._record_cycle_ending_at(path)

    def _imports(self, path: Path) -> frozenset[Path]:
        return _import_targets_under(self._rootdir, self._scope, path, self._memo)

    def _enter(self, path: Path) -> None:
        self._order[path] = self._lowest[path] = len(self._order)
        self._open.append(path)
        self._walk.append((path, iter(self._imports(path))))

    def _note_import_and_check_unvisited(self, path: Path, target: Path) -> bool:
        """Whether ``target`` is new to the walk; an open one lowers ``path``'s cycle marker instead.

        A file is open from its visit until its cycle's reach is recorded, so a visited one with no reach is open.
        """
        if (target, self._scope) in self._memo.reachable_from:
            return False
        if target not in self._order:
            return True
        self._lowest[path] = min(self._lowest[path], self._order[target])
        return False

    def _record_cycle_ending_at(self, path: Path) -> None:
        cycle: set[Path] = set()
        while True:
            member = self._open.pop()
            cycle.add(member)
            if member == path:
                break
        reach = set(cycle)
        for member in cycle:
            for target in self._imports(member) - cycle:
                reach |= self._memo.reachable_from[target, self._scope]
        frozen = frozenset(reach)
        for member in cycle:
            self._memo.reachable_from[member, self._scope] = frozen


def _is_known_test_file(path: Path, test_file_patterns: tuple[str, ...], memo: _KeyMemo) -> bool:
    if path not in memo.test_file_names:
        memo.test_file_names[path] = _is_test_file_name(path, test_file_patterns)
    return memo.test_file_names[path]


def _import_targets_under(rootdir: Path, scope: Path | None, path: Path, memo: _KeyMemo) -> frozenset[Path]:
    key = (path, scope)
    if key not in memo.import_targets_under_root:
        targets = _import_targets(rootdir, path, memo)
        if scope is None:
            in_scope = frozenset(target for target in targets if _is_project_file(rootdir, target, memo))
        else:
            in_scope = frozenset(target for target in targets if target.is_relative_to(scope))
        memo.import_targets_under_root[key] = in_scope
    return memo.import_targets_under_root[key]


_ENVIRONMENT_DIRECTORY_NAMES = frozenset({'site-packages', 'dist-packages', '__pycache__'})


def _is_project_file(rootdir: Path, path: Path, memo: _KeyMemo) -> bool:
    """Whether ``path`` is project code: a file the pre-scan loaded, or under rootdir outside venvs and caches.

    A file inside a virtual environment counts when an import names it from outside, as ``env.limits`` does (#1329).
    """
    if path in memo.recorded_files or path in memo.alternative_import_files:
        return True
    if path in memo.files_named_in_an_environment:
        return True
    if path not in memo.project_files:
        memo.project_files[path] = bool(_directories_to_rootdir(rootdir, path.parent, memo)) and (
            not _holds_installed_code(rootdir, path.parent, memo)
        )
    return memo.project_files[path]


def _holds_installed_code(rootdir: Path, directory: Path, memo: _KeyMemo) -> bool:
    """Whether a directory under rootdir is, or is below, a virtual environment or one that holds installed code.

    An environment behind a link does not count: the link is the project's, and what an import finds through it is
    code the project chose to import (#1329).
    """
    if directory not in memo.installed_code_directories:
        is_below_a_link = False
        found = False
        for part in reversed(_directories_to_rootdir(rootdir, directory, memo)[:-1]):
            is_below_a_link = is_below_a_link or _is_directory_link(str(part))
            if part.name in _ENVIRONMENT_DIRECTORY_NAMES or (
                not is_below_a_link and _is_virtual_environment(part, memo)
            ):
                found = True
                break
        memo.installed_code_directories[directory] = found
    return memo.installed_code_directories[directory]


def _is_virtual_environment(directory: Path, memo: _KeyMemo) -> bool:
    if directory not in memo.virtual_environments:
        memo.virtual_environments[directory] = _is_file(directory / 'pyvenv.cfg')
    return memo.virtual_environments[directory]


def _import_targets(rootdir: Path, path: Path, memo: _KeyMemo) -> frozenset[Path]:
    if path not in memo.import_targets_by_file:
        memo.import_targets_by_file[path] = frozenset(_parse_import_targets(rootdir, path, memo))
    return memo.import_targets_by_file[path]


def _parse_import_targets(rootdir: Path, path: Path, memo: _KeyMemo) -> set[Path]:
    """Resolve every import in ``path`` to the ``.py`` files it names; unreadable source yields none.

    A string in a module-level ``pytest_plugins`` assignment names a module pytest imports, so it counts as an
    import, and so does a string literal passed to an import function (see ``_import_calls``). A file the walk
    cannot read or parse, or one that imports a name it computes, is recorded in
    ``memo.files_with_unresolved_imports``; source nested too deeply raises ``RecursionError`` or ``MemoryError`` and
    counts as unparsable. Parsing the raw bytes lets ``ast`` honor a BOM or a ``coding:`` declaration.
    """
    try:
        source = _file_bytes(path, memo)
        tree = _parse_quietly(source)
    except _UNPARSABLE:
        memo.files_with_unresolved_imports.add(path)
        return set()
    targets: set[Path] = set()
    for named_module in _modules_named_in_calls(path, tree, source, memo):
        targets.update(_imported_files(rootdir, path, named_module.split('.'), 0, memo))
    for node in _import_statements(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                targets.update(_imported_files(rootdir, path, alias.name.split('.'), 0, memo))
        else:
            module = node.module.split('.') if node.module is not None else []
            targets.update(_imported_files(rootdir, path, module, node.level, memo))
            for alias in node.names:
                if alias.name == '*':
                    targets.update(_star_import_targets(rootdir, path, module, node.level, memo))
                else:
                    targets.update(_imported_files(rootdir, path, [*module, alias.name], node.level, memo))
    for plugin_module in _pytest_plugins_modules(tree):
        targets.update(_imported_files(rootdir, path, plugin_module.split('.'), 0, memo))
    return targets


def _imported_files(rootdir: Path, importer: Path, module: list[str], level: int, memo: _KeyMemo) -> tuple[Path, ...]:
    """Resolve an import like ``_module_files``, noting each absolute name with the files every importer resolved.

    Importers in different directories can resolve one name to different files, or to none; only a file every one of
    them resolved is known not to be an alternative for any of them (#1302). An import an editable install's finder
    raised on may load any file, so its importer is left to the pre-scan's record like one that changes the import path.
    """
    found = _module_files(rootdir, importer, module, level, memo)
    if module and not level:
        if module[0] in memo.names_a_finder_failed_on:
            memo.files_changing_the_import_path.add(importer)
        name = tuple(module)
        resolved = frozenset(found)
        known = memo.files_every_importer_resolved.get(name)
        memo.files_every_importer_resolved[name] = resolved if known is None else known & resolved
    return found


def _modules_named_in_calls(path: Path, tree: ast.Module, source: bytes, memo: _KeyMemo) -> list[str]:
    """Return the modules ``path`` names in calls to import functions, noting what the walk cannot follow in it."""
    nodes = list(ast.walk(tree))
    named_modules, computes_a_name = _import_calls(nodes, source)
    if computes_a_name or _mentions_a_package_path(nodes):
        memo.files_with_unresolved_imports.add(path)
    if _changes_the_import_path(nodes):
        memo.files_changing_the_import_path.add(path)
    return named_modules


_UNPARSABLE = (SyntaxError, OSError, ValueError, RecursionError, MemoryError)
_IMPORT_PATH_CHANGERS = frozenset({'addsitedir', 'syspath_prepend'})


def _mentions_a_package_path(nodes: list[ast.AST]) -> bool:
    """Whether a file mentions ``__path__``, which decides where a package's submodules load from (#1329).

    A package that adds a directory to its own ``__path__`` can load any file there under its own name.
    """
    return any(
        (isinstance(node, ast.Name) and node.id == '__path__')
        or (isinstance(node, ast.Attribute) and node.attr == '__path__')
        or (isinstance(node, ast.Constant) and node.value == '__path__')
        for node in nodes
    )


def _changes_the_import_path(nodes: list[ast.AST]) -> bool:
    """Whether a file may change where imports resolve, so only the pre-scan's record can say what they load (#1302).

    It may when it touches ``sys.path`` (also as ``os.sys.path`` or ``getattr(sys, 'path')``), ``site.addsitedir`` or
    ``monkeypatch.syspath_prepend``.
    """
    sys_names = {'sys'} | {
        alias.asname
        for node in nodes
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == 'sys' and alias.asname is not None
    }
    return any(_touches_the_import_path(node, sys_names) for node in nodes)


def _touches_the_import_path(node: ast.AST, sys_names: set[str]) -> bool:
    if isinstance(node, ast.ImportFrom):
        return node.module in {'sys', 'site'} and any(alias.name in {'path', 'addsitedir'} for alias in node.names)
    if isinstance(node, ast.Call):
        return _passes_sys_and_path(node, sys_names)
    if not isinstance(node, ast.Attribute):
        return False
    if node.attr in _IMPORT_PATH_CHANGERS:
        return True
    return node.attr == 'path' and _names_sys(node.value, sys_names)


def _passes_sys_and_path(call: ast.Call, sys_names: set[str]) -> bool:
    """Whether a call's first arguments are ``sys`` and ``'path'``, as in ``getattr`` and ``monkeypatch.setattr``."""
    match call.args:
        case [owner, ast.Constant(value='path'), *_]:
            return _names_sys(owner, sys_names)
    return False


def _names_sys(node: ast.expr, sys_names: set[str]) -> bool:
    """Whether ``node`` is ``sys``, a name it was imported as, or another module's ``sys`` (``os.sys``)."""
    if isinstance(node, ast.Name):
        return node.id in sys_names
    return isinstance(node, ast.Attribute) and node.attr == 'sys'


def _star_import_targets(rootdir: Path, importer: Path, module: list[str], level: int, memo: _KeyMemo) -> set[Path]:
    """Return the submodules ``from <module> import *`` loads: those a package's literal ``__all__`` names.

    Without ``__all__`` a star import loads no submodule. When the walk cannot read ``__all__`` as one literal list
    of strings, the importer is recorded in ``memo.files_with_unresolved_imports``.
    """
    targets: set[Path] = set()
    for package_init in _package_inits(rootdir, importer, module, level, memo):
        names = _literal_dunder_all(package_init, memo)
        if names is None:
            memo.files_with_unresolved_imports.add(importer)
            continue
        for name in names:
            targets.update(_imported_files(rootdir, importer, [*module, name], level, memo))
    return targets


def _package_inits(rootdir: Path, importer: Path, module: list[str], level: int, memo: _KeyMemo) -> list[Path]:
    """Return the ``__init__.py`` files of the packages ``module`` can name; a plain module has none."""
    found = _module_files(rootdir, importer, [*module, '__init__'], level, memo)
    return [path for path in found if path.name == '__init__.py' and (not module or path.parent.name == module[-1])]


def _literal_dunder_all(path: Path, memo: _KeyMemo) -> tuple[str, ...] | None:
    if path not in memo.dunder_all_by_file:
        memo.dunder_all_by_file[path] = _read_literal_dunder_all(path, memo)
    return memo.dunder_all_by_file[path]


def _read_literal_dunder_all(path: Path, memo: _KeyMemo) -> tuple[str, ...] | None:
    """Return the names of a module's ``__all__``: empty without one, None unless it is one literal assignment.

    Any other mention of ``__all__`` (``+=``, ``.extend``, a second assignment, a lookup by string, an import that
    binds it, an attribute write) may change it.
    """
    try:
        tree = _parse_quietly(_file_bytes(path, memo))
    except _UNPARSABLE:
        return None
    mentions = [node for node in ast.walk(tree) if _mentions_all(node)]
    if not mentions:
        return ()
    assigned = _literal_dunder_all_assignment(tree.body)
    if len(mentions) != 1 or assigned is None or assigned[0] is not mentions[0]:
        return None
    return assigned[1]


def _mentions_all(node: ast.AST) -> bool:
    """Whether any field of ``node`` is the name ``__all__``: a variable, a string, an import alias, an attribute."""
    for field_name in node._fields:
        value = getattr(node, field_name, None)
        if value == '__all__' or (isinstance(value, list) and '__all__' in value):
            return True
    return False


def _literal_dunder_all_assignment(body: list[ast.stmt]) -> tuple[ast.Name, tuple[str, ...]] | None:
    """Return the target and names of a module-level ``__all__ = [...]`` of string literals, if there is one."""
    for statement in body:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target, value = statement.targets[0], statement.value
        elif isinstance(statement, ast.AnnAssign) and statement.value is not None:
            target, value = statement.target, statement.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id == '__all__':
            names = _string_literals(value)
            return None if names is None else (target, names)
    return None


def _string_literals(value: ast.expr) -> tuple[str, ...] | None:
    if not isinstance(value, (ast.List, ast.Tuple)):
        return None
    names = tuple(e.value for e in value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str))
    return names if len(names) == len(value.elts) else None


def _parse_quietly(source: bytes) -> ast.Module:
    """Parse ``source`` without the compiler's warnings (an invalid escape, say).

    The walk parses every project file, so a warning would reach the user's summary under ``<unknown>``, and under a
    ``filterwarnings = error`` setting it would become a ``SyntaxError`` that widens the key.
    """
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        return ast.parse(source)


_STATEMENT_BLOCKS = ('body', 'orelse', 'finalbody', 'handlers', 'cases')
_IMPORT_FUNCTIONS = frozenset({'import_module', '__import__', 'importorskip', 'run_module'})
_IMPORT_FUNCTION_BYTES = tuple(name.encode() for name in _IMPORT_FUNCTIONS)
_FUNCTIONS_WITH_INERT_ARGUMENTS = frozenset({'importorskip', 'run_module'})


def _import_calls(nodes: list[ast.AST], source: bytes) -> tuple[list[str], bool]:
    """Return the modules an import function names by string literal, and whether any other use exists.

    The import functions are ``importlib.import_module``, ``__import__``, ``pytest.importorskip`` and
    ``runpy.run_module``. Another use is a computed or relative name, or a function passed around or looked up by
    name.

    The parsed names decide, not the source's bytes: Python joins adjacent string literals, decodes escapes and
    normalizes identifiers. v1.19.0 took a file whose bytes hold none of the names to import nothing, so a use in such
    a file always counts as one the walk cannot name, which gives it a key v1.19.0 never wrote (#1329).
    """
    named: list[str] = []
    resolved_functions: set[int] = set()
    uses: list[ast.AST] = []
    for node in nodes:
        if _names_an_import_function(node):
            uses.append(node)
        if isinstance(node, ast.Call) and _names_an_import_function(node.func):
            module = _literal_absolute_module(node)
            if module is not None:
                named.extend(_modules_a_call_loads(node, module))
                resolved_functions.add(id(node.func))
    is_spelled_out = any(name in source for name in _IMPORT_FUNCTION_BYTES)
    return named, any(not is_spelled_out or id(use) not in resolved_functions for use in uses)


def _names_an_import_function(node: ast.AST) -> bool:
    """Whether ``node`` names an import function, or imports one under another name."""
    if isinstance(node, ast.alias):
        return node.name in _IMPORT_FUNCTIONS and node.asname not in {None, node.name}
    if isinstance(node, ast.Name):
        return node.id in _IMPORT_FUNCTIONS
    if isinstance(node, ast.Attribute):
        return node.attr in _IMPORT_FUNCTIONS
    return isinstance(node, ast.Constant) and node.value in _IMPORT_FUNCTIONS


def _literal_absolute_module(call: ast.Call) -> str | None:
    """Return the module a call names with one absolute string literal, or None when the name is not one.

    ``__import__`` resolves only as a sole argument: a fromlist imports submodules and a level makes the name
    relative, and the walk cannot name either. The other arguments of ``importorskip`` (a version, a reason, an
    exception type) and of ``run_module`` (globals, a run name) do not change which module loads.
    """
    function = _called_name(call)
    if not call.args or (call.keywords and function not in _FUNCTIONS_WITH_INERT_ARGUMENTS):
        return None
    if function == '__import__' and len(call.args) > 1:
        return None
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str) and first.value and first.value[0] != '.':
        return first.value
    return None


def _modules_a_call_loads(call: ast.Call, module: str) -> list[str]:
    """Return ``module``, and for ``run_module`` also ``module.__main__``, which it runs for a package."""
    if _called_name(call) == 'run_module':
        return [module, f'{module}.__main__']
    return [module]


def _called_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    return call.func.attr if isinstance(call.func, ast.Attribute) else None


def _import_statements(tree: ast.Module) -> collections.abc.Iterator[ast.Import | ast.ImportFrom]:
    """Yield every import statement, in function and class bodies too, without visiting any expression.

    An import is always a statement, so walking statement blocks alone finds them all in a fraction of the nodes.
    """
    pending: list[ast.AST] = list(tree.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            yield node
            continue
        for block_name in _STATEMENT_BLOCKS:
            block = getattr(node, block_name, None)
            if isinstance(block, list):
                pending.extend(block)


def _module_level_statements(body: list[ast.stmt]) -> collections.abc.Iterator[ast.stmt]:
    """Yield the statements that run at import time: the module body and the blocks ``try`` and ``if`` nest in it."""
    for statement in body:
        yield statement
        if isinstance(statement, ast.If):
            yield from _module_level_statements(statement.body)
            yield from _module_level_statements(statement.orelse)
        elif isinstance(statement, (ast.Try, ast.TryStar)):
            yield from _module_level_statements(statement.body)
            for handler in statement.handlers:
                yield from _module_level_statements(handler.body)
            yield from _module_level_statements(statement.orelse)
            yield from _module_level_statements(statement.finalbody)


def _pytest_plugins_modules(tree: ast.Module) -> list[str]:
    """Return the module names in a module-level ``pytest_plugins = 'x'`` or ``['x', 'y']`` assignment."""
    names: list[str] = []
    for statement in _module_level_statements(tree.body):
        if isinstance(statement, ast.Assign):
            assigns_plugins = any(isinstance(t, ast.Name) and t.id == 'pytest_plugins' for t in statement.targets)
        elif isinstance(statement, ast.AnnAssign):
            assigns_plugins = isinstance(statement.target, ast.Name) and statement.target.id == 'pytest_plugins'
        else:
            continue
        value = statement.value
        if assigns_plugins and value is not None:
            elements = value.elts if isinstance(value, (ast.List, ast.Tuple)) else [value]
            names.extend(e.value for e in elements if isinstance(e, ast.Constant) and isinstance(e.value, str))
    return names


def _module_files(rootdir: Path, importer: Path, module: list[str], level: int, memo: _KeyMemo) -> tuple[Path, ...]:
    """Return the existing files a dotted module path can name, looked up from where Python could start.

    A relative import starts at the importer's package. An absolute one may start at rootdir, at any directory between
    the importer and rootdir (pytest puts a test file's own directory on ``sys.path``) or at an import search directory
    (an ini ``pythonpath`` entry or a configure-time ``sys.path`` entry under rootdir). Answers are memoized per
    importer directory, so a directory of test files resolves each import once.
    """
    if not module:
        return ()
    key = (importer.parent, tuple(module), level)
    if key not in memo.module_files:
        if level:
            ancestors = [importer.parent, *importer.parent.parents]
            bases: list[Path] = ancestors[level - 1 : level]
        else:
            bases = [*_directories_to_rootdir(rootdir, importer.parent, memo), *memo.import_search_directories]
        candidates = [candidate for base in bases for candidate in _module_candidates(str(base), module)]
        _note_files_named_in_an_environment(rootdir, bases, module, level, memo)
        if not level:
            candidates.extend(_finder_candidates(rootdir, module, memo))
            candidates.extend(_recorded_candidates(module, memo))
        memo.module_files[key] = tuple(Path(candidate) for candidate in candidates if _is_listed_file(candidate, memo))
    return memo.module_files[key]


def _note_files_named_in_an_environment(
    rootdir: Path, bases: Iterable[Path], module: list[str], level: int, memo: _KeyMemo
) -> None:
    """Note the files ``module`` names inside a virtual environment, looked up from a directory outside it.

    ``env.limits`` names one file of the project's ``env`` directory. A name looked up from inside an environment, as
    its ``site-packages`` on ``sys.path`` is, names an installed package. A relative import stays with its importer,
    which is walked only when it counts as project code itself.
    """
    for base in bases:
        if not _directories_to_rootdir(rootdir, base, memo) or (
            not level and _holds_installed_code(rootdir, base, memo)
        ):
            continue
        for candidate in _module_candidates(str(base), module):
            path = Path(candidate)
            if _is_listed_file(candidate, memo) and _holds_installed_code(rootdir, path.parent, memo):
                memo.files_named_in_an_environment.add(path)


def _recorded_candidates(module: list[str], memo: _KeyMemo) -> list[str]:
    """Return the files the pre-scan loaded ``module`` and each parent package from, whatever put them on the path."""
    names = ['.'.join(module[:depth]) for depth in range(1, len(module) + 1)]
    return [str(path) for name in names for path in memo.recorded_files_by_name.get(name, ())]


def _finder_candidates(rootdir: Path, module: list[str], memo: _KeyMemo) -> list[str]:
    """Return the files ``module`` can be where an editable install's finder places its top-level name.

    A package is looked up inside the directories its spec searches, which may not carry the import name (a
    setuptools ``package-dir`` renames it), so the name is never joined back onto a parent directory.
    """
    candidates: list[str] = []
    for location in _finder_locations(rootdir, module[0], memo):
        if location.suffix == '.py':
            candidates.extend([str(location)] if len(module) == 1 else [])
        else:
            candidates.append(os.path.join(location, '__init__.py'))  # noqa: PTH118
            candidates.extend(_module_candidates(str(location), module[1:]) if module[1:] else [])
    return candidates


def _finder_locations(rootdir: Path, top_level: str, memo: _KeyMemo) -> tuple[Path, ...]:
    """Return the package directories or module file under rootdir an editable install's finder gives ``top_level``.

    Each finder is asked once per name, the way the import system asks it. A finder that raises answers nothing, and
    the name is noted in ``memo.names_a_finder_failed_on``.
    """
    if top_level not in memo.finder_locations:
        locations: list[Path] = []
        for finder in memo.import_finders:
            try:
                locations.extend(_spec_locations(_find_spec(finder, top_level)))
            except Exception:  # A third-party finder may fail any way; the record then decides.
                memo.names_a_finder_failed_on.add(top_level)
        memo.finder_locations[top_level] = tuple(
            dict.fromkeys(location for location in locations if location.is_relative_to(rootdir))
        )
    return memo.finder_locations[top_level]


def _find_spec(finder: object, top_level: str) -> importlib.machinery.ModuleSpec | None:
    """Ask ``finder`` about a top-level name as the import system does: the name, no parent path, no target."""
    find_spec = getattr(finder, 'find_spec', None)
    if find_spec is None:
        return None
    spec = find_spec(top_level, None, None)
    return spec if isinstance(spec, importlib.machinery.ModuleSpec) else None


def _spec_locations(spec: importlib.machinery.ModuleSpec | None) -> list[Path]:
    """Return where a module's spec puts it: a package's own search directories, or a module's file."""
    if spec is None:
        return []
    if spec.submodule_search_locations is not None:
        return [Path(location) for location in spec.submodule_search_locations]
    return [Path(spec.origin)] if spec.origin is not None and spec.has_location else []


def _module_candidates(base: str, module: list[str]) -> list[str]:
    """Return the files ``module`` can be under ``base``: a module, a package, and each parent package it runs.

    Plain strings, not paths: a run builds these for every import of every file it walks.
    """
    stem = os.path.join(base, *module)  # noqa: PTH118 - pathlib is the cost being avoided here
    parents = [os.path.join(base, *module[:depth], '__init__.py') for depth in range(1, len(module))]  # noqa: PTH118
    return [f'{stem}.py', os.path.join(stem, '__init__.py'), *parents]  # noqa: PTH118


def _is_listed_file(candidate: str, memo: _KeyMemo) -> bool:
    """Return whether ``candidate`` is a file, from one listing per directory instead of one stat per candidate.

    The name must match exactly, as the import system requires even on a case-insensitive filesystem. Python loads
    the ``__init__.py`` of a package it cannot list, so a file in such a directory is looked up by its path (#1329).
    """
    directory, name = os.path.split(candidate)
    names = _files_in(directory, memo)
    return _is_file(Path(candidate)) if names is None else name in names


def _files_in(directory: str, memo: _KeyMemo) -> frozenset[str] | None:
    """Return the names of the files in ``directory``, or None when it exists but cannot be listed.

    A module name with a NUL in it makes a path no system can list (``ValueError``), so it names nothing.
    """
    if directory not in memo.files_by_directory:
        names: frozenset[str] | None
        try:
            with os.scandir(directory) as entries:
                names = frozenset(entry.name for entry in entries if _is_file_entry(entry))
        except (FileNotFoundError, NotADirectoryError, ValueError):
            names = frozenset()
        except OSError:
            names = None
        memo.files_by_directory[directory] = names
    return memo.files_by_directory[directory]


def _is_file_entry(entry: os.DirEntry[str]) -> bool:
    try:
        return entry.is_file()
    except OSError:
        return False


def _is_file(candidate: Path) -> bool:
    """Return whether ``candidate`` is a file; a path Python's import system cannot probe is not one."""
    try:
        return candidate.is_file()
    except OSError:
        return False


def _generate_gremlins(
    gremlin_session: GremlinSession,
    source_files: dict[str, str],
    rootdir: Path,
) -> None:
    """Generate gremlins from source files and write instrumented sources.

    Transforms each source file into a set of gremlins and an instrumented AST,
    stores the gremlins on the session, and writes the instrumented sources to a
    temporary directory for use during mutation testing.

    Args:
        gremlin_session: The current gremlin session.
        source_files: Mapping of file paths to their source code.
        rootdir: Root directory of the project.
    """
    all_gremlins: list[Gremlin] = []
    instrumented_asts: dict[str, ast.Module] = {}

    targets, duplicates = _without_duplicate_origins(source_files, rootdir)
    for file_path in targets:
        source = source_files[file_path]
        try:
            gremlins, instrumented_tree = transform_source(source, file_path, gremlin_session.operators)
        except Exception as exc:
            logger.exception('Failed to transform %s; skipping file', file_path)
            _skip_file(gremlin_session, file_path, _describe_exception(exc))
            continue
        all_gremlins.extend(gremlins)
        instrumented_asts[file_path] = instrumented_tree

    if all_gremlins:
        unwritable: dict[str, str] = {}
        instrumented_dir = _write_instrumented_sources(instrumented_asts, rootdir, duplicates, unwritable)
        gremlin_session.instrumented_dir = instrumented_dir
        for file_path, reason in unwritable.items():
            logger.warning('Instrumented tree for %s is too deep to write; skipping file', file_path)
            _skip_file(gremlin_session, file_path, reason)
        all_gremlins = [gremlin for gremlin in all_gremlins if gremlin.file_path not in unwritable]

    gremlin_session.gremlins = all_gremlins


def _skip_file(gremlin_session: GremlinSession, file_path: str, reason: str) -> None:
    """Record ``file_path`` as not mutation tested and queue the terminal notice naming it and the reason."""
    gremlin_session.skipped_files[file_path] = reason
    displayed_path = _neutralize_control_characters(file_path)
    _queue_terminal_notice(
        gremlin_session, f'pytest-gremlins: skipped {displayed_path}: could not instrument ({reason})'
    )


def _neutralize_control_characters(text: str) -> str:
    """Replace control characters (such as ESC) so untrusted text cannot drive the terminal."""
    return neutralize_control_characters(text)


def _describe_exception(exc: BaseException) -> str:
    """Render an exception as ``Type: message`` on one line, or just ``Type`` when it has no message."""
    try:
        raw_message = str(exc)
    except Exception:
        raw_message = ''
    message = _neutralize_control_characters(' '.join(raw_message.split()))
    return f'{type(exc).__name__}: {message}' if message else type(exc).__name__


# Also used by pytest_gremlins._api_plugin.
def _queue_terminal_notice(gremlin_session: GremlinSession, message: str) -> None:
    """Queue a line for the terminal summary, once per distinct message."""
    if message not in gremlin_session.terminal_notices:
        gremlin_session.terminal_notices.append(message)


def _spelling_rank(file_path: str, rootdir: Path) -> tuple[bool, str]:
    """Rank a target so that a real file outranks a symlink to it, then by path."""
    origin = (rootdir / file_path).absolute()
    return (str(origin) != os.path.realpath(origin), file_path)


def _without_duplicate_origins(source_files: dict[str, str], rootdir: Path) -> tuple[list[str], dict[str, list[str]]]:
    """Return the targets in a stable order with each file on disk listed once.

    The finder in the test subprocess matches a file by where it really is, so two targets that are one
    file (a symlink, a hard link) can only be served one instrumented source: the loser's gremlins would
    never activate and be reported as survivors. A loser is dropped before it generates gremlins, and the
    drop is logged with the file it duplicates.

    Args:
        source_files: Mapping of target paths to their source code.
        rootdir: Root directory of the project; a relative path is taken from it.

    Returns:
        The target paths to instrument, real files first, then in path order, and for each of them the
        other spellings of the same file that were dropped.
    """
    kept: list[str] = []
    duplicates: dict[str, list[str]] = {}
    first_seen: dict[str, str] = {}
    for file_path in sorted(source_files, key=lambda path: _spelling_rank(path, rootdir)):
        origin = str((rootdir / file_path).absolute())
        identity = file_identity(origin) or normalize_origin(origin)
        if identity in first_seen:
            logger.warning(
                'Skipping %s as a mutation target: it is the same file on disk as %s, '
                'so its gremlins are generated once under that path and stay active when imported through either. '
                'List only one of them in the gremlin targets to silence this warning',
                file_path,
                first_seen[identity],
                extra=TERMINAL_NOTICE,
            )
            duplicates[first_seen[identity]].append(file_path)
            continue
        first_seen[identity] = file_path
        duplicates[file_path] = []
        kept.append(file_path)
    return kept, duplicates


def _discover_source_files(
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> dict[str, str]:
    """Discover Python source files to mutate.

    Args:
        session: The pytest session.
        gremlin_session: The current gremlin session.

    Returns:
        Dictionary mapping file paths to their source code.
    """
    source_files: dict[str, str] = {}
    rootdir = _get_rootdir(session.config)

    exclude_patterns = gremlin_session.exclude_patterns

    for target_path in gremlin_session.target_paths:
        resolved_path = target_path if target_path.is_absolute() else rootdir / target_path

        if resolved_path.is_file() and resolved_path.suffix == '.py':
            if not _is_excluded(resolved_path, rootdir, exclude_patterns):
                _add_source_file(resolved_path, source_files)
        elif resolved_path.is_dir():
            for py_file in resolved_path.rglob('*.py'):
                if _should_include_file(py_file) and not _is_excluded(py_file, rootdir, exclude_patterns):
                    _add_source_file(py_file, source_files)

    return source_files


@functools.lru_cache(maxsize=256)
def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Convert a glob pattern to a compiled regex with proper ``**`` support.

    ``fnmatch.fnmatch`` treats ``**`` the same as ``*`` and cannot match zero
    intermediate directories.  This helper splits on ``/`` and emits a regex
    where ``**`` correctly matches zero or more path segments.

    - ``**``  at the start  → ``(?:.+/)?``  (zero-or-more dirs with trailing ``/``)
    - ``**``  in the middle → ``(?:/.+)?/``  (zero-or-more dirs between separators)
    - ``**``  at the end    → ``(?:/.*)?``   (anything remaining)
    - ``*``                 → ``[^/]*``      (anything except ``/``)
    - ``?``                 → ``[^/]``       (single char except ``/``)

    Examples:
        >>> import re
        >>> bool(_glob_to_regex('**/migrations/*').match('migrations/0001.py'))
        True
        >>> bool(_glob_to_regex('**/migrations/*').match('src/app/migrations/0001.py'))
        True
        >>> bool(_glob_to_regex('src/**/migrations/*').match('src/migrations/0001.py'))
        True
    """
    pattern = pattern.replace('\\', '/')
    parts = pattern.split('/')
    regex_parts: list[str] = []

    for i, part in enumerate(parts):
        if part == '**':
            if i == 0 and i == len(parts) - 1:
                regex_parts.append('.*')
            elif i == 0:
                regex_parts.append('(?:.+/)?')
            elif i == len(parts) - 1:
                regex_parts.append('(?:/.*)?')
            else:
                regex_parts.append('(?:/.+)?/')
        else:
            if i > 0 and parts[i - 1] != '**':
                regex_parts.append('/')
            for ch in part:
                if ch == '*':
                    regex_parts.append('[^/]*')
                elif ch == '?':
                    regex_parts.append('[^/]')
                else:
                    regex_parts.append(re.escape(ch))

    return re.compile('^' + ''.join(regex_parts) + '$')


def _is_excluded(path: Path, rootdir: Path, exclude_patterns: list[str]) -> bool:
    """Check if a path matches any exclude glob pattern.

    Converts the path to a forward-slash-separated string relative to
    *rootdir*, then tests each pattern using :func:`_glob_to_regex` which
    handles ``**`` (zero-or-more directories) correctly — unlike
    ``fnmatch.fnmatch`` which treats ``**`` the same as ``*``.

    Args:
        path: Absolute path to the source file.
        rootdir: Project root directory.
        exclude_patterns: Glob patterns from the ``[tool.pytest-gremlins]``
            ``exclude`` list.

    Returns:
        True if the file matches any exclude pattern.  Returns False
        when *path* is not relative to *rootdir* (e.g. an absolute target
        pointing outside the project).

    Examples:
        >>> from pathlib import Path
        >>> _is_excluded(
        ...     Path('/p/src/app/migrations/0001.py'),
        ...     Path('/p'),
        ...     ['**/migrations/*'],
        ... )
        True
        >>> _is_excluded(Path('/p/src/app/models.py'), Path('/p'), ['**/migrations/*'])
        False
        >>> _is_excluded(
        ...     Path('/p/migrations/0001.py'),
        ...     Path('/p'),
        ...     ['**/migrations/*'],
        ... )
        True
    """
    if not exclude_patterns:
        return False
    try:
        rel_path = str(path.relative_to(rootdir)).replace('\\', '/')
    except ValueError:
        return False
    return any(_glob_to_regex(pattern).match(rel_path) is not None for pattern in exclude_patterns)


def _should_include_file(path: Path) -> bool:
    """Check if a file should be included in mutation testing.

    Args:
        path: Path to the file.

    Returns:
        True if the file should be included.
    """
    name = path.name
    if name.startswith('test_') or name.endswith('_test.py'):
        return False
    if name == 'conftest.py':
        return False
    return '__pycache__' not in str(path)


def _add_source_file(path: Path, source_files: dict[str, str]) -> None:
    """Add a source file to the collection.

    Args:
        path: Path to the source file.
        source_files: Dictionary to add the file to.
    """
    try:
        # tokenize.open honors PEP 263 coding declarations and strips BOM
        with tokenize.open(str(path)) as source_stream:
            source = source_stream.read()
        ast.parse(source)
        source_files[str(path)] = source
    except SyntaxError:
        logger.debug('Skipping %s: syntax error', path)
    except (OSError, UnicodeDecodeError, LookupError) as exc:
        logger.debug('Skipping %s: %s', path, exc)


def _write_instrumented_sources(
    instrumented_asts: dict[str, ast.Module],
    rootdir: Path,
    duplicates: dict[str, list[str]] | None = None,
    unwritable: dict[str, str] | None = None,
) -> Path:
    """Write instrumented sources to a JSON file for the origin finder.

    Creates a temporary directory containing:
    1. A JSON file mapping the normalized real path of each instrumented file to its
       instrumented tree (``tree``: the instrumented AST, pickled, zlib compressed and base64 encoded for the subprocess
       to compile under the real file path; absent when the tree is too deep to pickle), its unparsed text
       (``source``: always present, what the subprocess compiles when the tree is absent or too deep), the
       path it came from, the file's device and inode (``identity``, for spellings the path key misses) and
       the lowercased file names it may be imported as (``names``, so the finder skips every other import
       without touching the disk). No module name is recorded: the finder in the
       subprocess serves a file under whatever name the import system resolves to it.
    2. A bootstrap script that installs the origin finder and runs pytest
    3. A ``spawn_hook`` directory holding a ``sitecustomize.py`` that installs the same finder in fresh
       interpreters, such as ``multiprocessing`` spawn children (#604)

    This approach ensures that the origin finder is installed BEFORE any modules
    are imported, which is necessary because pytest adds the test directory
    to sys.path before PYTHONPATH.

    Args:
        instrumented_asts: Mapping of original file paths to their instrumented ASTs.
        rootdir: Root directory of the project; a relative path is taken from it.
        duplicates: For a path in ``instrumented_asts``, the other spellings of the same file that
            were dropped as targets; imported through one of them, the file is still served.
        unwritable: Filled with each file whose tree is too deep to unparse (``RecursionError``), mapped to the
            reason; such a file is left out of the sources. When ``None`` the ``RecursionError`` propagates.

    Returns:
        Path to the temporary directory containing the bootstrap infrastructure.
    """
    temp_dir = Path(tempfile.mkdtemp(prefix='pytest_gremlins_'))

    instrumented_sources: origin_finder.InstrumentedSources = {}
    for original_path, tree in instrumented_asts.items():
        try:
            entry = _instrumented_source_entry(original_path, tree, rootdir, duplicates)
        except RecursionError as error:
            if unwritable is None:
                raise
            unwritable[original_path] = _describe_exception(error)
            continue
        instrumented_sources[entry[0]] = entry[1]

    sources_file = temp_dir / 'sources.json'
    sources_file.write_text(json.dumps(instrumented_sources))

    bootstrap_script = temp_dir / 'gremlin_bootstrap.py'
    bootstrap_script.write_text(_get_bootstrap_script())
    write_spawn_hook(temp_dir)

    # The lightweight runner is deliberately not written: it cannot reproduce pytest's conftest,
    # configure hooks or sys.path, so every gremlin runs through the bootstrap (#538).

    return temp_dir


def _instrumented_source_entry(
    original_path: str, tree: ast.Module, rootdir: Path, duplicates: dict[str, list[str]] | None
) -> tuple[str, origin_finder.InstrumentedEntry]:
    """Return the ``sources.json`` key and entry for one file; ``RecursionError`` if its tree is too deep to unparse."""
    origin = (rootdir / original_path).absolute()
    instrumented_tree = _inject_gremlin_active(tree)
    encoded_tree = _encode_tree(instrumented_tree)
    if encoded_tree is None:
        logger.debug(
            'Instrumented tree for %s too deep to pickle; shipping unparsed source (reflowed line numbers)',
            origin,
        )
    spellings = [str(origin), os.path.realpath(origin), *(duplicates or {}).get(original_path, [])]
    entry = origin_finder.InstrumentedEntry(
        source=ast.unparse(instrumented_tree),
        origin=str(origin),
        identity=file_identity(str(origin)),
        file_names=sorted({Path(spelling).name.lower() for spelling in spellings}),
    )
    if encoded_tree is not None:
        entry['tree'] = encoded_tree
    return normalize_origin(str(origin)), entry


def _inject_gremlin_active(tree: ast.Module) -> ast.Module:
    """Return ``tree`` with the ``__gremlin_active__`` assignment placed where the module may legally hold it."""
    activation_source = f"""import os as _gremlin_os
__gremlin_active__ = _gremlin_os.environ.get('{ACTIVE_GREMLIN_ENV_VAR}')
del _gremlin_os
"""
    header = ast.parse(activation_source).body
    body = _prepend_injection(tree.body, header)
    _relocate_to_next_statement(header, body)
    return ast.Module(body=body, type_ignores=tree.type_ignores)


def _relocate_to_next_statement(header: list[ast.stmt], body: list[ast.stmt]) -> None:
    """Move the injected ``header`` off the target file's real lines, in place.

    The header is parsed from its own three-line text, so its nodes would claim lines 1 to 3 and columns of the
    target file. Were ``os.environ.get`` to raise during import, the traceback would point at those real lines and
    underline unrelated text. The header takes the line of the statement that follows it; with none following, the
    line after the last statement before it (line 1 for an empty module). Its columns are zeroed, so no carets
    are drawn.
    """
    first_index = body.index(header[0])
    following_index = first_index + len(header)
    if following_index < len(body):
        line = body[following_index].lineno
    elif first_index:
        line = (body[first_index - 1].end_lineno or body[first_index - 1].lineno) + 1
    else:
        line = 1
    for node in (descendant for statement in header for descendant in ast.walk(statement)):
        if isinstance(node, (ast.stmt, ast.expr)):
            node.lineno = node.end_lineno = line
            node.col_offset = node.end_col_offset = 0


def _encode_tree(instrumented_tree: ast.Module) -> str | None:
    """Return ``instrumented_tree`` pickled, zlib compressed and base64 encoded, or ``None`` if nested too deeply.

    The subprocess compiles the tree itself, under the real file path, so the original line numbers survive and
    the subprocess's own optimize level and warning filters apply. Pickling recurses once per level of nesting,
    bounded by the recursion limit (about 250 ``elif`` branches reach it on Python 3.11; on 3.12 and later
    pickling goes much less deep per level and only fails at roughly 2,500 branches), so a ``RecursionError``
    here means the file is shipped as its unparsed ``source`` alone, with the reflowed line numbers of the
    releases before #563.
    """
    try:
        return base64.b64encode(zlib.compress(pickle.dumps(ast.fix_missing_locations(instrumented_tree)))).decode(
            'ascii'
        )
    except RecursionError:
        return None


def _prepend_injection(body: list[ast.stmt], injection_nodes: list[ast.stmt]) -> list[ast.stmt]:
    """Insert injection nodes after any module docstring and future imports.

    Python requires that ``from __future__`` imports appear before all other
    statements (except the module docstring).  Placing the gremlin activation
    code first would violate this rule when the source already contains a
    ``from __future__`` import, causing a ``SyntaxError`` at compile time.
    This function inserts the injection at the AST level so
    the final ordering is always:

    1. Module docstring (if present)
    2. ``from __future__`` imports (if present)
    3. Injection nodes
    4. Remaining statements

    Args:
        body: The top-level statement list from an instrumented ``ast.Module``.
        injection_nodes: Parsed AST nodes for the gremlin activation code.

    Returns:
        A new statement list with injection nodes placed at the correct position.
    """
    insert_position = 0

    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        insert_position = 1

    while insert_position < len(body):
        node = body[insert_position]
        if isinstance(node, ast.ImportFrom) and node.module == '__future__':
            insert_position += 1
        else:
            break

    return body[:insert_position] + injection_nodes + body[insert_position:]


def _get_bootstrap_script() -> str:
    """Return the bootstrap script that installs the origin finder and runs pytest.

    The bootstrap script:
    1. Reads instrumented sources from a JSON file
    2. Installs the origin finder, a MetaPathFinder that intercepts imports for instrumented modules
    3. Runs pytest with any provided arguments

    Note: The use of compile() and the exec built-in here is intentional and safe.
    We are executing pre-transformed AST code from our own instrumentation process,
    not arbitrary user input. This is the standard pattern for custom import loaders.

    Returns:
        The bootstrap script source code.
    """
    # The bootstrap script uses exec() to run compiled code in module namespace.
    # This is the standard Python pattern for import loaders (see importlib docs).
    # The code being executed is our own instrumented AST, not untrusted input.
    script = """#!/usr/bin/env python
'''Bootstrap script for pytest-gremlins mutation testing.

This script installs the origin finder to intercept module imports and provide
instrumented code with mutation switching logic, then runs pytest.
'''

import json
import os
import sys
import traceback

__ORIGIN_FINDER_SOURCE__

__NODE_ID_ARGS_SOURCE__


def main():
    sources_file = os.environ.get('PYTEST_GREMLINS_SOURCES_FILE')
    if not sources_file:
        print('Error: PYTEST_GREMLINS_SOURCES_FILE not set', file=sys.stderr)
        sys.exit(__USAGE_ERROR_EXIT_CODE__)

    with open(sources_file, encoding='utf-8') as f:
        instrumented_sources = json.load(f)

    # Serve each instrumented file under whatever name the import system resolves it to.
    finder = install(instrumented_sources)

    # Now run pytest with remaining arguments. pytest is imported only now: its own imports (pluggy,
    # iniconfig, pygments) must be served by the finder installed above, or a project mutating one of
    # them would run unmutated.
    import pytest
    from _pytest.config import ConftestImportFailure

    class FinderFronter:
        # Kept although the gremlins plugin has the same re-front in its own pytest_load_initial_conftests:
        # that plugin is not loaded when gremlin runs disable plugin autoload (the pytest-rerunfailures
        # case, #684) or run under -p no:gremlins, and this class does not depend on it being loaded.
        # pytest parses its command line, which puts its assertion-rewrite hook at the front of
        # sys.meta_path, ahead of our finder, so the hook would serve (and we would never instrument)
        # every conftest.py and python_files match. Re-front the finder after the hook exists but before
        # any conftest or test module is imported. The loader still applies pytest's assertion rewriting to
        # what the hook would have served. Plugins loaded earlier (-p, entry points) are already imported
        # and stay uninstrumented.
        @pytest.hookimpl(hookwrapper=True)
        def pytest_load_initial_conftests(self, early_config, parser, args):
            if finder in sys.meta_path:
                sys.meta_path.remove(finder)
                sys.meta_path.insert(0, finder)
            yield

    class SuiteLoadRecorder:
        # Records, in-process, that the suite could not be loaded. pytest reports an
        # unloadable suite with exit code 2 or 4, and our own bad arguments with 4 too,
        # so the exit code alone cannot tell a mutant-caused failure from our bug.
        def __init__(self):
            self.suite_failed_to_load = False

        @pytest.hookimpl(hookwrapper=True)
        def pytest_load_initial_conftests(self, early_config, parser, args):
            outcome = yield
            if outcome.excinfo is not None and issubclass(outcome.excinfo[0], ConftestImportFailure):
                self.suite_failed_to_load = True

        def pytest_collectreport(self, report):
            if report.failed:
                self.suite_failed_to_load = True

        @pytest.hookimpl(hookwrapper=True)
        def pytest_collection(self, session):
            outcome = yield
            if outcome.excinfo is None or not issubclass(outcome.excinfo[0], pytest.UsageError):
                return
            # A requested node id that is not found (for example a changed parametrize id) is the
            # mutant's doing, but only if the file it names still exists. A missing file is ours.
            if all(os.path.exists(argument.split('::')[0]) for argument in session.config.args):
                self.suite_failed_to_load = True

    # The parent writes this marker when its unmutated control run could not load the suite here,
    # in which case a load failure says nothing about the mutant and must stay a plain pytest error.
    marker = os.path.join(os.path.dirname(sources_file), '__UNATTRIBUTABLE_MARKER__')
    can_attribute_load_failures = not os.path.exists(marker)

    # The parent keeps node ids off the command line (Windows caps it at 32,767 characters) and names a
    # file holding them; pytest receives the same arguments it would with the ids appended to argv. A file
    # that cannot be read exits with pytest's usage error code, never 1, which would score as a kill.
    try:
        pytest_args = args_with_node_ids_from_file(sys.argv[1:])
    except (OSError, ValueError, RecursionError, MemoryError) as error:
        print(f'pytest-gremlins: cannot read the node ids file for this run ({error})', file=sys.stderr)
        sys.exit(int(pytest.ExitCode.USAGE_ERROR))

    recorder = SuiteLoadRecorder()
    exit_code = pytest.main(pytest_args, plugins=[FinderFronter(), recorder])
    load_failure_exit = exit_code in (pytest.ExitCode.USAGE_ERROR, pytest.ExitCode.INTERRUPTED)
    if can_attribute_load_failures and recorder.suite_failed_to_load and load_failure_exit:
        exit_code = __COLLECTION_FAILED_EXIT_CODE__
    sys.exit(exit_code)


if __name__ == '__main__':
    # An exception that escapes main (a plugin that cannot register, a corrupt sources file, a hook that raises
    # after the tests ran) would end the interpreter with exit 1, the code for a failing test, and score the
    # mutant as caught although no test failed. Exit with pytest's internal-error code instead; SystemExit and
    # KeyboardInterrupt pass through.
    # pytest.fail and pytest.skip raise BaseException subclasses, so the guard catches BaseException. The
    # parent keeps only the first 2000 characters of stderr, so a one-line cause comes before the traceback.
    try:
        main()
    except (SystemExit, KeyboardInterrupt):
        raise
    except BaseException as error:
        cause = ''.join(traceback.format_exception_only(type(error), error)).strip()
        print(
            f'pytest-gremlins: the gremlin subprocess crashed outside a test, so pytest did not finish: {cause[:500]}',
            file=sys.stderr,
        )
        traceback.print_exc()
        sys.exit(__INTERNAL_ERROR_EXIT_CODE__)
"""
    return (
        script.replace('__COLLECTION_FAILED_EXIT_CODE__', str(GREMLIN_COLLECTION_FAILED_EXIT_CODE))
        .replace('__USAGE_ERROR_EXIT_CODE__', str(int(pytest.ExitCode.USAGE_ERROR)))
        .replace('__INTERNAL_ERROR_EXIT_CODE__', str(int(pytest.ExitCode.INTERNAL_ERROR)))
        .replace('__UNATTRIBUTABLE_MARKER__', UNATTRIBUTABLE_MARKER)
        .replace('__ORIGIN_FINDER_SOURCE__', inspect.getsource(origin_finder))
        .replace('__NODE_ID_ARGS_SOURCE__', inspect.getsource(node_id_args))
    )


def _get_lightweight_runner_script() -> str:
    """Return a lightweight test runner that avoids full pytest startup.

    Instead of running ``pytest.main()``, this script directly imports test
    modules and calls test functions.  When it was enabled it skipped ~900ms
    of pytest startup per subprocess, at the cost of not reproducing what
    pytest does around a test call.

    The runner handles class-based tests (``TestFoo::test_bar``) and
    function-based tests (``test_bar``), with ``-x`` semantics (stop on
    first failure).  Exit 0 = survived, exit 1 = zapped, and
    ``LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE`` = the runner could not run a test
    faithfully and abstains rather than fabricate a verdict.

    The runner is not written by ``_write_instrumented_sources`` while it is disabled
    (https://github.com/mikelane/pytest-gremlins/issues/538); the generator is kept as groundwork.

    Returns:
        The lightweight runner script source code.
    """
    script = '''#!/usr/bin/env python
"""Lightweight test runner for pytest-gremlins -- skips full pytest startup."""

import importlib.util
import inspect
import json
import os
import sys
import traceback
import unittest

__ORIGIN_FINDER_SOURCE__


def install_origin_finder():
    """Install the origin finder from sources.json."""
    sources_file = os.environ.get('PYTEST_GREMLINS_SOURCES_FILE')
    if not sources_file:
        return

    with open(sources_file, encoding='utf-8') as f:
        instrumented_sources = json.load(f)

    install(instrumented_sources)


def load_test_module(file_path):
    """Import a test module from file path."""
    module_name = file_path.replace('/', '.').replace(os.sep, '.').removesuffix('.py')
    if module_name in sys.modules:
        return sys.modules[module_name]

    spec = importlib.util.spec_from_file_location(module_name, file_path)
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module
    spec.loader.exec_module(module)
    return module


CANNOT_VERIFY_EXIT_CODE = __CANNOT_VERIFY_EXIT_CODE__
PASSED = 'passed'
CAUGHT = 'caught'
CANNOT_VERIFY = 'cannot_verify'
OUTCOME_MODULES = ('builtins', '_pytest.outcomes')
UNEXECUTED_OUTCOMES = ('Skipped', 'XFailed')


def cannot_verify(test_spec, reason):
    """Report why a test could not be judged without pytest, and abstain."""
    sys.stderr.write('pytest-gremlins lightweight runner cannot verify %s: %s\\n' % (test_spec, reason))
    return CANNOT_VERIFY


def is_unexecuted_outcome(exc):
    """Return True when a pytest skip/xfail was raised from inside the test body."""
    if isinstance(exc, unittest.SkipTest):
        return True
    return type(exc).__module__ in OUTCOME_MODULES and type(exc).__name__ in UNEXECUTED_OUTCOMES


def resolve_test_callable(module, parts):
    """Return (callable, None) or (None, reason) for the node ID parts after the file."""
    owner = module
    if len(parts) == 2:
        cls = getattr(module, parts[0], None)
        if cls is None:
            return None, 'class %s not found' % parts[0]
        try:
            owner = cls()
        except Exception as exc:
            return None, 'class %s could not be instantiated: %r' % (parts[0], exc)
    func = getattr(owner, parts[-1], None)
    if not callable(func):
        return None, 'test %s not found' % parts[-1]
    try:
        inspect.signature(func).bind()
    except TypeError:
        return None, 'test requires arguments (fixtures or parametrization)'
    except ValueError:
        pass
    return func, None


def run_test(test_spec, rootdir):
    """Run a single test from its node ID.

    Returns PASSED, CAUGHT (the test body raised), or CANNOT_VERIFY when the
    test cannot be run faithfully as a bare callable.
    """
    parts = test_spec.split('::')
    if len(parts) not in (2, 3):
        return cannot_verify(test_spec, 'unexpected node ID format')

    try:
        module = load_test_module(os.path.join(rootdir, parts[0]))
    except Exception as exc:
        return cannot_verify(test_spec, 'test module failed to load: %r' % (exc,))
    if module is None:
        return cannot_verify(test_spec, 'test module could not be imported')

    func, reason = resolve_test_callable(module, parts[1:])
    if func is None:
        return cannot_verify(test_spec, reason)

    try:
        returned = func()
    except KeyboardInterrupt:
        raise
    except BaseException as exc:
        if is_unexecuted_outcome(exc):
            return cannot_verify(test_spec, 'test was skipped or xfailed at runtime')
        return CAUGHT

    if inspect.isawaitable(returned) or inspect.isgenerator(returned):
        if hasattr(returned, 'close'):
            returned.close()
        return cannot_verify(test_spec, 'test returned an awaitable or generator that pytest would drive')
    return PASSED


def setup_pythonpath(rootdir):
    """Add project source directories to sys.path.

    Reads pythonpath from pyproject.toml if available, otherwise adds
    common source directories (src/, lib/).
    """
    pyproject = os.path.join(rootdir, 'pyproject.toml')
    added = False
    if os.path.exists(pyproject):
        try:
            import tomllib
        except ImportError:
            try:
                import tomli as tomllib
            except ImportError:
                tomllib = None

        if tomllib is not None:
            with open(pyproject, 'rb') as f:
                data = tomllib.load(f)
            paths = (data.get('tool', {}).get('pytest', {})
                     .get('ini_options', {}).get('pythonpath', []))
            for p in paths:
                full = os.path.join(rootdir, p)
                if full not in sys.path:
                    sys.path.insert(0, full)
                    added = True

    if not added:
        for candidate in ['src', 'lib', '.']:
            full = os.path.join(rootdir, candidate)
            if os.path.isdir(full) and full not in sys.path:
                sys.path.insert(0, full)

    if rootdir not in sys.path:
        sys.path.insert(0, rootdir)


def main():
    rootdir = os.environ.get('GREMLIN_ROOTDIR', os.getcwd())
    setup_pythonpath(rootdir)
    install_origin_finder()

    unverifiable = False
    for spec in sys.argv[1:]:
        outcome = run_test(spec, rootdir)
        if outcome == CAUGHT:
            sys.exit(1)
        if outcome == CANNOT_VERIFY:
            unverifiable = True

    sys.exit(CANNOT_VERIFY_EXIT_CODE if unverifiable else 0)


def guarded_main():
    try:
        main()
    except SystemExit:
        raise
    except BaseException:
        traceback.print_exc()
        sys.exit(CANNOT_VERIFY_EXIT_CODE)


if __name__ == '__main__':
    guarded_main()
'''
    return script.replace('__CANNOT_VERIFY_EXIT_CODE__', str(LIGHTWEIGHT_CANNOT_VERIFY_EXIT_CODE)).replace(
        '__ORIGIN_FINDER_SOURCE__', inspect.getsource(origin_finder)
    )


def _cleanup_instrumented_dir(instrumented_dir: Path | None) -> None:
    """Clean up the temporary instrumented files directory.

    Args:
        instrumented_dir: Path to the directory to remove, or None.
    """
    if instrumented_dir is not None and instrumented_dir.exists():
        shutil.rmtree(instrumented_dir, ignore_errors=True)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    """After all tests run, execute mutation testing, write the reports, then decide the exit-status gates.

    The reports and gates are handled here rather than in ``pytest_terminal_summary``: pytest only calls that hook
    when the terminal reporter is loaded, and the terminal reporter's own ``pytest_sessionfinish`` wrapper calls it
    after this hook returns, so the summary prints outcomes that are already decided. The reports are written
    first, so a gate message can point at a report file that exists. The gates run even when writing the reports raises,
    so a crashing writer cannot leave the exit status undecided.
    """
    _run_gremlins_after_baseline(session, exitstatus)
    try:
        _write_session_reports(session)
    finally:
        _apply_exit_gates(session)


def _run_gremlins_after_baseline(session: pytest.Session, exitstatus: int) -> None:
    """Execute mutation testing once the baseline run is over.

    **Two-phase xdist flow**: when xdist is active, this hook (decorated with
    ``trylast=True``) fires after xdist tears down its workers.  It reconstructs
    the full item list from ``xdist_item_ids`` collected by
    ``pytest_xdist_node_collection_finished``, then runs gremlin generation and
    mutation testing as normal.  Phase 1 (xdist test run) and Phase 2 (gremlins
    mutations) are therefore temporally isolated with no shared mutable state.
    """
    gremlin_session = _session_for(session.config)
    if gremlin_session is None or not gremlin_session.enabled:
        return

    if _is_xdist_worker(session.config):
        return

    if _skip_mutation_unless_baseline_is_green(gremlin_session, exitstatus):
        return

    config = session.config
    rootdir = _get_rootdir(config)

    if gremlin_session.xdist_active:
        _rebuild_state_from_xdist_workers(session, gremlin_session, rootdir)

    if gremlin_session.selection_hook is not None:
        gremlin_session.selection_hook(gremlin_session)

    if not gremlin_session.gremlins:
        if gremlin_session.explain_gremlin_id is not None:
            _print_terminal_notices(gremlin_session)
            cause = (
                'Files were skipped (see above).'
                if gremlin_session.skipped_files
                else 'Check your `paths`/`--gremlin-targets` configuration.'
            )
            _print_to_stdout(
                f'--gremlin-explain: no gremlins were generated in this session (nothing to explain). {cause}'
            )
            gremlin_session.enabled = False
        return

    # The control runs, the serial pre-scan and the sharded pre-scan's shards start test commands in their own
    # sessions, so a SIGTERM must reach them through the same cleanup as the mutation run.
    with process_tree.sigterm_cleanup():
        has_run_gremlins = _collect_coverage_then_run_gremlins(session, gremlin_session, rootdir)
    if has_run_gremlins:
        _report_unmapped_selections(gremlin_session)


def _collect_coverage_then_run_gremlins(
    session: pytest.Session, gremlin_session: GremlinSession, rootdir: Path
) -> bool:
    """Run the coverage pre-scan, check the unmutated suite loads, then run every gremlin.

    Returns:
        True once the gremlins ran, so their results are on ``gremlin_session``. False when ``--gremlin-explain``
        stopped after the pre-scan, so no gremlin ran.
    """
    config = session.config
    if gremlin_session.skip_coverage_prescan:
        _key_the_cache(gremlin_session, None)
    else:
        recorded_modules = _collect_coverage(gremlin_session, rootdir)
        _reload_pytest_cov_data(config)
        if recorded_modules is None and gremlin_session.cache_key_inputs is not None:
            _report_an_uncacheable_run()
        else:
            _key_the_cache(gremlin_session, recorded_modules)

    if _maybe_short_circuit_for_explain(gremlin_session):
        return False

    _warn_about_slow_baseline_tests(gremlin_session)
    # Overlapping runs that share a temporary folder delete each other's files (#1317).
    with _session_run_root_or_exit(gremlin_session.basetemp) as run_root:
        gremlin_session.run_root = run_root
        try:
            _verify_suite_loads_unmutated(session, gremlin_session)
            gremlin_session.results = _dispatch_mutation_run(session, gremlin_session)
            if gremlin_session.review_hook is not None:
                gremlin_session.review_hook(gremlin_session)
        finally:
            gremlin_session.run_root = None
    return True


@contextlib.contextmanager
def _session_run_root_or_exit(session_basetemp: Path | None) -> collections.abc.Generator[Path]:
    """Open the session's run root, or end the run with a usage error that names the folder and its setting."""
    with contextlib.ExitStack() as stack:
        try:
            run_root = stack.enter_context(session_run_root(session_basetemp))
        except RunRootUnavailableError as unavailable:
            pytest.exit(str(unavailable), returncode=_USAGE_ERROR_EXIT_CODE)
        yield run_root


def _reload_pytest_cov_data(config: pytest.Config) -> None:
    """Reload pytest-cov's in-memory coverage from the ``.coverage`` file the pre-scan just wrote.

    Without this, pytest-cov reports from its outer-session measurement (empty, since the outer session runs no
    application tests). Detection uses ``get_plugin('_cov')``, which is only registered when ``--cov`` is actually
    active: ``'pytest_cov'`` is always present when the package is installed, regardless of ``--cov``.
    """
    cov_plugin = config.pluginmanager.get_plugin('_cov')
    if cov_plugin is not None and hasattr(cov_plugin, 'cov') and cov_plugin.cov is not None:
        cov_plugin.cov.load()


def _warn_about_slow_baseline_tests(gremlin_session: GremlinSession) -> None:
    """Warn once, before any gremlin runs, about baseline tests too slow to ever confirm a timeout.

    The baseline durations come from the test reports the recorder saw, so a mode that produced none says nothing.
    """
    warning = slow_baseline_warning(
        gremlin_session.baseline_test_seconds, gremlin_session.mutant_timeout, gremlin_session.mutant_attempt_timeout
    )
    if warning is not None:
        print(f'\n{warning}', file=sys.stderr)


def _verify_suite_loads_unmutated(session: pytest.Session, gremlin_session: GremlinSession) -> None:
    """Check that the gremlin subprocess can load the unmutated suite, before any gremlin runs.

    A load failure under a mutant is only attributable to the mutant if the same subprocess
    harness loads the suite cleanly without one. The baseline run is a different process, so it
    cannot vouch for that. When the control run fails, a marker next to ``sources.json`` makes the
    bootstrap stop reporting load failures as kills, so every mapping site scores them as errors.
    Only gremlins that will actually run count: pardoned, unrunnable and cached ones are skipped, and when none
    is left no subprocess is spawned and nothing is printed. The union of the remaining selections is
    an early-out only; each collection kill is confirmed against its own selection by
    :func:`_confirm_collection_kill`.
    """
    instrumented_dir = gremlin_session.instrumented_dir
    if instrumented_dir is None:
        return
    gremlins_to_run = 0
    selected_node_ids: set[str] = set()
    for gremlin in gremlin_session.gremlins:
        if _immediate_result_if_pardoned(gremlin) is not None:
            continue
        selected_tests = _select_tests_for_gremlin_prioritized(gremlin, gremlin_session)
        if _immediate_result_if_selection_unrunnable(gremlin, gremlin_session) is not None:
            continue
        if _check_cache_for_gremlin(gremlin, selected_tests, gremlin_session) is not None:
            continue
        selected_node_ids.update(_node_ids_for_tests(selected_tests, gremlin_session))
        gremlins_to_run += 1
    if not gremlins_to_run:
        return
    outcome = _collect_unmutated(gremlin_session, _get_rootdir(session.config), sorted(selected_node_ids))
    logger.debug('Unmutated control run took %.1fs (loads cleanly: %s)', outcome.seconds, outcome.loads_cleanly)
    if outcome.loads_cleanly:
        return
    gremlin_session.load_failures_attributable = False
    try:
        (instrumented_dir / UNATTRIBUTABLE_MARKER).write_text('', encoding='utf-8')
    except OSError as write_error:
        print(
            f'pytest-gremlins: could not write the load-failure marker ({write_error}); '
            'load failures under a mutant may be scored as kills.',
            file=sys.stderr,
        )
    print(build_diagnostic(outcome.output), file=sys.stderr)


def _node_ids_for_tests(selected_tests: Sequence[str], gremlin_session: GremlinSession) -> list[str]:
    """Return the node ids behind ``selected_tests``, in order, skipping names with no node id."""
    return [
        gremlin_session.test_node_ids[test_name]
        for test_name in selected_tests
        if test_name in gremlin_session.test_node_ids
    ]


def _xdist_tests_by_claimed_file(node_ids: Sequence[str], rootdir: Path) -> list[tuple[Path, str]]:
    """Pair each worker-reported node id with the file it names from ``rootdir``.

    The controller has no items, so no test file is known independently of the node id.  An id whose file part
    is empty or names a missing file still fails the check.
    """
    return [(rootdir / node_id.split('::', maxsplit=1)[0], node_id) for node_id in node_ids]


def _rebuild_state_from_xdist_workers(
    session: pytest.Session,
    gremlin_session: GremlinSession,
    rootdir: Path,
) -> None:
    """Reconstruct the item list from worker-reported IDs and generate gremlins (xdist Phase 2)."""
    xdist_ids = gremlin_session.xdist_item_ids or []
    if not xdist_ids:
        logger.warning(
            'pytest_sessionfinish: xdist Phase 2 starting with zero item IDs; '
            'pytest_xdist_node_collection_finished may not have fired'
        )
    normalized = _make_node_ids_relative(xdist_ids, rootdir)
    gremlin_session.test_node_ids = {nid: nid for nid in normalized}
    xdist_name_to_nodes: dict[str, list[str]] = {}
    for nid in normalized:
        func_name = nid.split('::')[-1]
        xdist_name_to_nodes.setdefault(func_name, []).append(nid)
    gremlin_session.test_name_to_node_ids = xdist_name_to_nodes
    gremlin_session.total_tests = len(normalized)
    logger.debug('pytest_sessionfinish: xdist Phase 2 reconstructed %d test node IDs', len(normalized))
    source_files = _discover_source_files(session, gremlin_session)
    gremlin_session.source_files = source_files
    if source_files:
        _reject_argument_files_gremlin_runs_cannot_read(session.config, rootdir)
        _reject_node_ids_gremlin_runs_cannot_resolve(_xdist_tests_by_claimed_file(normalized, rootdir), rootdir)
    gremlin_session.cache_key_inputs = _cache_key_inputs(gremlin_session, session.config, source_files, rootdir)
    logger.debug('pytest_sessionfinish: xdist Phase 2 discovered %d source files', len(source_files))
    _generate_gremlins(gremlin_session, source_files, rootdir)
    logger.debug('pytest_sessionfinish: xdist Phase 2 generated %d gremlins', len(gremlin_session.gremlins))


_FIXED_BASELINE_SKIP_REASONS: dict[int, str] = {
    pytest.ExitCode.INTERRUPTED: 'the baseline test session was interrupted; rerun it to completion first',
    pytest.ExitCode.USAGE_ERROR: 'pytest reported a usage error (exit 4)',
    pytest.ExitCode.NO_TESTS_COLLECTED: 'no tests were collected',
}


_POSSIBLY_GREEN_STATUSES = (pytest.ExitCode.OK, pytest.ExitCode.TESTS_FAILED)

_NON_TEST_CHECK_NOTE = (
    'pytest-gremlins: baseline tests all passed; the non-zero exit came from a non-test check '
    '(e.g. --cov-fail-under), so mutation testing continues'
)


def _baseline_skip_reason(gremlin_session: GremlinSession, exitstatus: int) -> str:
    """Explain why a non-green baseline cannot back mutation verdicts."""
    if gremlin_session.collection_errors:
        return f'test collection failed ({gremlin_session.collection_errors} error(s)); fix the collection errors first'
    failed_tests = len(gremlin_session.baseline_failed_test_ids)
    if exitstatus == pytest.ExitCode.TESTS_FAILED and failed_tests:
        return f'{failed_tests} baseline test(s) failed; mutation scores need a passing suite'
    if gremlin_session.baseline_aborted and exitstatus in _POSSIBLY_GREEN_STATUSES:
        return 'the baseline test session was stopped early (pytest.exit)'
    return _FIXED_BASELINE_SKIP_REASONS.get(exitstatus, f'the baseline run ended with exit code {int(exitstatus)}')


def _is_green_baseline(gremlin_session: GremlinSession, exitstatus: int) -> bool:
    """Whether every baseline test ran to completion and passed.

    Exit status 1 with no failed test report means a non-test check (such as
    ``--cov-fail-under``) failed the run, which does not undermine the tests.
    """
    return (
        exitstatus in _POSSIBLY_GREEN_STATUSES
        and not gremlin_session.baseline_aborted
        and not gremlin_session.collection_errors
        and not gremlin_session.baseline_failed_test_ids
    )


def _skip_mutation_unless_baseline_is_green(gremlin_session: GremlinSession, exitstatus: int) -> bool:
    """Disable mutation testing unless the baseline is positively green.

    A gremlin is zapped when a covering test fails, so a baseline with failing
    tests, collection errors, or an aborted run would yield unfounded verdicts.
    This is an allowlist: only a completed run whose tests all passed proceeds
    (exit status OK, or TESTS_FAILED caused solely by a non-test check, which
    prints a note).  Anything else prints one reason to stderr and disables the
    session so no report is rendered.  pytest's own exit status is never changed.

    Returns:
        True when the caller must stop without running mutation testing.
    """
    if _is_green_baseline(gremlin_session, exitstatus):
        if exitstatus == pytest.ExitCode.TESTS_FAILED:
            print(_NON_TEST_CHECK_NOTE, file=sys.stderr)
        for ini_warning in gremlin_session.rerun_ini_warnings:
            print(ini_warning, file=sys.stderr)
        rerun_warning = baseline_rerun_warning(gremlin_session.baseline_rerun_test_ids)
        if rerun_warning is not None:
            print(rerun_warning, file=sys.stderr)
        return False
    reason = _baseline_skip_reason(gremlin_session, exitstatus)
    for notice in gremlin_session.terminal_notices:
        print(notice, file=sys.stderr)
    print(f'pytest-gremlins: skipping mutation testing because {reason}', file=sys.stderr)
    gremlin_session.enabled = False
    return True


def _encodable_for_stream(text: str, stream: object) -> str:
    """Return ``text`` with any character ``stream`` cannot encode replaced by its backslash escape.

    A stream with no known encoding is treated as UTF-8.

    Args:
        text: The text about to be written.
        stream: The text stream it is written to.

    Returns:
        ``text``, unchanged when the stream can encode it.

    Examples:
        >>> from unittest import mock
        >>> dash = chr(0x2014)
        >>> escaped = _encodable_for_stream(f'a {dash} b', mock.Mock(encoding='ascii'))
        >>> escaped == 'a ' + chr(92) + 'u2014 b'
        True
        >>> kept = _encodable_for_stream(f'a {dash} b', mock.Mock(encoding='utf-8'))
        >>> kept == f'a {dash} b'
        True
    """
    encoding = getattr(stream, 'encoding', None) or 'utf-8'
    return text.encode(encoding, errors='backslashreplace').decode(encoding, errors='replace')


def _encodable_for_stdout(text: str) -> str:
    """Return ``text`` with any character the current stdout cannot encode replaced, so printing never raises.

    Args:
        text: The text about to be printed.

    Returns:
        ``text``, unchanged when stdout can encode it.

    Examples:
        >>> import sys
        >>> from unittest import mock
        >>> dash = chr(0x2014)
        >>> with mock.patch.object(sys, 'stdout', mock.Mock(encoding='ascii')):
        ...     escaped = _encodable_for_stdout(f'a {dash} b')
        >>> escaped == 'a ' + chr(92) + 'u2014 b'
        True
    """
    return _encodable_for_stream(text, sys.stdout)


def _print_to_stdout(text: str, *, end: str = '\n', flush: bool = False) -> None:
    """Print ``text`` to stdout, escaping any character the stdout encoding cannot hold.

    Args:
        text: The line to print.
        end: What to print after ``text``.
        flush: Whether to flush stdout after printing.
    """
    print(_encodable_for_stdout(text), end=end, flush=flush)


def _print_terminal_notices(gremlin_session: GremlinSession) -> None:
    """Print the queued terminal notices for paths that disable the session before the summary hook."""
    for notice in gremlin_session.terminal_notices:
        _print_to_stdout(notice)


def _maybe_short_circuit_for_explain(gremlin_session: GremlinSession) -> bool:
    """Run ``--gremlin-explain`` if requested and report whether to bail out.

    When ``explain_gremlin_id`` is set we print the diagnostic, disable the
    session, and tell the caller to skip the mutation loop. Returns ``True``
    when the caller must return without running mutations.
    """
    if gremlin_session.explain_gremlin_id is None:
        return False
    _emit_selection_explainer(gremlin_session)
    gremlin_session.results = []
    return True


def _dispatch_mutation_run(
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Pick the execution mode (batch / parallel / default) and run it."""
    if gremlin_session.batch_enabled:
        return _run_batch_mutation_testing(session, gremlin_session)
    if gremlin_session.parallel_enabled:
        return _run_parallel_mutation_testing(session, gremlin_session)
    return _run_mutation_testing(session, gremlin_session)


def _make_node_ids_relative(node_ids: list[str], rootdir: Path) -> list[str]:
    """Convert pytest node IDs to be relative to rootdir.

    Pytest node IDs can be absolute paths in some contexts (e.g., when using
    pytester fixture). This function converts them to relative paths so they
    work correctly when running pytest from within rootdir.

    Also strips any suffixes added by plugins (e.g., pytest-test-categories
    adds "[SMALL]" suffix) since these are display-only decorations.

    Args:
        node_ids: List of pytest node IDs, which may include absolute paths.
        rootdir: The root directory of the project.

    Returns:
        List of node IDs with paths made relative to rootdir.
    """
    relative_node_ids = []
    for node_id in node_ids:
        # Strip any plugin-added suffixes like "[SMALL]", "[MEDIUM]", etc.
        # These are display decorations, not part of the actual node ID
        cleaned_node_id = strip_marker_suffix(node_id)

        # Node IDs have format: path/to/file.py::test_name
        # or just: file.py::test_name
        if '::' in cleaned_node_id:
            path_part, test_part = cleaned_node_id.split('::', 1)
            path_obj = Path(path_part)
            if path_obj.is_absolute() and path_obj.is_relative_to(rootdir):
                relative_path = path_obj.relative_to(rootdir)
                # Use forward slashes for consistency in pytest node IDs
                relative_node_ids.append(f'{relative_path.as_posix()}::{test_part}')
            else:
                relative_node_ids.append(cleaned_node_id)
        # No :: separator, just a path - make it relative if absolute
        else:
            path_obj = Path(cleaned_node_id)
            if path_obj.is_absolute() and path_obj.is_relative_to(rootdir):
                relative_path = path_obj.relative_to(rootdir)
                relative_node_ids.append(relative_path.as_posix())
            else:
                relative_node_ids.append(cleaned_node_id)
    return relative_node_ids


def _report_diagnostic(message: str) -> None:
    """Write a run-time diagnostic to stderr.

    Not ``warnings.warn``: these run inside ``pytest_sessionfinish``, where a user's
    ``filterwarnings = error`` would escalate them into a crash (issue #543).

    Args:
        message: The diagnostic text, written as a single line to stderr.
    """
    print(message, file=sys.stderr)


def _warn_prescan_timeout(seconds: int, attempt_timeout: int | None = None) -> None:
    """Warn that the pre-scan timed out, which is a different cause from "no data" (issues #503, #673)."""
    scaled_note = scaled_limit_note(attempt_timeout, seconds)
    advice = limit_advice(seconds, attempt_timeout, unscaled_name='it', raise_advice=COVERAGE_TIMEOUT_RAISE_ADVICE)
    if limit_is_capped(seconds):
        advice += ', or speed up the test suite'
    _report_diagnostic(
        f'pytest-gremlins: coverage pre-scan exceeded {seconds}s{scaled_note}; '
        'coverage-guided test selection disabled '
        f'({advice})'
    )


def _warn_prescan_launch_failure(launch_error: CoveragePrescanLaunchError) -> None:
    """Warn that the pre-scan could not be run, naming the cause (issue #485)."""
    _report_diagnostic(
        f'pytest-gremlins: coverage pre-scan could not start ({launch_error.cause}); '
        'coverage-guided test selection disabled, so every gremlin runs the full test suite'
    )


def _warn_no_coverage_data() -> None:
    """Warn that the pre-scan finished but recorded nothing (issue #113)."""
    _report_diagnostic(
        'Coverage collection returned no data. '
        'If you have --cov in pytest addopts, this may interfere with '
        "gremlins' coverage-guided test selection. "
        'See https://github.com/mikelane/pytest-gremlins/issues/113'
    )


def _run_prescan_reporting_problems(
    node_ids: list[str],
    rootdir: Path,
    gremlin_session: GremlinSession,
    *,
    coverage_include: list[str] | None,
    record_dir: Path | None = None,
) -> dict[str, dict[str, list[int]]]:
    """Run the coverage pre-scan, warning (with the right cause) when it yields nothing."""
    prescan_timeout = _prescan_timeout(gremlin_session)
    try:
        coverage_data = _run_tests_with_coverage(
            node_ids,
            rootdir,
            name_to_node_ids=gremlin_session.test_name_to_node_ids,
            coverage_include=coverage_include,
            preserved_addopts=gremlin_session.preserved_addopts,
            doctest_ini_overrides=gremlin_session.doctest_ini_overrides,
            config_file_options=gremlin_session.config_file_options,
            rerun_options=gremlin_session.rerun_options,
            xdist_loader_options=gremlin_session.xdist_loader_options,
            timeout=prescan_timeout,
            prescan_workers=gremlin_session.prescan_workers,
            session_basetemp=gremlin_session.basetemp,
            record_dir=record_dir,
        )
    except CoveragePrescanTimeoutError as timeout_error:
        _warn_prescan_timeout(timeout_error.seconds, gremlin_session.coverage_attempt_timeout)
        return {}
    except CoveragePrescanLaunchError as launch_error:
        _warn_prescan_launch_failure(launch_error)
        return {}
    if not coverage_data:
        _warn_no_coverage_data()
    return coverage_data


def _collect_coverage(gremlin_session: GremlinSession, rootdir: Path) -> dict[str, frozenset[tuple[str, str]]] | None:
    """Collect coverage data by running tests with coverage.py.

    Runs the test suite with coverage collection using dynamic contexts to
    build a coverage map that maps source lines to the tests that execute them.

    Args:
        gremlin_session: The current gremlin session.
        rootdir: Root directory of the project.

    Returns:
        Each project module name the pre-scan processes loaded, with the files it came from, or None when a
        process left no readable record (see :mod:`pytest_gremlins.coverage.module_record`).
    """
    collector = CoverageCollector()
    gremlin_session.coverage_collector = collector

    test_node_ids = list(gremlin_session.test_node_ids.values())

    # Make node IDs relative to rootdir for subprocess execution
    # Pytest node IDs can be absolute paths in some contexts (e.g., pytester)
    relative_node_ids = _make_node_ids_relative(test_node_ids, rootdir)

    coverage_include = sorted({str(Path(gremlin.file_path).resolve()) for gremlin in gremlin_session.gremlins})

    with _module_record_directory(gremlin_session) as record_dir:
        coverage_data = _run_prescan_reporting_problems(
            relative_node_ids,
            rootdir,
            gremlin_session,
            coverage_include=coverage_include or None,
            record_dir=None if record_dir is None else Path(record_dir),
        )
        recorded_modules = (
            None
            if record_dir is None
            else read_module_records(
                record_dir, _prescan_process_count(relative_node_ids, gremlin_session.prescan_workers)
            )
        )
        if record_dir is not None and gremlin_session.cache_key_inputs is not None:
            import_path = read_import_path_records(record_dir)
            if import_path is None:
                recorded_modules = None
            else:
                gremlin_session.cache_key_inputs = dataclass_replace(
                    gremlin_session.cache_key_inputs, prescan_import_path=tuple(map(Path, sorted(import_path)))
                )

    gremlin_paths_map: dict[str, str] = {}
    for gremlin in gremlin_session.gremlins:
        abs_path = str(Path(gremlin.file_path).resolve())
        gremlin_paths_map[abs_path] = gremlin.file_path

    for test_name, file_coverage in coverage_data.items():
        normalized_coverage: dict[str, list[int]] = {}
        for file_path, lines in file_coverage.items():
            # Coverage.py stores paths relative to rootdir, so resolve them accordingly
            coverage_path = Path(file_path)
            if coverage_path.is_absolute():
                abs_path = str(coverage_path.resolve())
            else:
                abs_path = str((rootdir / coverage_path).resolve())
            if abs_path in gremlin_paths_map:
                gremlin_path = gremlin_paths_map[abs_path]
                if gremlin_path not in normalized_coverage:
                    normalized_coverage[gremlin_path] = []
                normalized_coverage[gremlin_path].extend(lines)

        if normalized_coverage:
            collector.record_test_coverage(test_name, normalized_coverage)

    gremlin_session.test_selector = TestSelector(collector.coverage_map)
    gremlin_session.prioritized_selector = PrioritizedSelector(collector.coverage_map)
    return recorded_modules


def _module_record_directory(gremlin_session: GremlinSession) -> AbstractContextManager[str | None]:
    """A temporary directory for the pre-scan's module record when the cache needs one, else no directory."""
    if gremlin_session.cache_key_inputs is None:
        return contextlib.nullcontext()
    return tempfile.TemporaryDirectory(prefix='pytest_gremlins_modules_', ignore_cleanup_errors=True)


def _prescan_process_count(node_ids: list[str], prescan_workers: int) -> int:
    """Return how many pre-scan processes run, each leaving one module record."""
    if prescan_workers > DEFAULT_PRESCAN_WORKERS:
        return len(split_into_shards(node_ids, prescan_workers))
    return 1


def _populate_coverage_from_line_bits(
    rows: list[tuple[int, int, bytes]],
    contexts: dict[int, str],
    files: dict[int, str],
    name_to_node_ids: dict[str, list[str]] | None,
    coverage_by_test: dict[str, dict[str, list[int]]],
) -> None:
    """Populate coverage_by_test from SQLite line_bits rows.

    Expands bare function names from coverage contexts to full node IDs
    using the reverse index, so downstream lookups (test selection, cache
    hashing) can match them against node-ID-keyed dicts.
    """
    for file_id, context_id, numbits in rows:
        if context_id not in contexts or file_id not in files:
            continue

        context = contexts[context_id]
        test_name = _extract_test_name_from_context(context)
        file_path = files[file_id]
        lines = _decode_numbits(numbits)

        if '::' not in test_name and name_to_node_ids is not None and name_to_node_ids:
            resolved_names = name_to_node_ids.get(test_name, [test_name])
        else:
            resolved_names = [test_name]

        for resolved_name in resolved_names:
            if resolved_name not in coverage_by_test:
                coverage_by_test[resolved_name] = {}
            if file_path not in coverage_by_test[resolved_name]:
                coverage_by_test[resolved_name][file_path] = []
            coverage_by_test[resolved_name][file_path].extend(lines)


# pytest-cov options that take NO value, so a token following them is unrelated and
# must be kept.  Every *other* cov option is treated as value-taking: when written
# without an inline ``=`` its following token is dropped as the value.  Erring toward
# "takes a value" keeps an unknown/new cov option (e.g. ``--cov-precision``) from
# leaving an orphaned value token behind; the explicit set below stops the known
# value-less switches from swallowing a following unrelated token.
_COV_FLAG_ONLY_OPTS = frozenset(
    {
        '--cov-branch',
        '--cov-append',
        '--cov-reset',
        '--no-cov',
        '--no-cov-on-fail',
    }
)

# ``--cov`` alone takes an *optional* value (pytest-cov defines it with
# ``nargs='?'``): a bare ``--cov`` immediately followed by another option has no
# value to consume, so the dash-prefix heuristic below only applies to this one
# option. Every other value-taking cov option (``--cov-report``,
# ``--cov-fail-under``, ``--cov-precision``, etc.) *requires* its value and must
# consume the next token unconditionally -- even one that happens to start with
# ``-`` (e.g. ``--cov-fail-under -1``) -- or it silently leaks into the
# re-injected addopts string as a stray, unrelated-looking token (issue #446).
_COV_OPTIONAL_VALUE_OPTS = frozenset({'--cov'})


def _is_cov_addopt(token: str) -> bool:
    """Return True if ``token`` is a pytest-cov option.

    Matches the exact ``--cov`` / ``--no-cov`` switches and their ``--cov-*`` /
    ``--no-cov-*`` families (each optionally with an inline ``=value``).  It does not
    match an unrelated option that merely shares the prefix, e.g.
    ``--covariance-threshold`` — pytest disables long-option abbreviation, so only the
    exact names and hyphenated families are pytest-cov's.
    """
    name = token.split('=', 1)[0]
    return name in ('--cov', '--no-cov') or name.startswith(('--cov-', '--no-cov-'))


# Registered as ``rerunfailures`` when found through its entry point (autoload, or ``-p rerunfailures``, which
# pytest resolves even with autoload disabled), as ``pytest_rerunfailures`` when loaded by module name
# (``-p pytest_rerunfailures``, ``pytest_plugins`` or ``PYTEST_PLUGINS``).
_RERUNFAILURES_ENTRY_POINT_NAME = 'rerunfailures'
_RERUNFAILURES_MODULE_NAME = 'pytest_rerunfailures'
_RERUNFAILURES_PLUGIN_NAMES = (_RERUNFAILURES_ENTRY_POINT_NAME, _RERUNFAILURES_MODULE_NAME)
# Blocking by the entry-point name also blocks the plugin when it is loaded by module name.
_BLOCK_RERUNFAILURES_OPTION = ('-p', 'no:rerunfailures')
_CONFTEST_FILE_NAME = 'conftest.py'  # pytest registers a conftest under its file path
_DISABLE_PLUGIN_AUTOLOAD_ENV_VAR = 'PYTEST_DISABLE_PLUGIN_AUTOLOAD'
_DISABLE_PLUGIN_AUTOLOAD_FLAG = '--disable-plugin-autoload'


def _arguments_gremlin_runs_inherit(config: pytest.Config) -> list[str]:
    """Return the arguments gremlin runs get from the project's ``addopts`` and from ``PYTEST_ADDOPTS``.

    The session's own command line is not among them: gremlin runs are given neither its flags nor its ``-p``.
    ``@file`` arguments are expanded, as pytest does, against the directory gremlin runs start in, which is the
    rootdir (not the directory the session was started from).  One that cannot be read contributes nothing
    (pytest rejects an unreadable one as a usage error before this runs), which errs toward a missed loader and
    so toward a missed kill rather than a false one.
    """
    return expand_argument_files(_unexpanded_inherited_arguments(config), base_dir=_get_rootdir(config))


def _unexpanded_inherited_arguments(config: pytest.Config) -> list[str]:
    """Return the ``addopts`` and ``PYTEST_ADDOPTS`` tokens, with each ``@file`` argument still unexpanded."""
    return [*config.getini('addopts'), *inherited_addopts_tokens(os.environ)]


def _reject_argument_files_gremlin_runs_cannot_read(config: pytest.Config, rootdir: Path) -> None:
    """Stop a run that has sources to mutate when an inherited relative ``@file`` exists only from the session's start.

    The file is looked up from the directory the session started in and from the rootdir (#686, #973).
    """
    session_dir = config.invocation_params.dir
    unreadable = argument_files_only_the_session_can_read(_unexpanded_inherited_arguments(config), session_dir, rootdir)
    if unreadable:
        raise pytest.UsageError(argument_file_mismatch_message(unreadable, session_dir, rootdir))


def _gremlin_runs_have_autoload_disabled(config: pytest.Config) -> bool:
    """Return whether gremlin runs start with pytest's plugin autoload disabled.

    They do when the environment they inherit sets the variable (pytest tests it for truthiness of the string),
    or when the flag reaches them through ``addopts`` or ``PYTEST_ADDOPTS``.  A flag typed on the session's command
    line does not reach them, so such a session's gremlin runs autoload their plugins.
    """
    return bool(os.environ.get(_DISABLE_PLUGIN_AUTOLOAD_ENV_VAR)) or (
        _DISABLE_PLUGIN_AUTOLOAD_FLAG in _arguments_gremlin_runs_inherit(config)
    )


def _plugin_names_loaded_by(tokens: Sequence[str]) -> set[str]:
    """Return the names ``-p <name>`` and ``-p<name>`` in ``tokens`` load (``-p no:<name>`` blocks)."""
    names = {value for flag, value in pairwise(tokens) if flag == '-p'}
    names |= {argument.removeprefix('-p') for argument in tokens if argument.startswith('-p') and argument != '-p'}
    return {name.strip() for name in names if not name.startswith('no:')}


def _command_line_loads_module(config: pytest.Config) -> bool:
    """Return whether the session's own command line names pytest-rerunfailures by module name."""
    arguments = expand_argument_files(list(config.invocation_params.args), base_dir=config.invocation_params.dir)
    return _RERUNFAILURES_MODULE_NAME in _plugin_names_loaded_by(arguments)


def _plugins_declared_by(module: object) -> set[str]:
    """Return the names a module lists in its ``pytest_plugins``, read the way pytest reads it.

    Pytest treats ``None`` (or any non-iterable) as empty and splits a string on commas.
    """
    declared = getattr(module, 'pytest_plugins', None)
    if isinstance(declared, str):
        return {name.strip() for name in declared.split(',')}
    if isinstance(declared, (list, tuple, set, frozenset)):
        return {name for name in declared if isinstance(name, str)}
    return set()


def _with_plugins_they_load(names: set[str]) -> set[str]:
    """Return ``names`` plus every plugin that those already imported modules load through ``pytest_plugins``.

    Limitation: only modules already in ``sys.modules`` are followed. A plugin that is not imported yet, or whose
    ``pytest_plugins`` is built dynamically or listed conditionally at import time, is not seen; the module is then
    not detected as loaded twice (#794).
    """
    pending = list(names)
    reached = set(names)
    while pending:
        for declared in _plugins_declared_by(sys.modules.get(pending.pop())):
            if declared not in reached:
                reached.add(declared)
                pending.append(declared)
    return reached


def _inherited_source_loads_module(config: pytest.Config) -> bool:
    """Return whether ``addopts``, ``PYTEST_ADDOPTS``, ``PYTEST_PLUGINS`` or a conftest loads the module by name.

    The load may be indirect: a plugin such as one of these names can itself list the module in its own
    ``pytest_plugins``.  Only conftests count: a plugin loaded on the command line is not inherited, whatever
    it declares.
    """
    names = _plugin_names_loaded_by(_arguments_gremlin_runs_inherit(config))
    names |= {name.strip() for name in os.environ.get('PYTEST_PLUGINS', '').split(',')}
    for name, plugin in config.pluginmanager.list_name_plugin():
        if name.endswith(_CONFTEST_FILE_NAME):
            names |= _plugins_declared_by(plugin)
    return _RERUNFAILURES_MODULE_NAME in _with_plugins_they_load(names)


def _gremlin_runs_would_load_the_module_twice(config: pytest.Config) -> bool:
    """Return whether gremlin runs would register pytest-rerunfailures under both of its names (issue #684).

    The session turned autoload off on its command line only, which gremlin runs never see, and loaded the
    plugin by module name through a source they inherit (conftest ``pytest_plugins``, ``PYTEST_PLUGINS`` or ini
    ``addopts``).  A gremlin run that autoloads would register the ``rerunfailures`` entry point and then load
    the module again as ``pytest_rerunfailures``, which pluggy rejects.  Blocking ``rerunfailures`` is no answer:
    pytest then blocks the module name too and nothing reruns.  When only the command line names the module,
    nothing is inherited that could load it twice, so gremlin runs keep autoload (and the other plugins the
    command line loaded) and reach the plugin through its entry point (issue #679 covers the rest).
    """
    return (
        bool(getattr(config.option, 'disable_plugin_autoload', False))
        and not _gremlin_runs_have_autoload_disabled(config)
        and config.pluginmanager.hasplugin(_RERUNFAILURES_MODULE_NAME)
        and not config.pluginmanager.hasplugin(_RERUNFAILURES_ENTRY_POINT_NAME)
        and (not _command_line_loads_module(config) or _inherited_source_loads_module(config))
    )


def _loader_options_for_gremlin_runs(config: pytest.Config, plugin_names: tuple[str, ...]) -> list[str]:
    """Return the ``-p`` option that makes gremlin runs load the plugin this session registered.

    Only for gremlin runs that start with autoload disabled (see :func:`_gremlin_runs_have_autoload_disabled`);
    with autoload on they load the plugin through its entry point, and a loader of another name would register
    the same module twice, which pluggy rejects.  The option repeats the name the session registered, so it is
    skipped when ``addopts``, ``PYTEST_ADDOPTS``, ``PYTEST_PLUGINS`` or a conftest loads the plugin as well:
    those reach the session too, which would have failed already had they used a different name.  The module
    is registered under exactly one of ``plugin_names``: as the entry-point name for ``-p <entry point>``, which
    pytest resolves even with autoload disabled, or as the module name for ``-p <module>``, ``pytest_plugins`` and
    ``PYTEST_PLUGINS``.  Other plugins (pytest-cov, issue #657) can share this helper with their own names.
    """
    if not _gremlin_runs_have_autoload_disabled(config):
        return []
    return _loader_options_for(config, plugin_names)


def _loader_options_for(config: pytest.Config, plugin_names: tuple[str, ...]) -> list[str]:
    """Return ``-p`` and the first of ``plugin_names`` that this session registered, or nothing."""
    registered_name = next((name for name in plugin_names if config.pluginmanager.hasplugin(name)), None)
    return [] if registered_name is None else ['-p', registered_name]


# The entry-point name (``-p pytest_cov``, autoload) or the module name (``-p pytest_cov.plugin``, ``pytest_plugins``).
# The module name goes first: bare ``pytest_cov`` can also be the hookless package that ``PYTEST_PLUGINS`` registers.
_PYTEST_COV_PLUGIN_NAMES: tuple[str, ...] = ('pytest_cov.plugin', 'pytest_cov')
_PYTEST_COV_ENTRY_POINT_NAMES: tuple[str, ...] = _PYTEST_COV_PLUGIN_NAMES[1:]
_PYTEST_COV_BLOCKS = frozenset({'no:pytest_cov', 'no:cov'})
_NO_COV_OPTION = '--no-cov'


def _gremlin_runs_inherit_a_pytest_cov_block(config: pytest.Config) -> bool:
    """Return whether ``addopts`` or ``PYTEST_ADDOPTS`` hold ``-p no:pytest_cov`` (or ``-p no:cov``, ``-pno:...``)."""
    tokens = _arguments_gremlin_runs_inherit(config)
    blocked = {value for flag, value in pairwise(tokens) if flag == '-p'}
    blocked |= {argument.removeprefix('-p') for argument in tokens if argument.startswith('-p')}
    return not _PYTEST_COV_BLOCKS.isdisjoint(name.strip() for name in blocked)


def _pytest_cov_options_for(config: pytest.Config, rerun_options: Sequence[str]) -> list[str]:
    """Return the pytest-cov options for gremlin runs: ``--no-cov``, and a loader when they need one (issue #654).

    ``--no-cov`` exists only where pytest-cov is registered, so it is forwarded only when this session has the option
    (``config.option.no_cov``), never merely because the package is importable.  Gremlin runs get a ``-p`` loader
    for the name this session registered it under, so the flag always has a plugin to parse it.  Repeating that name
    is a no-op where an inherited source loaded it as well, while a different name would register it twice.

    The loader matters in two setups:

    * Gremlin runs that start with autoload disabled (the environment, a flag in ``addopts`` or ``PYTEST_ADDOPTS``,
      or the ``--disable-plugin-autoload`` the rerun options forward, issue #684) do not register pytest-cov
      themselves.
    * Gremlin runs that autoload still do not when the inherited ``addopts`` or ``PYTEST_ADDOPTS`` hold
      ``-p no:pytest_cov`` and only the session's own command line (not passed on) loaded it again.  The later
      ``-p`` overrides the inherited block.

    With autoload on, only the entry-point name is forwarded, because the module name would register the autoloaded
    plugin a second time.  The exception is an inherited ``-p no:pytest_cov`` (or ``no:cov``): the gremlin run then
    does not autoload pytest-cov, so a session that registered only the module name gets that name forwarded too.  A
    block typed only on the session's command line is not inherited, so it changes nothing.

    If the session registered pytest-cov under a name this does not know, autoloading runs still get the bare flag,
    which they can parse where nothing blocks the plugin, and runs without autoload get nothing, which errs toward a
    missed kill.

    Args:
        config: The session's pytest config, read for the registered plugins, ``no_cov`` and the inherited
            ``addopts``.
        rerun_options: The options forwarded to gremlin runs by :func:`_rerun_options_for`, checked for
            ``--disable-plugin-autoload``.

    Returns:
        The options to append to every gremlin run command: ``[]``, ``['--no-cov']`` or
        ``['-p', <plugin name>, '--no-cov']``.
    """
    if not hasattr(config.option, 'no_cov'):
        return []
    if _gremlin_runs_have_autoload_disabled(config) or _DISABLE_PLUGIN_AUTOLOAD_FLAG in rerun_options:
        loader_options = _loader_options_for(config, _PYTEST_COV_PLUGIN_NAMES)
        return [*loader_options, _NO_COV_OPTION] if loader_options else []
    autoloaded_names = (
        _PYTEST_COV_PLUGIN_NAMES if _gremlin_runs_inherit_a_pytest_cov_block(config) else _PYTEST_COV_ENTRY_POINT_NAMES
    )
    return [*_loader_options_for(config, autoloaded_names), _NO_COV_OPTION]


_XDIST_PLUGIN_NAMES: tuple[str, ...] = ('xdist.plugin', 'xdist')
_XDIST_ENTRY_POINT_NAME = 'xdist'


_XDIST_DECISION_NAMES = frozenset({'no:xdist', *_XDIST_PLUGIN_NAMES})


def _gremlin_runs_inherit_an_xdist_block(config: pytest.Config) -> bool:
    """Return whether the last inherited ``-p`` naming xdist blocks it: ``-p no:xdist``.

    The attached spelling (``-pno:xdist``) counts too.  A later ``-p xdist`` or ``-p xdist.plugin`` lifts an
    earlier block, and ``-p no:xdist.plugin`` leaves the autoloaded ``xdist`` entry point registered, so it is ignored.
    """
    tokens = _arguments_gremlin_runs_inherit(config)
    named: list[str] = []
    for index, argument in enumerate(tokens):
        if argument == '-p' and index + 1 < len(tokens):
            named.append(tokens[index + 1].strip())
        elif argument.startswith('-p') and argument != '-p':
            named.append(argument.removeprefix('-p').strip())
    return [name for name in named if name in _XDIST_DECISION_NAMES][-1:] == ['no:xdist']


def _xdist_options_for(config: pytest.Config, rerun_options: Sequence[str]) -> tuple[list[str], bool]:
    """Return the ``-p`` loader for gremlin runs and whether they get ``-n 0`` (issue #668).

    ``-n`` exists only where pytest-xdist is registered.  With autoload on, gremlin runs register it through its
    entry point, so ``-n 0`` goes out when the session registered ``xdist`` and no loader is added (a second name
    would register the module twice).  Gremlin runs that start with autoload disabled (see
    :func:`_gremlin_runs_have_autoload_disabled`, or the flag the rerun options forward) register nothing
    themselves, so they get ``-p`` and the name the session registered it under, and ``-n 0`` goes out only then.
    Gremlin runs that autoload still do not register xdist when the inherited ``addopts`` or ``PYTEST_ADDOPTS``
    hold ``-p no:xdist`` (see :func:`_gremlin_runs_inherit_an_xdist_block`) and only the session's own command
    line, which is not passed on, loaded it again (issue #685).  They get the same loader as runs without
    autoload, and the later ``-p`` overrides the inherited block.  A block that hides xdist from the session too
    leaves nothing registered, so nothing is forwarded.
    A session whose xdist is registered under an unknown name gets neither, which errs toward a missed kill.

    Args:
        config: The session's pytest config, read for the registered plugins and the inherited ``addopts``.
        rerun_options: The options forwarded to gremlin runs by :func:`_rerun_options_for`, checked for
            ``--disable-plugin-autoload``.

    Returns:
        The loader options and whether to forward ``-n 0``.
    """
    gremlin_runs_skip_xdist = (
        _gremlin_runs_have_autoload_disabled(config)
        or _DISABLE_PLUGIN_AUTOLOAD_FLAG in rerun_options
        or _gremlin_runs_inherit_an_xdist_block(config)
    )
    if gremlin_runs_skip_xdist:
        loader_options = _loader_options_for(config, _XDIST_PLUGIN_NAMES)
        return loader_options, bool(loader_options)
    return [], config.pluginmanager.hasplugin(_XDIST_ENTRY_POINT_NAME)


def _session_was_given_config_file(config: pytest.Config) -> bool:
    """Return whether the session was started with ``-c``/``--config-file``.

    ``config.option.inifilename`` is the value of ``-c`` wherever it came from (command line,
    ``PYTEST_ADDOPTS`` or an ``@file``), because pytest parses them all into one namespace.
    """
    return bool(getattr(config.option, 'inifilename', None))


def _rerun_ini_settings_are_forwarded(config: pytest.Config) -> bool:
    """Return whether the rerun ini settings are passed to gremlin runs as ``--override-ini`` arguments.

    Only when the session was given ``-c`` but the config file is not forwarded to gremlin runs, which cannot
    happen now that :func:`_config_file_options` always names the session's file (#951, #1023): a gremlin run
    reads the rerun settings from the same file as this session, so nothing is overridden, reset or warned about.
    """
    return _session_was_given_config_file(config) and not _config_file_options(config)


_NO_CONFIG_FILE = Path(__file__).with_name('no_config.ini')


def _config_file_options(config: pytest.Config) -> list[str]:
    """Return the options that make gremlin runs and the pre-scan read the config the session read.

    That is ``-c`` with the config file the session resolved, discovered or given with ``-c`` (#951), absolute,
    so it does not depend on the child's working directory.  Left to find one on their own, child sessions would
    start from their node ids rather than from the session's arguments, and could read a nested ``pytest.ini`` the
    session never read (#1023).  A session that read no config file gives them ``no_config.ini``, which holds no
    settings.  A ``-c`` file also sets the rootdir and the ``confcutdir`` to its own directory, so both are pinned
    to the session's: a child cut off at a nested config file's directory would not load a ``conftest.py`` above it.

    A session given ``-c`` always has a resolved file, because pytest stops when it is missing.  The empty result
    for one without it keeps the ``--override-ini`` fallback of :func:`_rerun_ini_settings_are_forwarded` (#958)
    as it was, until that fallback is removed.
    """
    if _session_was_given_config_file(config) and config.inipath is None:
        return []
    config_file = config.inipath or _NO_CONFIG_FILE
    return [
        '-c',
        config_file.as_posix(),
        f'--rootdir={config.rootpath.as_posix()}',
        f'--confcutdir={_session_confcutdir(config).as_posix()}',
        *_path_ini_overrides(config),
    ]


_PATH_INI_TYPES = frozenset({'paths', 'pathlist'})


def _path_ini_overrides(config: pytest.Config) -> list[str]:
    """Return ``-o`` pairs carrying the session's resolved path-type ini values, for a session with no config file.

    Pytest resolves a relative path setting (``pythonpath``, or any path setting a plugin registers) against the
    directory of the config file, or against the working directory when there is none.  Gremlin runs are given
    ``no_config.ini`` in that case, so ``PYTEST_ADDOPTS='-o pythonpath=src'`` would resolve ``src`` inside the
    installed package and no gremlin run could import the project (#1037).  The session's absolute values do not
    depend on where they are resolved.  With a config file the session and the gremlin run resolve against the same
    directory, so nothing is forwarded.  The settings are found by their registered type rather than by name, so a
    plugin's path setting is covered too.  A setting is forwarded exactly when its value differs from its
    registered default, so a session that emptied a setting with a default forwards it empty.  The registry
    of ini types is pytest's private ``_parser._inidict`` (``getini`` has no public way to ask a key's
    type); where a pytest does not have it, nothing is forwarded, as before.
    """
    inidict = getattr(getattr(config, '_parser', None), '_inidict', None)
    if config.inipath is not None or not isinstance(inidict, dict):
        return []
    overrides: list[str] = []
    for key, (_help, ini_type, default) in sorted(inidict.items()):
        if ini_type not in _PATH_INI_TYPES:
            continue
        value = config.getini(key)
        if value == default:
            continue
        paths = [str(path) for path in value]
        overrides.extend(['-o', f'{key}={shlex.join(paths)}'])
    return overrides


def _session_confcutdir(config: pytest.Config) -> Path:
    """Return the session's ``confcutdir`` as an absolute path; pytest resolves a relative one from where it started."""
    confcutdir = config.known_args_namespace.confcutdir
    if not isinstance(confcutdir, str):
        return config.rootpath
    return config.invocation_params.dir / confcutdir


_DOCTEST_FLAG = '--doctest-modules'
_DOCTEST_GLOB = '--doctest-glob'


def _doctest_options_in(args: Sequence[str]) -> list[str]:
    """Return the doctest collection options in ``args``, which decide whether a doctest node id exists (#594)."""
    options: list[str] = []
    tokens = iter(args)
    for token in tokens:
        if token == _DOCTEST_FLAG or token.startswith(f'{_DOCTEST_GLOB}='):
            options.append(token)
        elif token == _DOCTEST_GLOB:
            glob = next(tokens, None)
            if glob is not None:
                options.extend([token, glob])
    return options


def _doctest_ini_overrides(config: pytest.Config) -> list[str]:
    """Return ``-o`` argument pairs carrying the session's resolved doctest ini values (#594).

    They go on the gremlin command line as top-level arguments, never inside the ``-o addopts=<...>`` value:
    before pytest 9.1 a ``-o`` nested in an addopts value set by ``-o`` is ignored (#719).

    Gremlin runs re-read the project config, so a value set by ``-o`` or ``-c`` would be lost and a doctest that
    needs it (``NORMALIZE_WHITESPACE``) would fail in every run, fabricating a kill for every gremlin it covers.
    Resolving through ``getini`` covers ``-o``, ``-c`` and the project file alike.  The resolved value is always
    forwarded, even an empty one, because a bare gremlin run would otherwise fall back to pytest's default
    (``ELLIPSIS``).  The same values key the cache, since they decide whether a doctest passes.
    """
    overrides: list[str] = []
    for key in ('doctest_optionflags', 'doctest_encoding'):
        try:
            value = config.getini(key)
        except ValueError:
            continue
        text = ' '.join(value) if isinstance(value, list) else str(value)
        overrides.extend(['-o', f'{key}={text}'])
    return overrides


def _addopts_for_gremlin_runs(config: pytest.Config) -> str:
    """Return the ``addopts`` for gremlin runs: the project's, minus pytest-cov, plus the session's doctest options.

    A doctest node id such as ``sample.py::sample.classify`` only resolves where doctests are collected, and
    ``--doctest-modules`` typed on the command line is otherwise lost, because gremlin runs replace ``addopts``.
    The doctest ini values are not here: they travel as top-level ``-o`` arguments (see :func:`_doctest_ini_overrides`).
    Options inside an ``@argfile`` are not expanded.
    """
    project_addopts = _addopts_without_cov(config.getini('addopts'))
    doctest_options = ' '.join(shlex.quote(option) for option in _doctest_options_in(config.invocation_params.args))
    return ' '.join(part for part in (project_addopts, doctest_options) if part)


def _command_line_rerun_options(config: pytest.Config) -> list[str]:
    """Return the rerun options in the session's invocation arguments, ``@file`` arguments expanded."""
    return rerun_options_in(config.invocation_params.args, base_dir=config.invocation_params.dir)


def _rerun_options_for(config: pytest.Config) -> list[str]:
    """Return the rerun settings of ``config`` for gremlin runs, or none if pytest-rerunfailures is not active.

    That is the rerun options typed on the command line.  The rerun ini settings are never forwarded as
    ``--override-ini``: the gremlin runs are given the session's config file with ``-c``, or a file without
    settings when the session read none (see :func:`_config_file_options`, issues #951 and #1023), so they read
    the settings from it as the baseline did (forwarding its values would only risk pytest altering them, issue
    #658).  Nothing is reset to empty either, because a reset would discard a setting that file holds.  A key whose
    parsed option is set, from the command line, ``addopts`` or ``PYTEST_ADDOPTS``, is likewise left to the gremlin
    runs, which get those options themselves, and pytest-rerunfailures reads an option before its ini key.
    Settings are only forwarded when the plugin is loaded in this session, so a project without it
    never receives a flag its gremlin runs would reject as unrecognized (exit code 4).
    A session without the plugin loaded forwards a block (``-p no:rerunfailures``), so gremlin runs, which do not
    get the session's own ``-p no:rerunfailures`` or ``--disable-plugin-autoload``, do not autoload it and rerun
    with ini settings the session's budget never assumed (issue #670).  Blocking a plugin that is not installed
    is harmless.  A plugin that is loaded wins: ``-p no:pytest_rerunfailures`` blocks only the module name, the
    entry-point plugin loads anyway, and the session's budget assumes reruns.
    A session that loaded the plugin forwards a loader (``-p`` and the name it registered) first when gremlin
    runs start with autoload disabled, by the environment or by a flag in ``addopts`` or ``PYTEST_ADDOPTS``
    (see :func:`_loader_options_for_gremlin_runs`): without it they would not load a plugin the session got from its
    command line, and would not rerun while the budget assumes they do (issue #679).
    When the session disabled autoload on its command line only and registered the plugin under its module name,
    gremlin runs get ``--disable-plugin-autoload`` and the module loader instead, so an inherited module-name
    load registers it once (issue #684).
    """
    if not _rerunfailures_is_loaded(config):
        return list(_BLOCK_RERUNFAILURES_OPTION)
    loader_options = _loader_options_for_gremlin_runs(config, _RERUNFAILURES_PLUGIN_NAMES)
    if _gremlin_runs_would_load_the_module_twice(config):
        loader_options = [_DISABLE_PLUGIN_AUTOLOAD_FLAG, '-p', _RERUNFAILURES_MODULE_NAME]
    return [*loader_options, *_rerun_settings_for(config)]


def _rerun_settings_for(config: pytest.Config) -> list[str]:
    """Return the rerun options and ini settings of a session that loaded pytest-rerunfailures."""
    command_line_options = _command_line_rerun_options(config)
    if not _rerun_ini_settings_are_forwarded(config):
        return command_line_options
    ini_resolution = _rerun_ini_resolution_for(config)
    return [*ini_resolution.overrides, *ini_resolution.resets, *command_line_options]


def _rerun_ini_resolution_for(config: pytest.Config) -> RerunIniResolution:
    """Return the rerun ini overrides, resets and unforwardable keys gremlin runs get under ``-c``."""
    return resolve_rerun_ini(
        config.getini,
        overridden_by=_command_line_rerun_options(config),
        option_keys_set=rerun_keys_set_in(config.option),
    )


def _gremlin_run_rerun_budget(config: pytest.Config) -> RerunBudget:
    """Return the ``(reruns, reruns_delay)`` gremlin runs may use, or no reruns without pytest-rerunfailures.

    The incremental cache keys verdicts on it (issue #671): the scaled timeout alone cannot tell
    ``--gremlin-mutant-timeout 60`` from ``--gremlin-mutant-timeout 30 --reruns 1``.
    """
    if not _rerunfailures_is_loaded(config):
        return NO_RERUNS
    return session_rerun_budget(config.option, config.getini)


def _gremlin_run_rerun_backoff_factor(config: pytest.Config) -> float:
    """Return the delay backoff factor gremlin runs may use, or 1.0 without pytest-rerunfailures."""
    if not _rerunfailures_is_loaded(config):
        return 1.0
    return session_rerun_backoff_factor(config.option, config.getini)


def _gremlin_run_rerun_cache_settings(config: pytest.Config) -> str:
    """Return the settings beyond rerun count and delay that the cache keys verdicts on.

    Rerun settings count only with pytest-rerunfailures loaded: otherwise nothing reruns, and a stale ``only_rerun``
    ini key must not split the cache (#677).  The doctest ini settings are always part of it (#594).
    """
    doctest_settings = ' '.join(shlex.quote(token) for token in _doctest_ini_overrides(config))
    if not _rerunfailures_is_loaded(config):
        return doctest_settings
    read_ini: Callable[[str], object] = config.getini
    if _rerun_ini_settings_are_forwarded(config):
        read_ini = rerun_ini_as_gremlin_runs_read(read_ini, _rerun_ini_resolution_for(config).resets)
    return f'{rerun_cache_settings(config.option, read_ini)} {doctest_settings}'.strip()


def _prescan_timeout(gremlin_session: GremlinSession) -> int:
    """Return the pre-scan limit, paying the rerun delay once for each test the baseline had to rerun (issue #673).

    The pre-scan runs the whole suite, so every flaky test waits out the delays, not just one.  The baseline
    already ran the suite, so its rerun count is the best estimate there is; a timeout here only turns
    coverage-guided selection off.
    """
    attempt_timeout = gremlin_session.coverage_attempt_timeout
    if attempt_timeout is None:
        return gremlin_session.coverage_timeout
    reruns, reruns_delay = gremlin_session.rerun_budget
    return scaled_mutant_timeout(
        attempt_timeout,
        reruns=reruns,
        reruns_delay=reruns_delay,
        reruns_delay_backoff_factor=gremlin_session.rerun_backoff_factor,
        delayed_tests=len(gremlin_session.baseline_rerun_test_ids),
    )


def _rerun_scaled_timeout(config: pytest.Config, per_run_timeout: int, *, label: str) -> int:
    """Return ``per_run_timeout`` widened to the rerun budget of the session (issues #655, #672, #673).

    The mutant runs and the coverage pre-scan both inherit the session's pytest-rerunfailures settings, so a
    killed mutant's test (or a flaky test in the pre-scan) is rerun and, with ``--reruns-delay`` (scaled by
    ``--reruns-delay-backoff-factor``), waits between attempts.
    Without scaling, that alone would outlast the timeout and the kill would be reported as a timeout or
    error.  The configured timeout is the budget of one attempt; see
    :func:`~pytest_gremlins.rerun_options.scaled_mutant_timeout`.  Nothing is scaled when
    pytest-rerunfailures is not loaded.
    """
    if not _rerunfailures_is_loaded(config):
        return per_run_timeout
    reruns, reruns_delay = session_rerun_budget(config.option, config.getini)
    backoff_factor = session_rerun_backoff_factor(config.option, config.getini)
    scaled_timeout = scaled_mutant_timeout(
        per_run_timeout, reruns=reruns, reruns_delay=reruns_delay, reruns_delay_backoff_factor=backoff_factor
    )
    logger.debug(
        '%s timeout scaled for pytest-rerunfailures: %ds per attempt, reruns=%d, reruns_delay=%.1fs, '
        'backoff_factor=%s -> %ds',
        label,
        per_run_timeout,
        reruns,
        reruns_delay,
        backoff_factor,
        scaled_timeout,
    )
    return scaled_timeout


def _rerun_ini_warnings_for(config: pytest.Config) -> list[str]:
    """Return one warning per rerun ini setting that ``-c`` holds and gremlin runs cannot be given."""
    if not _rerunfailures_is_loaded(config) or not _rerun_ini_settings_are_forwarded(config):
        return []
    return [unforwarded_rerun_key_warning(key) for key in _rerun_ini_resolution_for(config).unforwardable_keys]


def _rerunfailures_is_loaded(config: pytest.Config) -> bool:
    """Return whether pytest-rerunfailures is registered in this session under either of its plugin names."""
    return any(config.pluginmanager.hasplugin(name) for name in _RERUNFAILURES_PLUGIN_NAMES)


def _addopts_without_cov(raw_addopts: list[str]) -> str:
    """Return the project's pytest ``addopts`` with pytest-cov options removed.

    gremlins must neutralize pytest-cov in the subprocess runs it spawns: ``--cov``
    hijacks the coverage pre-scan and corrupts mutation detection (issue #113). The
    original remedy, ``-o addopts=``, cleared *every* addopt, so options the project
    relies on for test collection — most notably ``--import-mode=importlib`` — were
    silently dropped too, disabling coverage-guided selection (issue #424).

    Only the ``--cov*`` / ``--no-cov*`` option family is stripped. A cov option written
    with a space-separated value (``--cov-report term``, ``--cov-precision 2``) has its
    value token dropped as well: required-value options (everything except ``--cov``
    itself and the known value-less switches in ``_COV_FLAG_ONLY_OPTS``) consume their
    following token unconditionally, even one that starts with ``-``
    (``--cov-fail-under -1``); ``--cov``'s optional value is only dropped when the
    following token doesn't itself look like an option. Inline forms
    (``--cov-report=term``) are self-contained. The result is a single string suitable
    for ``-o addopts=<...>``.

    Two rare cases are left as-is (both were also dropped by the previous blanket
    ``-o addopts=``, so this is strictly an improvement on the common case): a ``--cov``
    smuggled inside a pytest ``@argfile`` response token is not introspected, and bare
    positional addopts are preserved verbatim (they may broaden the inner collection).
    """
    kept: list[str] = []
    index = 0
    count = len(raw_addopts)
    while index < count:
        token = raw_addopts[index]
        index += 1
        if _is_cov_addopt(token):
            has_no_inline_value = '=' not in token
            is_value_taking = token not in _COV_FLAG_ONLY_OPTS
            has_next_token = index < count
            if has_no_inline_value and is_value_taking and has_next_token:
                next_looks_like_option = raw_addopts[index].startswith('-')
                if token not in _COV_OPTIONAL_VALUE_OPTS or not next_looks_like_option:
                    index += 1
            continue
        kept.append(token)
    return ' '.join(shlex.quote(token) for token in kept)


# A non-editable install imports pytest_gremlins before pytest can mark it for assertion rewriting, and pytest 9.2
# applies ini ``filterwarnings = error`` to that config-time warning. ``-W`` on the command line escapes the message
# and matches it at the start, so this ignores only the warning for this module and nothing for the user's modules.
ASSERT_REWRITE_WARNING_FILTER = (
    'ignore:Module already imported so cannot be rewritten; pytest_gremlins:pytest.PytestAssertRewriteWarning'
)

# sysmon (the default core on Python 3.14+) silently drops contexts set through
# Coverage.switch_context, crediting each line only to the first test that ran it.
# ctrace supports them; the rc route degrades to pytrace if CTracer is unavailable.
_COVERAGE_CORE_RC_LINE = 'core = ctrace'
_PRESCAN_OVERRIDING_ENV_VARS = frozenset({'COVERAGE_CORE', 'COVERAGE_FILE'})


def _prescan_env() -> dict[str, str]:
    """Return the environment for the pre-scan subprocess.

    ``COVERAGE_CORE`` overrides the rc file (a user-set sysmon would drop contexts) and
    ``COVERAGE_FILE`` redirects the data file away from ``rootdir/.coverage``, which is read
    afterwards, so both are removed.  pytest appends ``PYTEST_ADDOPTS`` to every invocation,
    so ``-n 2`` there would distribute the pre-scan just like ``-n 2`` in ``addopts``
    (issue #502), and a gremlins option there is unrecognized under ``-p no:gremlins``.
    Both are stripped from it, as are ``--cov*`` options, which would make pytest-cov fight the pre-scan's
    own collection (issue #669).  The variable is dropped if empty.
    """
    return env_with_stripped_addopts(
        {key: value for key, value in os.environ.items() if key not in _PRESCAN_OVERRIDING_ENV_VARS},
        lambda addopts: _addopts_without_cov(shlex.split(addopts_without_gremlins(addopts_without_xdist(addopts)))),
    )


def _launch_prescan(command: list[str], node_ids: list[str], rootdir: Path, timeout: int) -> None:
    """Run the pre-scan ``command`` on ``node_ids``, handed over in a file so the command line stays short (#485).

    Windows refuses a command line over 32,767 characters, which a large suite's node ids alone can exceed.
    The file lives in a temporary directory that is removed when the pre-scan ends, however it ends.

    Raises:
        CoveragePrescanTimeoutError: If the pre-scan exceeds ``timeout`` seconds.
        CoveragePrescanLaunchError: If the operating system cannot start the pre-scan.
    """
    try:
        with tempfile.TemporaryDirectory(prefix='pytest_gremlins_prescan_', ignore_cleanup_errors=True) as node_ids_dir:
            process_tree.run_bounded(
                command_with_node_ids_file(command, node_ids, Path(node_ids_dir)),
                cwd=str(rootdir),
                env=_prescan_env(),
                timeout=timeout,
            )
    except subprocess.TimeoutExpired as expired:
        raise CoveragePrescanTimeoutError(timeout) from expired
    except OSError as launch_error:
        raise CoveragePrescanLaunchError(launch_error) from launch_error


def _session_basetemp(config: pytest.Config) -> Path | None:
    """The session's ``--basetemp`` as an absolute path, resolved against the invocation directory as pytest does."""
    given = getattr(config.option, 'basetemp', None)
    if not given:
        return None
    return Path(os.path.abspath(str(given)))  # noqa: PTH100


def _launch_sharded_prescan(
    command: list[str], node_ids: list[str], rootdir: Path, timeout: int, workers: int, *, basetemp: Path | None
) -> bool:
    """Run the pre-scan ``command`` sharded over ``workers`` processes, combining their coverage into ``.coverage``.

    Returns:
        ``False`` when a shard failed, so no coverage was written; ``True`` otherwise.

    Raises:
        CoveragePrescanTimeoutError: If the shards exceed ``timeout`` seconds together.
        CoveragePrescanLaunchError: If the operating system cannot start a shard.
    """
    try:
        return run_sharded_prescan(
            command,
            node_ids,
            worker_count=workers,
            cwd=rootdir,
            timeout=timeout,
            env=_prescan_env(),
            combined=rootdir / '.coverage',
            user_basetemp=basetemp,
        )
    except subprocess.TimeoutExpired as expired:
        raise CoveragePrescanTimeoutError(timeout) from expired
    except OSError as launch_error:
        raise CoveragePrescanLaunchError(launch_error) from launch_error


def _run_tests_with_coverage(
    test_node_ids: list[str],
    rootdir: Path,
    *,
    name_to_node_ids: dict[str, list[str]] | None = None,
    coverage_include: list[str] | None = None,
    preserved_addopts: str = '',
    doctest_ini_overrides: Sequence[str] = (),
    config_file_options: Sequence[str] = (),
    rerun_options: Sequence[str] = (),
    xdist_loader_options: Sequence[str] = (),
    timeout: int = DEFAULT_COVERAGE_TIMEOUT_SECONDS,
    prescan_workers: int = DEFAULT_PRESCAN_WORKERS,
    session_basetemp: Path | None = None,
    record_dir: Path | None = None,
) -> dict[str, dict[str, list[int]]]:
    """Run all tests with coverage collection using dynamic contexts.

    Uses coverage.py's dynamic_context feature to track which lines are
    covered by which test. This is much faster than running each test
    separately.

    Args:
        test_node_ids: List of pytest node IDs to run.
        rootdir: Root directory of the project.
        name_to_node_ids: Reverse index mapping bare function names to full
            node IDs.  When coverage.py records a bare name (old-format
            ``dynamic_context=test_function``), the map is used to expand it
            to every matching full node ID so downstream lookups succeed.
        coverage_include: Optional list of file paths to scope coverage
            tracing to.  When non-empty and contains no glob-special characters
            (``*?[]``), the generated coveragerc uses an ``include =`` list of
            these paths instead of ``source = .``, so coverage.py only traces
            the gremlin source files rather than the entire tree. If any path
            contains a glob-special character, falls back to ``source = .``
            (since coverage.py interprets ``include`` entries as fnmatch globs).
            Downstream post-processing discards non-gremlin coverage, so narrowing
            scope avoids wasted tracing and SQLite I/O without changing the result.
        preserved_addopts: The project's ``addopts`` with pytest-cov flags stripped
            (see :func:`_addopts_without_cov`), passed through as ``-o addopts=<...>``
            so collection-affecting options such as ``--import-mode=importlib`` survive
            into the subprocess. Defaults to ``''`` (clear all addopts). pytest-xdist
            options (``-n``, ``--dist``, ...) are stripped by
            :func:`~pytest_gremlins.xdist_options.addopts_without_xdist` (as is ``PYTEST_ADDOPTS``, see
            :func:`_prescan_env`), because coverage.py does not trace xdist workers
            and the pre-scan would otherwise record nothing (issue #502).  The xdist
            plugin itself stays loaded: without ``-n`` it runs in-process, so its
            fixtures and hooks still work.
        doctest_ini_overrides: The session's resolved doctest ini values as ``-o key=value`` argument pairs
            (see :func:`_doctest_ini_overrides`), kept outside ``addopts`` because pytest before 9.1 ignores a
            ``-o`` nested in an ``addopts`` value (issue #719).
        config_file_options: ``-c`` with the session's config file, and its rootdir and ``confcutdir`` (see
            :func:`_config_file_options`), so the pre-scan reads the config the session read (#951, #1023).
        rerun_options: pytest-rerunfailures options from the command line (see
            :func:`~pytest_gremlins.rerun_options.rerun_options_in`), appended so a test that flakes
            before reaching the code under test is rerun, as in the baseline, and still lands in the
            coverage map.
        xdist_loader_options: The ``-p`` loader gremlin runs get (see :func:`_xdist_options_for`), so a test that
            uses an xdist fixture such as ``worker_id`` still runs, and is recorded, in the pre-scan (issue #927).
            Empty for sessions whose pre-scan already has xdist, which keeps their arguments unchanged.
        timeout: Seconds the pre-scan subprocess may run (default 120).
        prescan_workers: Serial processes to shard the pre-scan over (default 1, a single process). Their coverage
            is combined; if any shard fails the result is empty, never a partial map (issue #527).
        session_basetemp: The session's absolute ``--basetemp``, if any. A sharded pre-scan runs shard ``i`` in
            ``<session_basetemp>/<i>``, so a shard's ``tmp_path`` is as short as the serial pre-scan's.
        record_dir: A directory where each pre-scan process records the project modules it loaded (#1302).

    Returns:
        Dict mapping test names to their coverage data (file path -> lines).

    Raises:
        CoveragePrescanTimeoutError: If the pre-scan exceeds ``timeout`` seconds.
        CoveragePrescanLaunchError: If the operating system cannot start the pre-scan.
    """
    coverage_db_path = rootdir / '.coverage'
    coverage_db_path.unlink(missing_ok=True)

    coveragerc_path = rootdir / '.coveragerc.gremlins'
    # coverage.py's include directive interprets paths as glob patterns.
    # Paths with literal glob-special characters (*?[]) cannot be safely
    # escaped for coverage.py's tokenizer. When any glob-special char is
    # present, fall back to source = . and rely on post-processing filtering
    # (lines ~1698-1716) to discard non-gremlin coverage.
    has_glob_special_chars = any(ch in p for p in (coverage_include or []) for ch in '*?[]')
    if coverage_include is not None and coverage_include and not has_glob_special_chars:
        include_lines = '\n'.join(f'    {path}' for path in coverage_include)
        coveragerc_content = f'[run]\n{_COVERAGE_CORE_RC_LINE}\ninclude =\n{include_lines}\n'
    else:
        coveragerc_content = f'[run]\n{_COVERAGE_CORE_RC_LINE}\nsource = .\n'
    coveragerc_path.write_text(coveragerc_content, encoding='utf-8')

    cmd = [
        sys.executable,
        '-m',
        'coverage',
        'run',
        f'--rcfile={coveragerc_path}',
        '-m',
        'pytest_gremlins.coverage.prescan_main',
        f'--rootdir={rootdir}',
        '-p',
        'pytest_gremlins.coverage.subprocess_bootstrap',
        '-p',
        'no:gremlins',
        '-W',
        ASSERT_REWRITE_WARNING_FILTER,
        '-o',
        f'addopts={addopts_without_gremlins(addopts_without_xdist(preserved_addopts))}',
        *doctest_ini_overrides,
        *config_file_options,
        '--tb=no',
        '-q',
        *rerun_options,
        *xdist_loader_options,
        *([f'{RECORD_DIR_OPTION}={record_dir}'] if record_dir is not None else []),
    ]

    try:
        if prescan_workers > DEFAULT_PRESCAN_WORKERS:
            data_written = _launch_sharded_prescan(
                cmd, test_node_ids, rootdir, timeout, prescan_workers, basetemp=session_basetemp
            )
        else:
            _launch_prescan(cmd, test_node_ids, rootdir, timeout)
            data_written = True
    finally:
        coveragerc_path.unlink(missing_ok=True)
    if not data_written:
        return {}

    coverage_by_test: dict[str, dict[str, list[int]]] = {}

    try:
        if not coverage_db_path.exists():  # pragma: no cover
            return {}

        conn = sqlite3.connect(str(coverage_db_path))
        cursor = conn.cursor()

        cursor.execute('SELECT id, context FROM context WHERE context != ""')
        contexts = {row[0]: row[1] for row in cursor.fetchall()}

        cursor.execute('SELECT id, path FROM file')
        files = {row[0]: row[1] for row in cursor.fetchall()}

        cursor.execute('SELECT file_id, context_id, numbits FROM line_bits')
        _populate_coverage_from_line_bits(
            cursor.fetchall(),
            contexts,
            files,
            name_to_node_ids,
            coverage_by_test,
        )

        conn.close()

    except (sqlite3.Error, OSError) as exc:  # pragma: no cover
        logger.warning('Failed to read coverage data: %s', exc, extra=TERMINAL_NOTICE)
    finally:
        try:
            coverage_db_path.unlink(missing_ok=True)
        except OSError as exc:  # pragma: no cover
            logger.debug('Failed to clean up coverage files: %s', exc)

    return coverage_by_test


def _decode_numbits(numbits: bytes) -> list[int]:
    """Decode coverage.py's numbits format to a list of line numbers.

    The numbits format is a byte array where each bit represents a line number.
    Bit N being set means line N is covered.

    Args:
        numbits: The compressed line number data from coverage.py.

    Returns:
        List of line numbers that were covered.
    """
    return [
        byte_idx * 8 + bit_idx
        for byte_idx, byte_val in enumerate(numbits)
        for bit_idx in range(8)
        if byte_val & (1 << bit_idx)
    ]


def _collect_batch_results(
    batches: Iterable[list[WorkerResult]],
    gremlin_by_id: Mapping[str, Gremlin],
    gremlin_tests: Mapping[str, list[str]],
    gremlin_session: GremlinSession,
) -> tuple[list[GremlinResult], set[str]]:
    """Take each batch as it returns, caching final verdicts at once (#979); return all results and the ids cached.

    Uses the same flusher and finalness rule as :func:`_collect_pooled_results`, so a killed batch run keeps
    the batches that finished. The flush also runs when anything, including ``KeyboardInterrupt``, propagates.
    """
    unconfirmed: list[GremlinResult] = []
    early_cached_ids: set[str] = set()
    flusher = _cache_flusher_for(gremlin_session)
    try:
        for batch_results in batches:
            for worker_result in batch_results:
                gremlin_id = worker_result.gremlin_id
                if gremlin_id not in gremlin_by_id:
                    continue

                gremlin = gremlin_by_id[gremlin_id]
                selected_tests = gremlin_tests[gremlin_id]
                unconfirmed.append(_result_from_worker(gremlin, worker_result, selected_tests))
                if _cache_final_worker_result(gremlin, worker_result, selected_tests, gremlin_session):
                    early_cached_ids.add(gremlin_id)
                    flusher.note_result()
            flusher.flush_if_due()
    finally:
        # A generator left suspended by an interrupt would close its pool only on garbage collection (#1092).
        try:
            _close_if_closable(batches)
        finally:
            flusher.flush()
    return unconfirmed, early_cached_ids


def _close_if_closable(source: object) -> None:
    """Close ``source`` now when it is a generator or anything else with ``close``; lists are left alone."""
    close = getattr(source, 'close', None)
    if callable(close):
        close()


def _run_batch_mutation_testing(  # pragma: no cover
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Run mutation testing by grouping gremlins into batches handed to workers.

    Batching groups gremlins into worker tasks. It does not reduce subprocesses:
    each gremlin in a batch still gets its own bootstrap subprocess.

    Args:
        session: The pytest session.
        gremlin_session: The current gremlin session.

    Returns:
        List of results for each gremlin.
    """
    rootdir = _get_rootdir(session.config)
    base_test_command = _build_test_command(
        gremlin_session.instrumented_dir,
        gremlin_session.preserved_addopts,
        xdist_loaded=gremlin_session.xdist_loaded,
        xdist_loader_options=gremlin_session.xdist_loader_options,
        doctest_ini_overrides=gremlin_session.doctest_ini_overrides,
        config_file_options=gremlin_session.config_file_options,
        rerun_options=gremlin_session.rerun_options,
        pytest_cov_options=gremlin_session.pytest_cov_options,
    )
    gremlins = gremlin_session.gremlins

    # Build gremlin -> test mapping for filtering (prioritized order)
    gremlin_tests: dict[str, list[str]] = {}
    for gremlin in gremlins:
        selected_tests = _select_tests_for_gremlin_prioritized(gremlin, gremlin_session)
        gremlin_tests[gremlin.gremlin_id] = selected_tests

    cached_results, uncached_gremlins = _split_gremlins_needing_a_run(gremlins, gremlin_tests, gremlin_session)

    batch_groups = _batch_groups(uncached_gremlins, gremlin_tests, gremlin_session)
    return [
        *cached_results,
        *_run_batch_groups(batch_groups, gremlin_tests, base_test_command, rootdir, gremlin_session),
    ]


def _batch_groups(
    gremlins: list[Gremlin], gremlin_tests: dict[str, list[str]], gremlin_session: GremlinSession
) -> list[list[Gremlin]]:
    """Split the gremlins to batch into groups that can share one test command.

    Coverage-guided gremlins share one group, run against the union of their selections. A gremlin whose tests an API
    plan named shares a group only with gremlins given the same tests in the same order, so it is judged against
    exactly its own selection. A command-line run has no named selections and keeps a single group.
    """
    coverage_guided = [gremlin for gremlin in gremlins if gremlin.gremlin_id not in gremlin_session.explicit_selections]
    by_named_selection: dict[tuple[str, ...], list[Gremlin]] = {}
    for gremlin in gremlins:
        if gremlin.gremlin_id in gremlin_session.explicit_selections:
            by_named_selection.setdefault(tuple(gremlin_tests[gremlin.gremlin_id]), []).append(gremlin)
    groups = [coverage_guided] if coverage_guided else []
    return groups + list(by_named_selection.values())


@dataclass(frozen=True)
class _BatchCommand:
    """One batch group with the test command its batches run and the node ids that command selects."""

    gremlins: list[Gremlin]
    test_command: list[str]
    node_ids: list[str]


def _union_of_selections(group: list[Gremlin], gremlin_tests: Mapping[str, list[str]]) -> list[str]:
    """Return every test selected for a gremlin of ``group`` once, in first-seen order (the prioritized order)."""
    return list(dict.fromkeys(test for gremlin in group for test in gremlin_tests[gremlin.gremlin_id]))


def _batch_commands(
    groups: list[list[Gremlin]],
    gremlin_tests: Mapping[str, list[str]],
    base_test_command: list[str],
    gremlin_session: GremlinSession,
) -> tuple[list[_BatchCommand], list[GremlinResult]]:
    """Build each group's test command from the union of its selections.

    Returns:
        The commands of the groups that can run, and an ERROR result for every gremlin of a group whose
        node-ids file could not be written.
    """
    commands: list[_BatchCommand] = []
    launch_failures: list[GremlinResult] = []
    for group in groups:
        union = _union_of_selections(group, gremlin_tests)
        try:
            test_command = _build_filtered_test_command(base_test_command, union, gremlin_session)
        except OSError as write_error:
            logger.warning('Cannot launch the gremlin batch: %s', write_error)
            launch_failures.extend(
                _launch_failure_result(gremlin, write_error, gremlin_tests[gremlin.gremlin_id]) for gremlin in group
            )
            continue
        commands.append(_BatchCommand(group, test_command, _node_ids_for_tests(union, gremlin_session)))
    return commands, launch_failures


def _batch_start_line(groups: list[list[Gremlin]], batch_size: int) -> str:
    """Return the line that opens a batch run; batches never span groups, so each group is counted on its own."""
    gremlin_count = sum(len(group) for group in groups)
    batch_count = sum(math.ceil(len(group) / batch_size) for group in groups)
    return (
        f'\npytest-gremlins: Starting batch execution ({gremlin_count} gremlins, {batch_count} batches of {batch_size})'
    )


def _confirm_batch_results(
    unconfirmed: list[GremlinResult],
    early_cached_ids: set[str],
    commands: list[_BatchCommand],
    gremlin_session: GremlinSession,
    rootdir: Path,
) -> list[GremlinResult]:
    """Confirm and cache each batch result against the command and node ids of its own group."""
    command_of = {gremlin.gremlin_id: command for command in commands for gremlin in command.gremlins}
    _prefill_collection_kill_confirmations(
        [(result, command_of[result.gremlin.gremlin_id].node_ids) for result in unconfirmed], gremlin_session, rootdir
    )
    results: list[GremlinResult] = []
    for unconfirmed_result in unconfirmed:
        gremlin = unconfirmed_result.gremlin
        command = command_of[gremlin.gremlin_id]
        gremlin_result = _confirm_pooled_result(
            unconfirmed_result, command.test_command, command.node_ids, gremlin_session, rootdir
        )
        results.append(gremlin_result)
        if gremlin.gremlin_id not in early_cached_ids:
            _cache_gremlin_result(gremlin, unconfirmed_result.selected_tests, gremlin_result, gremlin_session)
    return results


def _run_batch_groups(  # pragma: no cover
    groups: list[list[Gremlin]],
    gremlin_tests: dict[str, list[str]],
    base_test_command: list[str],
    rootdir: Path,
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Run every group's batches on one worker pool, each group with the union of its own selections (#1296)."""
    if not groups:
        return []
    _print_to_stdout(_batch_start_line(groups, gremlin_session.batch_size))
    commands, launch_failures = _batch_commands(groups, gremlin_tests, base_test_command, gremlin_session)
    if not commands:
        return launch_failures

    executor = BatchExecutor(
        batch_size=gremlin_session.batch_size,
        max_workers=gremlin_session.parallel_workers,
        timeout=gremlin_session.mutant_timeout,
    )
    instrumented_dir_str = str(gremlin_session.instrumented_dir) if gremlin_session.instrumented_dir else None
    command_groups = [
        CommandGroup([gremlin.gremlin_id for gremlin in command.gremlins], command.test_command) for command in commands
    ]
    unconfirmed, early_cached_ids = _collect_batch_results(
        executor.execute_command_groups(
            command_groups,
            rootdir=str(rootdir),
            instrumented_dir=instrumented_dir_str,
            env_vars=run_root_env(required_run_root(gremlin_session.run_root)),
            idle_tick_seconds=FLUSH_EVERY_SECONDS,
            on_hung_gremlins=functools.partial(_queue_hung_worker_notices, gremlin_session=gremlin_session),
        ),
        {gremlin.gremlin_id: gremlin for command in commands for gremlin in command.gremlins},
        gremlin_tests,
        gremlin_session,
    )
    return [
        *launch_failures,
        *_confirm_batch_results(unconfirmed, early_cached_ids, commands, gremlin_session, rootdir),
    ]


def _run_parallel_mutation_testing(  # pragma: no cover
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Run mutation testing in parallel across multiple workers.

    Uses a worker pool to execute gremlin tests concurrently for faster
    results on multi-core machines.

    Args:
        session: The pytest session.
        gremlin_session: The current gremlin session.

    Returns:
        List of results for each gremlin.
    """
    rootdir = _get_rootdir(session.config)
    base_test_command = _build_test_command(
        gremlin_session.instrumented_dir,
        gremlin_session.preserved_addopts,
        xdist_loaded=gremlin_session.xdist_loaded,
        xdist_loader_options=gremlin_session.xdist_loader_options,
        doctest_ini_overrides=gremlin_session.doctest_ini_overrides,
        config_file_options=gremlin_session.config_file_options,
        rerun_options=gremlin_session.rerun_options,
        pytest_cov_options=gremlin_session.pytest_cov_options,
    )
    gremlins = gremlin_session.gremlins

    # Build gremlin -> test mapping for filtering (prioritized order)
    gremlin_tests: dict[str, list[str]] = {}
    for gremlin in gremlins:
        selected_tests = _select_tests_for_gremlin_prioritized(gremlin, gremlin_session)
        gremlin_tests[gremlin.gremlin_id] = selected_tests

    cached_results, uncached_gremlins = _split_gremlins_needing_a_run(gremlins, gremlin_tests, gremlin_session)

    if not uncached_gremlins:
        return cached_results

    # Run uncached gremlins in parallel
    aggregator = ResultAggregator(total_gremlins=len(uncached_gremlins))

    # Prepare instrumented dir path for env var
    instrumented_dir_str = str(gremlin_session.instrumented_dir) if gremlin_session.instrumented_dir else None

    # Map gremlin_id -> Gremlin for result reconstruction
    gremlin_by_id = {g.gremlin_id: g for g in uncached_gremlins}

    _print_to_stdout(
        f'\npytest-gremlins: Starting parallel execution with {gremlin_session.parallel_workers or "auto"} workers'
    )

    test_commands: dict[str, list[str]] = {}
    # Gremlins scored ERROR because their worker could not be launched or crashed (#981): their tests never
    # ran, so the verdict is neither confirmed nor cached, and the next run tests them again.
    not_run_ids: set[str] = set()
    with WorkerPool(
        max_workers=gremlin_session.parallel_workers,
        timeout=gremlin_session.mutant_timeout,
    ) as pool:
        # Submit all gremlins
        futures = {}
        for gremlin in uncached_gremlins:
            selected_tests = gremlin_tests[gremlin.gremlin_id]

            try:
                test_command = _build_filtered_test_command(
                    base_test_command,
                    selected_tests,
                    gremlin_session,
                )
            except OSError as write_error:
                logger.warning('Cannot launch gremlin %s: %s', gremlin.gremlin_id, write_error)
                aggregator.add_error(gremlin.gremlin_id, OSError(_node_ids_write_failure_output(write_error)))
                not_run_ids.add(gremlin.gremlin_id)
                continue
            test_commands[gremlin.gremlin_id] = test_command

            future = pool.submit(
                gremlin_id=gremlin.gremlin_id,
                test_command=test_command,
                rootdir=str(rootdir),
                instrumented_dir=instrumented_dir_str,
                env_vars=run_root_env(required_run_root(gremlin_session.run_root)),
            )
            futures[future] = gremlin.gremlin_id

        early_cached_ids = _collect_pooled_results(
            futures,
            aggregator,
            gremlin_by_id,
            gremlin_tests,
            gremlin_session,
            service=pool.service,
            not_run_ids=not_run_ids,
        )

    print()  # New line after progress

    results: list[GremlinResult] = list(cached_results)
    unconfirmed: list[GremlinResult] = []
    for worker_result in aggregator.get_results():
        gremlin_id = worker_result.gremlin_id
        if gremlin_id not in gremlin_by_id:
            continue

        gremlin_result = _result_from_worker(gremlin_by_id[gremlin_id], worker_result, gremlin_tests[gremlin_id])
        if gremlin_id in not_run_ids:
            results.append(gremlin_result)
            continue
        unconfirmed.append(gremlin_result)

    results.extend(
        _confirm_and_cache_pooled_results(unconfirmed, test_commands, gremlin_session, rootdir, early_cached_ids)
    )

    return results


def _collect_one_result(
    future: Future[WorkerResult],
    gremlin: Gremlin,
    selected_tests: list[str],
    aggregator: ResultAggregator,
    gremlin_session: GremlinSession,
    *,
    not_run_ids: set[str],
) -> bool:
    """Add one finished future to the aggregator; return whether its verdict was final and handed to the cache.

    A future that raised (a crashed worker, ``BrokenProcessPool``) is scored ERROR and its gremlin id goes to
    ``not_run_ids``, so the verdict is never cached (#981).
    """
    try:
        worker_result = future.result()
        aggregator.add_result(worker_result)
    except Exception as execution_error:
        aggregator.add_error(gremlin.gremlin_id, execution_error)
        not_run_ids.add(gremlin.gremlin_id)
        return False
    return _cache_final_worker_result(gremlin, worker_result, selected_tests, gremlin_session)


def _collect_pooled_results(
    futures: Mapping[Future[WorkerResult], str],
    aggregator: ResultAggregator,
    gremlin_by_id: Mapping[str, Gremlin],
    gremlin_tests: Mapping[str, list[str]],
    gremlin_session: GremlinSession,
    *,
    service: Callable[[], Sequence[str]] | None = None,
    not_run_ids: set[str],
) -> set[str]:
    """Collect worker results as they complete, caching final verdicts at once; return the ids cached that way.

    The id of every gremlin whose future raised is added to ``not_run_ids`` (#981).

    A run that is killed or stalls keeps what it finished (#974): each final verdict goes to the cache the
    moment its worker returns, and the cache is flushed on a timer, so a kill loses at most one flush window.
    The flush also runs when anything, including ``KeyboardInterrupt``, propagates out of the wait. This
    runs on the thread that owns the cache's SQLite connection.

    ``service`` is the pool's watchdog (#976). It runs before every wait, which then wakes at least every
    ``WATCHDOG_TICK_SECONDS``, so a hung worker is noticed within a tick of its deadline.
    """
    flusher = _cache_flusher_for(gremlin_session)
    wake_every = flusher.every_seconds if service is None else min(flusher.every_seconds, WATCHDOG_TICK_SECONDS)
    early_cached_ids: set[str] = set()
    pending_futures = set(futures)
    try:
        while pending_futures:
            if service is not None:
                _queue_hung_worker_notices(service(), gremlin_session)
            done, pending_futures = wait(pending_futures, timeout=wake_every, return_when=FIRST_COMPLETED)
            for future in done:
                gremlin_id = futures[future]
                if _collect_one_result(
                    future,
                    gremlin_by_id[gremlin_id],
                    gremlin_tests[gremlin_id],
                    aggregator,
                    gremlin_session,
                    not_run_ids=not_run_ids,
                ):
                    early_cached_ids.add(gremlin_id)
                    flusher.note_result()
                completed, total = aggregator.get_progress()
                _print_to_stdout(f'\rpytest-gremlins: Progress {completed}/{total}', end='', flush=True)
            flusher.flush_if_due()
    finally:
        flusher.flush()
    return early_cached_ids


def _confirm_and_cache_pooled_results(
    unconfirmed: list[GremlinResult],
    test_commands: dict[str, list[str]],
    gremlin_session: GremlinSession,
    rootdir: Path,
    early_cached_ids: AbstractSet[str],
) -> list[GremlinResult]:
    """Confirm pooled results (collection-kill confirmations prefilled concurrently), then cache them.

    Results whose gremlin id is in ``early_cached_ids`` were final when their worker returned and were
    written then (see :func:`_cache_final_worker_result`); confirmation leaves them unchanged, so they
    are not written twice.
    """
    _prefill_collection_kill_confirmations(
        [(r, _node_ids_for_tests(r.selected_tests, gremlin_session)) for r in unconfirmed], gremlin_session, rootdir
    )
    confirmed: list[GremlinResult] = []
    for unconfirmed_result in unconfirmed:
        confirmed_result = _confirm_pooled_result(
            unconfirmed_result,
            test_commands[unconfirmed_result.gremlin.gremlin_id],
            _node_ids_for_tests(unconfirmed_result.selected_tests, gremlin_session),
            gremlin_session,
            rootdir,
        )
        confirmed.append(confirmed_result)
        if unconfirmed_result.gremlin.gremlin_id in early_cached_ids:
            continue
        _cache_gremlin_result(
            unconfirmed_result.gremlin, unconfirmed_result.selected_tests, confirmed_result, gremlin_session
        )
    return confirmed


def _queue_hung_worker_notices(hung_gremlin_ids: Sequence[str], gremlin_session: GremlinSession) -> None:
    """Tell the terminal summary whose workers the hung-worker watchdog killed; the pool already logged each."""
    for gremlin_id in hung_gremlin_ids:
        _queue_terminal_notice(
            gremlin_session,
            f'pytest-gremlins: warning: the hung-worker watchdog killed the worker of gremlin {gremlin_id} after it '
            'ran past its mutant timeout. The gremlin is re-run alone to settle its verdict.',
        )


def _cache_final_worker_result(
    gremlin: Gremlin,
    worker_result: WorkerResult,
    selected_tests: list[str],
    gremlin_session: GremlinSession,
) -> bool:
    """Cache the worker's verdict now if confirmation cannot change it; return whether it was handed to the cache."""
    result = _result_from_worker(gremlin, worker_result, selected_tests)
    if not pooled_verdict_is_final(result):
        return False
    _cache_gremlin_result(gremlin, selected_tests, result, gremlin_session)
    return True


# Also used by pytest_gremlins._api_plugin.
def _cache_flusher_for(gremlin_session: GremlinSession) -> PeriodicFlusher:
    """Return the flusher that commits the session cache's deferred writes, doing nothing when caching is off."""
    cache = gremlin_session.cache
    if not gremlin_session.cache_enabled or cache is None:
        return PeriodicFlusher(lambda: None)

    def queue_failure_notice(flush_error: Exception) -> None:
        _queue_terminal_notice(
            gremlin_session,
            'pytest-gremlins: warning: could not write finished results to the cache '
            f'({_describe_exception(flush_error)}). The run continues and retries the writes; '
            'the cache retries them again when it closes.',
        )

    return PeriodicFlusher(cache.flush, on_first_failure=queue_failure_notice)


def _emit_selection_explainer(gremlin_session: GremlinSession) -> None:
    """Print a selection-drift diagnostic for a single gremlin, then disable the session.

    When ``gremlin_session.explain_gremlin_id`` is set, surfaces everything a
    user needs to see *why* a particular gremlin's covering and selected test
    sets disagree:

    - The covering set (tests whose coverage map contains the mutated line).
    - The selected list (tests the prioritized selector would actually run).
    - The difference in both directions (covering minus selected, selected
      minus runnable-via-``test_node_ids``).
    - For every dropped test, the closest matches in the test-node-ID space
      (via :func:`difflib.get_close_matches` with ``n=3, cutoff=0.7``) plus
      the subprocess-style stripped form, so a reader can spot marker/path
      drift at a glance.

    The function is side-effect heavy on purpose: it emits diagnostic text to
    stdout, then sets ``gremlin_session.enabled = False`` so the per-gremlin
    loops driven by the test run turn into no-ops. It does
    **not** call :func:`sys.exit` or :func:`pytest.exit` — letting pytest
    finish its own session cleanly preserves the user's regular test results
    without masking them behind an early exit code.

    Args:
        gremlin_session: The current gremlin session. Must have
            ``explain_gremlin_id`` set; when ``None`` the function no-ops.
    """
    target_id = gremlin_session.explain_gremlin_id
    if target_id is None:
        return

    _print_terminal_notices(gremlin_session)
    target_gremlin = next(
        (g for g in gremlin_session.gremlins if g.gremlin_id == target_id),
        None,
    )

    if target_gremlin is None:
        skipped_hint = ' Files were skipped (see above).' if gremlin_session.skipped_files else ''
        _print_to_stdout(
            f'--gremlin-explain: no gremlin with id {target_id!r} in this session. '
            f'Run with --gremlins (without --gremlin-explain) to see the full list of '
            f'gremlin ids in the progress log.{skipped_hint}'
        )
        gremlin_session.enabled = False
        return

    if gremlin_session.skip_coverage_prescan:
        _print_explainer_without_covering_set(target_gremlin, gremlin_session)
        gremlin_session.enabled = False
        return

    covering = _covering_tests_for_gremlin(target_gremlin, gremlin_session)
    selected = _selected_test_names_for_gremlin(target_gremlin, gremlin_session)
    runnable = set(gremlin_session.test_node_ids)
    covering_minus_selected = sorted(covering - set(selected))
    selected_minus_runnable = sorted(set(selected) - runnable)

    _print_explainer_header(target_gremlin, covering, selected)

    if gremlin_session.no_coverage_filter:
        _print_to_stdout('  Note: coverage filter disabled -- all tests selected (--gremlin-no-coverage-filter).')

    if not covering_minus_selected and not selected_minus_runnable:
        _print_to_stdout(
            '  Result: selection is consistent with covering set (no drift). '
            'If this gremlin still survived, the cause is elsewhere (e.g. a weak '
            'assertion in the covering tests).'
        )
        gremlin_session.enabled = False
        return

    runnable_candidates = sorted(runnable)
    _print_dropped_tests(covering_minus_selected, runnable_candidates)
    _print_unrunnable_selections(selected_minus_runnable, runnable_candidates)

    gremlin_session.enabled = False


def _print_explainer_banner(gremlin: Gremlin) -> None:
    _print_to_stdout(f'--gremlin-explain: diagnostic for {gremlin.gremlin_id}')
    _print_to_stdout(f'  file: {gremlin.file_path}:{gremlin.line_number}')


def _print_selected_list(selected: list[str]) -> None:
    _print_to_stdout(f'  Selected list ({_pluralize_test_count(len(selected))}):')
    for key in selected:
        _print_to_stdout(f'    {key!r}')


def _print_explainer_without_covering_set(gremlin: Gremlin, gremlin_session: GremlinSession) -> None:
    """Print the selected list of a gremlin whose tests an API plan named, when no pre-scan ran to compare it with."""
    selected = _selected_test_names_for_gremlin(gremlin, gremlin_session)
    _print_explainer_banner(gremlin)
    _print_to_stdout(
        '  Covering set: unknown. The coverage pre-scan was skipped because the plan named the tests of every '
        'gremlin, so the selection cannot be compared with the tests that run the mutated line.'
    )
    _print_selected_list(selected)


def _covering_tests_for_gremlin(gremlin: Gremlin, gremlin_session: GremlinSession) -> set[str]:
    """Return the set of tests whose coverage map touches the mutated line."""
    collector = gremlin_session.coverage_collector
    if collector is None:
        return set()
    return collector.coverage_map.get_tests(gremlin.file_path, gremlin.line_number)


def _pluralize_test_count(count: int) -> str:
    """Render a test count with the correctly pluralized noun.

    Examples:
        >>> _pluralize_test_count(0)
        '0 tests'
        >>> _pluralize_test_count(1)
        '1 test'
        >>> _pluralize_test_count(2)
        '2 tests'
    """
    return f'{count} test' if count == 1 else f'{count} tests'


def _print_explainer_header(gremlin: Gremlin, covering: set[str], selected: list[str]) -> None:
    """Print the banner plus the covering and selected lists for the diagnostic."""
    _print_explainer_banner(gremlin)
    _print_to_stdout(f'  Covering set ({_pluralize_test_count(len(covering))}):')
    for key in sorted(covering):
        _print_to_stdout(f'    {key!r}')
    _print_selected_list(selected)


def _close_matches_display(needle: str, haystack: list[str]) -> str:
    """Render a comma-separated list of close matches, or a stable fallback."""
    close = difflib.get_close_matches(needle, haystack, n=3, cutoff=0.7)
    return ', '.join(repr(match) for match in close) if close else '<no close match>'


def _print_dropped_tests(dropped: list[str], runnable_candidates: list[str]) -> None:
    """Print the covering-minus-selected breakdown with close-match hints."""
    if not dropped:
        return
    _print_to_stdout(f'  Covering minus selected ({len(dropped)} dropped):')
    for key in dropped:
        _print_to_stdout(f'    dropped    : {key!r}')
        _print_to_stdout(f'    stripped   : {strip_marker_suffix(key)!r}')
        _print_to_stdout(f'    close match: {_close_matches_display(key, runnable_candidates)}')


def _print_unrunnable_selections(orphans: list[str], runnable_candidates: list[str]) -> None:
    """Print selections that can't be matched back to ``test_node_ids``."""
    if not orphans:
        return
    _print_to_stdout(f'  Selected but not in test_node_ids ({len(orphans)}):')
    for key in orphans:
        _print_to_stdout(f'    selected   : {key!r}')
        _print_to_stdout(f'    close match: {_close_matches_display(key, runnable_candidates)}')


def _split_gremlins_needing_a_run(
    gremlins: list[Gremlin],
    gremlin_tests: dict[str, list[str]],
    gremlin_session: GremlinSession,
) -> tuple[list[GremlinResult], list[Gremlin]]:
    """Separate gremlins whose verdict is already known from those that must run.

    Pardoned and unrunnable gremlins are settled without running; the rest are looked
    up in the cache. The cache hit and miss counters are updated and the split is
    reported once.

    Only the batch and parallel runs call this, so only they print the ``N gremlins from cache`` line. The
    sequential run looks each gremlin up as it reaches it and prints ``cache hit (skipping)`` per gremlin
    instead, followed by the ``Cache:`` summary (#771).

    Args:
        gremlins: The gremlins to split, in run order.
        gremlin_tests: The runnable selection for each gremlin, keyed by gremlin id.
        gremlin_session: The current gremlin session.

    Returns:
        The results known without running, and the gremlins still to test.
    """
    known_results: list[GremlinResult] = []
    gremlins_to_test: list[Gremlin] = []
    settled_without_running = 0

    for gremlin in gremlins:
        settled_result = _immediate_result_if_pardoned(gremlin)
        if settled_result is None:
            settled_result = _immediate_result_if_selection_unrunnable(gremlin, gremlin_session)
        if settled_result is not None:
            known_results.append(settled_result)
            settled_without_running += 1
            continue
        cached_result = _check_cache_for_gremlin(gremlin, gremlin_tests[gremlin.gremlin_id], gremlin_session)
        if cached_result is not None:
            gremlin_session.cache_hits += 1
            known_results.append(cached_result)
            continue
        if gremlin_session.cache_enabled:
            gremlin_session.cache_misses += 1
        gremlins_to_test.append(gremlin)

    if known_results:
        _print_to_stdout(
            _format_cache_report(
                cache_hits=len(known_results) - settled_without_running,
                settled_without_running=settled_without_running,
                to_test=len(gremlins_to_test),
            )
        )
    return known_results, gremlins_to_test


def _format_cache_report(*, cache_hits: int, settled_without_running: int, to_test: int) -> str:
    """Describe how the gremlins were split before execution starts.

    Pardoned and unrunnable gremlins get their verdict without running, so they
    are reported apart from genuine cache hits.

    Examples:
        >>> _format_cache_report(cache_hits=3, settled_without_running=0, to_test=2)
        'pytest-gremlins: 3 gremlins from cache, 2 to test'
        >>> _format_cache_report(cache_hits=0, settled_without_running=4, to_test=0)
        'pytest-gremlins: 0 gremlins from cache, 4 settled without running, 0 to test'
    """
    settled = f', {settled_without_running} settled without running' if settled_without_running else ''
    return f'pytest-gremlins: {cache_hits} gremlins from cache{settled}, {to_test} to test'


def _run_mutation_testing(
    session: pytest.Session,
    gremlin_session: GremlinSession,
) -> list[GremlinResult]:
    """Run mutation testing for all gremlins.

    Uses incremental caching when enabled to skip unchanged gremlins. Cached results are flushed to disk
    periodically and when the run is interrupted, so an interrupted run keeps what it finished (#974).

    Args:
        session: The pytest session.
        gremlin_session: The current gremlin session.

    Returns:
        List of results for each gremlin.
    """
    flusher = _cache_flusher_for(gremlin_session)
    try:
        return _run_gremlins_one_by_one(session, gremlin_session, flusher)
    finally:
        flusher.flush()


def _run_gremlins_one_by_one(
    session: pytest.Session,
    gremlin_session: GremlinSession,
    flusher: PeriodicFlusher,
) -> list[GremlinResult]:
    """Run each gremlin in turn, caching every result and flushing through ``flusher``."""
    results: list[GremlinResult] = []
    rootdir = _get_rootdir(session.config)
    base_test_command = _build_test_command(
        gremlin_session.instrumented_dir,
        gremlin_session.preserved_addopts,
        xdist_loaded=gremlin_session.xdist_loaded,
        xdist_loader_options=gremlin_session.xdist_loader_options,
        doctest_ini_overrides=gremlin_session.doctest_ini_overrides,
        config_file_options=gremlin_session.config_file_options,
        rerun_options=gremlin_session.rerun_options,
        pytest_cov_options=gremlin_session.pytest_cov_options,
    )

    # Serial by design: sequential mode has no worker pool, so each collection kill is confirmed in turn by
    # _confirm_kill. The parallel and batch runs prefill their confirmations concurrently (#810).
    for i, gremlin in enumerate(gremlin_session.gremlins, 1):
        pardoned_result = _immediate_result_if_pardoned(gremlin)
        if pardoned_result is not None:
            results.append(pardoned_result)
            continue
        selected_tests = _select_tests_for_gremlin_prioritized(gremlin, gremlin_session)
        unrunnable_result = _immediate_result_if_selection_unrunnable(gremlin, gremlin_session)
        if unrunnable_result is not None:
            results.append(unrunnable_result)
            continue
        test_count = len(selected_tests)
        total = gremlin_session.total_tests

        # Check cache for existing result
        cached_result = _check_cache_for_gremlin(gremlin, selected_tests, gremlin_session)
        if cached_result is not None:
            gremlin_session.cache_hits += 1
            _report_gremlin_cache_hit(i, len(gremlin_session.gremlins), gremlin)
            results.append(cached_result)
            continue

        if gremlin_session.cache_enabled:
            gremlin_session.cache_misses += 1
            _report_gremlin_cache_miss(i, len(gremlin_session.gremlins), gremlin)

        _report_gremlin_progress(i, len(gremlin_session.gremlins), gremlin, test_count, total)

        try:
            test_command = _build_filtered_test_command(
                base_test_command,
                selected_tests,
                gremlin_session,
            )
        except OSError as write_error:
            logger.warning('Cannot launch gremlin %s: %s', gremlin.gremlin_id, write_error)
            results.append(_launch_failure_result(gremlin, write_error, selected_tests))
            continue
        gremlin_result = _test_gremlin(
            gremlin,
            test_command,
            rootdir,
            gremlin_session.instrumented_dir,
            timeout=gremlin_session.mutant_timeout,
            run_root=required_run_root(gremlin_session.run_root),
        )
        # Attach selected tests for debuggability in reports
        gremlin_result = dataclass_replace(gremlin_result, selected_tests=selected_tests)
        gremlin_result = _confirm_kill(
            gremlin_result, _node_ids_for_tests(selected_tests, gremlin_session), gremlin_session, rootdir
        )

        # Cache the result for next run
        _cache_gremlin_result(gremlin, selected_tests, gremlin_result, gremlin_session)
        flusher.note_result()
        flusher.flush_if_due()

        results.append(gremlin_result)

    return results


def _node_id_for_test(test_name: str, gremlin_session: GremlinSession) -> str:
    """Resolve a selected test name to its node id, or '' when it has none.

    Every caller passes the selection :func:`_select_tests_for_gremlin_prioritized` already filtered to keys of
    ``test_node_ids`` (#571), so no fallback to a bare or dotted name is needed (#589). A name that is not a key
    still resolves to '', which keeps its gremlin out of the cache.
    """
    return gremlin_session.test_node_ids.get(test_name, '')


def _build_test_hashes_for_gremlin(
    selected_tests: Sequence[str],
    gremlin_session: GremlinSession,
) -> dict[str, str]:
    """Build test hashes for the tests that cover a gremlin.

    Maps test names to their file content hashes.

    Args:
        selected_tests: Sequence of test names that cover the gremlin.
        gremlin_session: The current gremlin session with test metadata.

    Returns:
        Dictionary mapping test names to their file content hashes.
    """
    test_hashes: dict[str, str] = {}
    for test_name in selected_tests:
        node_id = _node_id_for_test(test_name, gremlin_session)
        if '::' in node_id:
            file_hash = gremlin_session.test_hashes.get(node_id.split('::')[0])
            if file_hash is not None:
                test_hashes[test_name] = file_hash

    return test_hashes


def _selection_has_unhashed_test_file(selected_tests: Sequence[str], gremlin_session: GremlinSession) -> bool:
    """Whether a selected test has no node id, or lives in a file that could not be hashed (outside rootdir).

    A cache key built without that file's hash would replay a verdict after the test changed.
    """
    for test_name in selected_tests:
        node_id = _node_id_for_test(test_name, gremlin_session)
        if '::' not in node_id or node_id.split('::')[0] not in gremlin_session.test_hashes:
            return True
    return False


def _check_cache_for_gremlin(
    gremlin: Gremlin,
    selected_tests: Sequence[str],
    gremlin_session: GremlinSession,
) -> GremlinResult | None:
    """Check cache for existing result for this gremlin.

    Args:
        gremlin: The gremlin to check cache for.
        selected_tests: Sequence of tests that cover this gremlin.
        gremlin_session: The current gremlin session.

    Returns:
        Cached GremlinResult if found and valid, None otherwise.
    """
    if not gremlin_session.cache_enabled or gremlin_session.cache is None:
        return None

    source_hash = gremlin_session.source_hashes.get(gremlin.file_path, '')
    if not source_hash:
        return None

    if _selection_has_unhashed_test_file(selected_tests, gremlin_session):
        return None

    test_hashes = _build_test_hashes_for_gremlin(selected_tests, gremlin_session)

    cached = gremlin_session.cache.get_cached_result(
        gremlin_id=gremlin.gremlin_id,
        source_hash=source_hash,
        test_hashes=test_hashes,
        mutant_timeout=gremlin_session.mutant_timeout,
        optimize_level=subprocess_optimize_level(os.environ),
        rerun_budget=gremlin_session.rerun_budget,
        rerun_settings=gremlin_session.rerun_cache_settings,
        key_suffix=_api_cache_key_suffix(gremlin, selected_tests, gremlin_session),
    )

    if cached is None:
        return None

    gremlin_session.cache_hit_ids.add(gremlin.gremlin_id)
    # The key covers these tests, so the cached verdict was reached against them.
    return dataclass_replace(_result_from_cached_row(gremlin, cached), selected_tests=list(selected_tests))


# Also used by pytest_gremlins._api_plugin.
def _cache_gremlin_result(
    gremlin: Gremlin,
    selected_tests: Sequence[str],
    result: GremlinResult,
    gremlin_session: GremlinSession,
) -> None:
    """Cache the result for a gremlin.

    Args:
        gremlin: The gremlin that was tested.
        selected_tests: Sequence of tests that covered this gremlin.
        result: The result to cache.
        gremlin_session: The current gremlin session.
    """
    if not gremlin_session.cache_enabled or gremlin_session.cache is None:
        return

    if gremlin_session.recorder is not None and gremlin_session.recorder.hold(gremlin, selected_tests):
        return

    if not _is_cacheable(result, load_failures_attributable=gremlin_session.load_failures_attributable):
        return

    source_hash = gremlin_session.source_hashes.get(gremlin.file_path, '')
    if not source_hash:
        return

    if _selection_has_unhashed_test_file(selected_tests, gremlin_session):
        return

    test_hashes = _build_test_hashes_for_gremlin(selected_tests, gremlin_session)

    # Use deferred writes to batch commits for better performance
    gremlin_session.cache.cache_result_deferred(
        gremlin_id=gremlin.gremlin_id,
        source_hash=source_hash,
        test_hashes=test_hashes,
        result=_cache_row_from_result(result),
        mutant_timeout=gremlin_session.mutant_timeout,
        optimize_level=subprocess_optimize_level(os.environ),
        rerun_budget=gremlin_session.rerun_budget,
        rerun_settings=gremlin_session.rerun_cache_settings,
        key_suffix=_api_cache_key_suffix(gremlin, selected_tests, gremlin_session),
    )


# Namespaces reach the key as ``ns=<hex digest>``, so a literal with a non-hex letter cannot equal any caller's.
REVIEWED_NAMESPACE_PART = 'reviewed'


def _api_cache_key_suffix(gremlin: Gremlin, selected_tests: Sequence[str], gremlin_session: GremlinSession) -> str:
    """Return the cache key part an API run adds, or ``''`` so a command-line run keeps its key.

    The suffix holds a digest of the ordered selection when the plan named the tests, because the order decides which
    test fails first, and a digest of the caller's cache namespace when it gave one. A reviewed run with no namespace
    gets the reserved ``REVIEWED_NAMESPACE_PART`` instead, so cache hits, which skip review, are never verdicts that
    a command-line run committed without one.
    """
    hasher = ContentHasher()
    parts: list[str] = []
    if gremlin.gremlin_id in gremlin_session.explicit_selections:
        ordered_selection = '\n'.join(selected_tests)
        parts.append(f'sel={hasher.hash_string(ordered_selection)}')
    if gremlin_session.cache_key_namespace:
        parts.append(f'ns={hasher.hash_string(gremlin_session.cache_key_namespace)}')
    elif gremlin_session.reviewed_run:
        parts.append(f'ns={REVIEWED_NAMESPACE_PART}')
    return ':'.join(parts)


def _report_gremlin_cache_hit(
    index: int,
    total_gremlins: int,
    gremlin: Gremlin,
) -> None:
    """Report a cache hit for a gremlin.

    Args:
        index: Current gremlin index (1-based).
        total_gremlins: Total number of gremlins.
        gremlin: The gremlin that had a cache hit.
    """
    prefix = f'Gremlin {index}/{total_gremlins}: {gremlin.gremlin_id}'
    _print_to_stdout(f'{prefix} - cache hit (skipping)')


def _report_gremlin_cache_miss(
    index: int,
    total_gremlins: int,
    gremlin: Gremlin,
) -> None:
    """Report a cache miss for a gremlin.

    Args:
        index: Current gremlin index (1-based).
        total_gremlins: Total number of gremlins.
        gremlin: The gremlin that had a cache miss.
    """
    prefix = f'Gremlin {index}/{total_gremlins}: {gremlin.gremlin_id}'
    _print_to_stdout(f'{prefix} - cache miss')


def _selected_test_names_for_gremlin(
    gremlin: Gremlin,
    gremlin_session: GremlinSession,
) -> list[str]:
    """Select the test names for a gremlin, ordered by specificity (most specific first).

    Uses the PrioritizedSelector to return tests in an order that maximizes
    the chance of catching the mutation quickly. Tests covering fewer lines
    are considered more specific and run first.

    When coverage-guided selection finds no covering tests, falls back to
    running all tests. This handles module-level code (class attribute defaults,
    module constants) that executes at import time before any test function
    runs. Coverage.py records these lines under the empty context, which isn't
    associated with any specific test.

    The names are not yet checked against ``test_node_ids``; see
    :func:`_select_tests_for_gremlin_prioritized` for the runnable subset.

    Args:
        gremlin: The gremlin to select tests for.
        gremlin_session: The current gremlin session.

    Returns:
        List of test names ordered by specificity (most specific first).
    """
    explicit_tests = gremlin_session.explicit_selections.get(gremlin.gremlin_id)
    if explicit_tests is not None:
        return list(explicit_tests)

    if gremlin_session.no_coverage_filter:
        return list(gremlin_session.test_node_ids.keys())

    if gremlin_session.prioritized_selector is None:
        return list(gremlin_session.test_node_ids.keys())

    selected = gremlin_session.prioritized_selector.select_tests_prioritized(gremlin)
    if not selected:
        return list(gremlin_session.test_node_ids.keys())

    return selected


def _select_tests_for_gremlin_prioritized(
    gremlin: Gremlin,
    gremlin_session: GremlinSession,
) -> list[str]:
    """Select the runnable tests for a gremlin, ordered by specificity (most specific first).

    A selected name with no entry in ``test_node_ids`` cannot be passed to pytest, so it is left
    out and recorded in ``gremlin_session.unmapped_selections`` instead of vanishing silently. The
    command, the cache key, the confirmations and the result all use this same list, so none of
    them can disagree about what the gremlin ran. When every selected name is dropped the result
    is empty, and :func:`_immediate_result_if_selection_unrunnable` abstains: an empty list must
    never reach pytest, where it would run the whole suite and score a verdict the selection did
    not back.

    Args:
        gremlin: The gremlin to select tests for.
        gremlin_session: The current gremlin session.

    Returns:
        The selected test names that have a node id, in selection order.
    """
    selected = _selected_test_names_for_gremlin(gremlin, gremlin_session)
    runnable = [name for name in selected if name in gremlin_session.test_node_ids]
    dropped = [name for name in selected if name not in gremlin_session.test_node_ids]
    gremlin_session.unmapped_selections.pop(gremlin.gremlin_id, None)
    gremlin_session.unrunnable_gremlin_ids.discard(gremlin.gremlin_id)
    if dropped:
        gremlin_session.unmapped_selections[gremlin.gremlin_id] = dropped
        if not runnable:
            gremlin_session.unrunnable_gremlin_ids.add(gremlin.gremlin_id)
    return runnable


def _report_unmapped_selections(gremlin_session: GremlinSession) -> None:
    """Report once per run that coverage-selected tests were not run because they have no node id.

    Written to stderr rather than raised through ``warnings.warn``: this runs in ``pytest_sessionfinish``,
    where a project's ``filterwarnings = error`` would turn the report into a crash after a green run (#543).
    """
    unmapped = gremlin_session.unmapped_selections
    if not unmapped:
        return
    dropped_names = {name for names in unmapped.values() for name in names}
    example = next(iter(unmapped.values()))[0]
    print(
        f'pytest-gremlins: {len(dropped_names)} selected test(s) for {len(unmapped)} gremlin(s) have no pytest '
        f'node id and were not run, e.g. {example}. Gremlins left with no runnable test are scored ERROR.',
        file=sys.stderr,
    )


def _report_gremlin_progress(
    index: int,
    total_gremlins: int,
    gremlin: Gremlin,
    test_count: int,
    total_tests: int,
) -> None:
    """Report progress for a gremlin being tested.

    Args:
        index: Current gremlin index (1-based).
        total_gremlins: Total number of gremlins.
        gremlin: The gremlin being tested.
        test_count: Number of tests selected for this gremlin.
        total_tests: Total number of tests in the suite.
    """
    prefix = f'Gremlin {index}/{total_gremlins}: {gremlin.gremlin_id}'
    _print_to_stdout(f'{prefix} - running {test_count}/{total_tests} tests')


def _build_filtered_test_command(
    base_command: list[str],
    selected_tests: Sequence[str],
    gremlin_session: GremlinSession,
) -> list[str]:
    """Build a test command that runs only the selected tests.

    The order of selected_tests is preserved in the resulting command,
    enabling prioritized test execution (most specific tests first).

    Args:
        base_command: The base test command.
        selected_tests: Sequence of test names to run (order is preserved).
        gremlin_session: The current gremlin session.

    Returns:
        Command list that runs the selected node IDs in the same order. They travel in a file named on the
        command line, so a full-suite selection cannot exceed Windows' 32,767 character limit (#485); without an
        instrumented directory to hold the file they are appended to the command.
    """
    return command_with_node_ids_file(
        base_command,
        _node_ids_for_tests(selected_tests, gremlin_session),
        gremlin_session.instrumented_dir,
    )


def _write_html_report(
    score: MutationScore, rootdir: Path, html_dir: Path | None = None, *, skipped_files: dict[str, str] | None = None
) -> Path:
    """Write HTML report to file.

    Args:
        score: The MutationScore to write.
        rootdir: Root directory of the project.
        html_dir: Custom output directory, or ``None`` for the default
            ``<rootdir>/coverage/gremlins/`` location.
        skipped_files: Paths and reasons for files that could not be instrumented.

    Returns:
        Path to the written HTML report.
    """
    reporter = HtmlReporter()
    output_path = resolve_html_output_path(rootdir=rootdir, html_dir=html_dir)
    reporter.write_report(score, output_path, skipped_files=skipped_files)
    return output_path


def _write_json_report(score: MutationScore, rootdir: Path, *, skipped_files: dict[str, str] | None = None) -> Path:
    """Write JSON report to file.

    Args:
        score: The MutationScore to write.
        rootdir: Root directory of the project.
        skipped_files: Paths and reasons for files that could not be instrumented.

    Returns:
        Path to the written JSON report.
    """
    reporter = JsonReporter()
    # TODO(#308): add --gremlins-json-path flag for parity with --gremlins-html-dir
    output_path = rootdir / 'coverage' / 'gremlins' / 'gremlins.json'
    output_path.parent.mkdir(parents=True, exist_ok=True)
    reporter.write_report(score, output_path, skipped_files=skipped_files)
    return output_path


def _write_stryker_report(score: MutationScore, rootdir: Path) -> Path:
    """Write the Stryker mutation-testing-report-schema JSON next to the other file reports.

    Args:
        score: The MutationScore to write.
        rootdir: Root directory of the project.

    Returns:
        Path to the written Stryker report.
    """
    output_path = rootdir / 'coverage' / 'gremlins' / 'stryker-mutation-report.json'
    output_path.parent.mkdir(parents=True, exist_ok=True)
    StrykerExporter(project_root=str(rootdir)).write_report(score, output_path)
    return output_path


def _write_sonarqube_report(score: MutationScore, rootdir: Path) -> Path:
    """Write the SonarQube generic issue JSON next to the other file reports.

    Args:
        score: The MutationScore to write.
        rootdir: Root directory of the project.

    Returns:
        Path to the written SonarQube report.
    """
    output_path = rootdir / 'coverage' / 'gremlins' / 'sonarqube-issues.json'
    output_path.parent.mkdir(parents=True, exist_ok=True)
    SonarQubeExporter(project_root=str(rootdir)).write_report(score, output_path)
    return output_path


def _write_empty_run_report(terminalreporter: pytest.TerminalReporter, gremlin_session: GremlinSession) -> None:
    """Explain a run that produced no gremlins: files skipped, nothing found, or no paths discovered."""
    terminalreporter.write_sep('=', 'pytest-gremlins mutation report')
    terminalreporter.write_line('')
    if gremlin_session.skipped_files:
        terminalreporter.write_line(f'{len(gremlin_session.skipped_files)} file(s) skipped and not mutation tested:')
        for skipped_path, reason in gremlin_session.skipped_files.items():
            terminalreporter.write_line(f'  - {_neutralize_control_characters(skipped_path)} ({reason})')
    elif gremlin_session.target_paths:
        terminalreporter.write_line('No gremlins found in source code. Searched paths:')
        for searched_path in gremlin_session.target_paths:
            terminalreporter.write_line(f'  - {searched_path}')
    else:
        terminalreporter.write_line('No gremlins found: no source paths were discovered.')
        terminalreporter.write_line('')
        terminalreporter.write_line('pytest-gremlins looks for source code in this order:')
        terminalreporter.write_line('  1. --gremlin-targets CLI option')
        terminalreporter.write_line('  2. [tool.pytest-gremlins] paths in pyproject.toml')
        terminalreporter.write_line('  3. [tool.setuptools] package config in pyproject.toml')
        terminalreporter.write_line('  4. [project].name heuristic in pyproject.toml')
        terminalreporter.write_line('  5. setup.cfg [options] / [options.packages.find]')
        terminalreporter.write_line('  6. Installed package metadata (importlib.metadata)')
        terminalreporter.write_line('  7. src/ directory')
        terminalreporter.write_line('')
        terminalreporter.write_line(
            'If your source code is elsewhere, use: pytest --gremlins --gremlin-targets=your_package'
        )
    terminalreporter.write_line('')
    terminalreporter.write_sep('=', '')


def _write_file_reports(gremlin_session: GremlinSession, config: pytest.Config, score: MutationScore) -> None:
    """Write the HTML, JSON, Stryker and SonarQube reports the session asked for and record where each went.

    Runs in ``pytest_sessionfinish`` so the files exist without the terminal reporter. A warning the writers raise
    (an unreadable history file) is queued as a terminal notice, which the summary prints with the other notices.
    """
    rootdir = _get_rootdir(config)
    lines = gremlin_session.report_lines

    if 'html' in gremlin_session.report_formats:
        raw_html_dir = config.getoption('gremlins_html_dir', default=None)
        html_dir = Path(raw_html_dir) if raw_html_dir is not None else None
        try:
            report_path = _write_html_report(
                score, rootdir=rootdir, html_dir=html_dir, skipped_files=gremlin_session.skipped_files
            )
            lines.append(f'HTML report written to: {report_path}')
        except (OSError, ValueError) as exc:
            logger.warning('Failed to write HTML report: %s', exc)
            lines.append(f'HTML report write failed: {exc}')

    if 'json' in gremlin_session.report_formats:
        try:
            json_path = _write_json_report(score, rootdir=rootdir, skipped_files=gremlin_session.skipped_files)
            lines.append(f'JSON report written to: {json_path}')
            gremlin_session.json_report_written = True
        except (OSError, ValueError) as exc:
            logger.warning('Failed to write JSON report: %s', exc)
            lines.append(f'JSON report write failed: {exc}')

    for report_format, display_name, write_report_file in (
        ('stryker', 'Stryker', _write_stryker_report),
        ('sonarqube', 'SonarQube', _write_sonarqube_report),
    ):
        if report_format not in gremlin_session.report_formats:
            continue
        try:
            lines.append(f'{display_name} report written to: {write_report_file(score, rootdir)}')
        except (OSError, ValueError) as exc:
            logger.warning('Failed to write %s report: %s', display_name, exc)
            lines.append(f'{display_name} report write failed: {exc}')


def pytest_terminal_summary(  # noqa: C901, PLR0912, PLR0915
    terminalreporter: pytest.TerminalReporter,
    exitstatus: int,  # noqa: ARG001 - part of the hook signature; the gates read the session's status instead
    config: pytest.Config,
) -> None:
    """Add mutation testing results to terminal output, and print what the exit-status gates decided."""
    gremlin_session = _session_for(config)
    if gremlin_session is None or not gremlin_session.enabled:
        return

    for notice in gremlin_session.terminal_notices:
        terminalreporter.write_line(notice)

    if gremlin_session.reports_withheld:
        return

    score = gremlin_session.gate_score
    if score is None:
        score = MutationScore.from_results(
            gremlin_session.results,
            mutant_timeout=gremlin_session.mutant_timeout,
            mutant_attempt_timeout=gremlin_session.mutant_attempt_timeout,
            slowest_unmutated_seconds=_slowest_unmutated_seconds(gremlin_session),
        )

    if not gremlin_session.gremlins:
        # A run with no gremlins still writes (zero-gremlin) reports, so a stale score is overwritten.
        # Write them first so their locations print before the empty-run report's closing separator.
        _print_report_lines(terminalreporter, gremlin_session)
        _write_empty_run_report(terminalreporter, gremlin_session)
        _write_gate_outcomes(terminalreporter, gremlin_session)
        return

    _print_report_lines(terminalreporter, gremlin_session)

    terminalreporter.write_sep('=', 'pytest-gremlins mutation report')
    terminalreporter.write_line('')

    if score.total == 0:
        terminalreporter.write_line('No gremlins tested.')
    else:
        zapped_pct = round(score.zapped / score.total * 100)
        survived_pct = round(score.survived / score.total * 100)
        timeout_pct = round(score.timeout / score.total * 100)
        error_pct = round(score.error / score.total * 100)

        terminalreporter.write_line(f'Zapped: {score.zapped} gremlins ({zapped_pct}%)')
        terminalreporter.write_line(f'Survived: {score.survived} gremlins ({survived_pct}%)')
        if score.timeout > 0:
            terminalreporter.write_line(f'Timeout: {score.timeout} gremlins ({timeout_pct}%)')
        if score.error > 0:
            terminalreporter.write_line(f'Error: {score.error} gremlins ({error_pct}%)')
        if score.pardoned > 0:
            terminalreporter.write_line(f'Pardoned: {score.pardoned} gremlins (excluded from score)')
        if score.timeout_warning is not None:
            terminalreporter.write_line(f'Warning: {score.timeout_warning}')
        terminalreporter.write_line('')
        for line in evaluation_lines(score):
            terminalreporter.write_line(line)

        # Show cache statistics if caching was enabled
        if gremlin_session.cache_enabled:
            total_cache = gremlin_session.cache_hits + gremlin_session.cache_misses
            if total_cache > 0:
                hit_rate = round(gremlin_session.cache_hits / total_cache * 100)
                terminalreporter.write_line('')
                terminalreporter.write_line(
                    f'Cache: {gremlin_session.cache_hits} hits, '
                    f'{gremlin_session.cache_misses} misses ({hit_rate}% hit rate)'
                )

        survivors = score.top_survivors(limit=10)
        if survivors:
            terminalreporter.write_line('')
            terminalreporter.write_line('Top surviving gremlins:')
            for result in survivors:
                gremlin = result.gremlin
                location = f'{gremlin.file_path}:{gremlin.line_number}'
                terminalreporter.write_line(f'  {location:<30} {gremlin.description:<20} ({gremlin.operator_name})')

        errored_lines = errored_gremlin_lines(score)
        if errored_lines:
            terminalreporter.write_line('')
            for line in errored_lines:
                terminalreporter.write_line(line)

    terminalreporter.write_line('')
    if 'html' not in gremlin_session.report_formats:
        terminalreporter.write_line('Run with --gremlin-report=html for detailed report.')
    terminalreporter.write_sep('=', '')

    if gremlin_session.audit_pardons and score.pardoned > 0:
        terminalreporter.write_line('')
        terminalreporter.write_line('Pardoned gremlins audit:')
        for gremlin_result in score.results:
            if gremlin_result.status == GremlinResultStatus.PARDONED:
                pardoned_gremlin = gremlin_result.gremlin
                reason = pardoned_gremlin.pardon_reason or '(no reason)'
                location = f'{pardoned_gremlin.file_path}:{pardoned_gremlin.line_number}'
                terminalreporter.write_line(f'  {location}  {reason}')

    _write_gate_outcomes(terminalreporter, gremlin_session)


def _slowest_unmutated_seconds(gremlin_session: GremlinSession) -> float | None:
    """Return the slowest unmutated confirmation run of the session, or ``None`` when none ran."""
    unmutated_seconds = [
        outcome.seconds for outcome in gremlin_session.unmutated_timeout_checks.values() if outcome.launch_error is None
    ]
    return max(unmutated_seconds, default=None)


def _print_report_lines(terminalreporter: pytest.TerminalReporter, gremlin_session: GremlinSession) -> None:
    """Print where each report file went, as the session wrote them before the summary."""
    for line in gremlin_session.report_lines:
        terminalreporter.write_line(line)


def _write_gate_outcomes(terminalreporter: pytest.TerminalReporter, gremlin_session: GremlinSession) -> None:
    """Print the line of every gate that has one, in bold red when the gate marks its failure so."""
    for outcome in gremlin_session.gate_outcomes:
        if outcome.terminal_line is None:
            continue
        if outcome.emphasized:
            terminalreporter.write_line(outcome.terminal_line, red=True, bold=True)
        else:
            terminalreporter.write_line(outcome.terminal_line)


def _write_session_reports(session: pytest.Session) -> None:
    """Compute the session's score and write its report files, saying where they went when no terminal will.

    Runs for every session that ran mutation testing, so the files exist when the terminal reporter is off. The
    score is kept in ``gate_score`` for the gates, and ``json_report_written`` records whether the JSON report landed.
    """
    config = session.config
    gremlin_session = _session_for(config)
    if gremlin_session is None or not gremlin_session.enabled or _is_xdist_worker(config):
        return
    if gremlin_session.reports_withheld:
        if config.pluginmanager.get_plugin('terminalreporter') is None:
            _print_report_lines_to_stderr(gremlin_session, 0)
        return
    score = MutationScore.from_results(
        gremlin_session.results,
        mutant_timeout=gremlin_session.mutant_timeout,
        mutant_attempt_timeout=gremlin_session.mutant_attempt_timeout,
        slowest_unmutated_seconds=_slowest_unmutated_seconds(gremlin_session),
    )
    gremlin_session.gate_score = score
    notices_before_writers = len(gremlin_session.terminal_notices)
    _write_file_reports(gremlin_session, config, score)
    if config.pluginmanager.get_plugin('terminalreporter') is None:
        _print_report_lines_to_stderr(gremlin_session, notices_before_writers)


def _apply_exit_gates(session: pytest.Session) -> None:
    """Decide every exit-status gate on the score ``_write_session_reports`` kept, and fail the session when one fails.

    Runs for every session that ran mutation testing, so the gates hold when the terminal reporter is off. An exit
    status that is already non-zero (a red baseline, an interrupted run) is kept. Without a terminal reporter,
    nobody prints the gates' lines, so they go to stderr here with the failure messages. With one, the failure
    messages wait in ``deferred_exit_messages`` until ``pytest_unconfigure``, after the terminal summary.
    """
    config = session.config
    gremlin_session = _session_for(config)
    if gremlin_session is None or not gremlin_session.enabled or _is_xdist_worker(config):
        return
    score = gremlin_session.gate_score
    if score is None:
        return
    terminal_loaded = config.pluginmanager.get_plugin('terminalreporter') is not None
    gremlin_session.gate_outcomes = _evaluate_exit_gates(gremlin_session, score, terminal_loaded=terminal_loaded)
    failed_outcomes = [outcome for outcome in gremlin_session.gate_outcomes if outcome.failed]
    if not failed_outcomes:
        return
    if session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    if terminal_loaded:
        gremlin_session.deferred_exit_messages = [
            outcome.failure_message for outcome in failed_outcomes if outcome.failure_message is not None
        ]
        return
    for outcome in failed_outcomes:
        _print_gate_failure(outcome, include_terminal_line=True)


def _print_report_lines_to_stderr(gremlin_session: GremlinSession, notices_before_writers: int) -> None:
    """Say on stderr where the reports went, and what the writers warned, since no terminal summary will."""
    for line in [*gremlin_session.report_lines, *gremlin_session.terminal_notices[notices_before_writers:]]:
        print(_encodable_for_stream(line, sys.stderr), file=sys.stderr)


def _print_gate_failure(outcome: GateOutcome, *, include_terminal_line: bool) -> None:
    """Write a failing gate's message to stderr, behind its terminal line when nothing else prints that."""
    lines: list[str] = []
    if include_terminal_line and outcome.terminal_line is not None and outcome.terminal_line != outcome.failure_message:
        lines.append(outcome.terminal_line)
    if outcome.failure_message is not None:
        lines.append(f'Exit: {outcome.failure_message}')
    for line in lines:
        print(_encodable_for_stream(line, sys.stderr), file=sys.stderr)


def _print_deferred_exit_messages(gremlin_session: GremlinSession) -> None:
    """Write the ``Exit:`` lines held back until the terminal summary was printed, once, in order."""
    messages, gremlin_session.deferred_exit_messages = gremlin_session.deferred_exit_messages, []
    for message in messages:
        print(_encodable_for_stream(f'Exit: {message}', sys.stderr), file=sys.stderr)


def _evaluate_exit_gates(
    gremlin_session: GremlinSession, score: MutationScore, *, terminal_loaded: bool = True
) -> list[GateOutcome]:
    """Evaluate the pardon gates and the completeness gate, in that order, and return each one's outcome."""
    outcomes = [
        outcome
        for outcome in (
            _strict_pardons_outcome(gremlin_session, score),
            _max_pardons_pct_outcome(gremlin_session, score),
            _max_pardons_outcome(gremlin_session, score),
        )
        if outcome is not None
    ]
    if gremlin_session.min_completeness_pct is not None:
        outcomes.append(
            _completeness_outcome(
                score,
                gremlin_session.min_completeness_pct,
                top_errored_section=terminal_loaded,
                json_error_output=terminal_loaded or gremlin_session.json_report_written,
            )
        )
    return outcomes


def _strict_pardons_outcome(gremlin_session: GremlinSession, score: MutationScore) -> GateOutcome | None:
    """Fail when ``--strict-pardons`` is set and any gremlin is pardoned."""
    if not gremlin_session.strict_pardons or score.pardoned == 0:
        return None
    logger.warning('strict-pardons failed: %d pardoned gremlins exist', score.pardoned)
    return GateOutcome(
        terminal_line=f'Strict pardons failed: {score.pardoned} pardoned gremlins exist',
        failure_message=(
            f'--strict-pardons: {score.pardoned} pardoned gremlins exist.'
            f' Zap the {score.pardoned} pardoned gremlins or drop --strict-pardons.'
        ),
        failed=True,
    )


def _max_pardons_pct_outcome(gremlin_session: GremlinSession, score: MutationScore) -> GateOutcome | None:
    """Fail when the pardoned share of gremlins exceeds ``--gremlin-max-pardons-pct``."""
    limit = gremlin_session.max_pardons_pct
    if limit is None or score.total == 0:
        return None
    pardoned_pct = score.pardoned / score.total * 100
    if pardoned_pct <= limit:
        logger.info(
            'max-pardons-pct OK: %.1f%% pardoned (%d of %d) — limit is %.1f%%',
            pardoned_pct,
            score.pardoned,
            score.total,
            limit,
        )
        return None
    logger.warning(
        'max-pardons-pct exceeded: %.1f%% pardoned (%d of %d) — limit is %.1f%%',
        pardoned_pct,
        score.pardoned,
        score.total,
        limit,
    )
    return GateOutcome(
        terminal_line=(
            f'Max pardons exceeded: {pardoned_pct:.1f}% pardoned ({score.pardoned} of {score.total})'
            f' — limit is {limit:.1f}%'
        ),
        failure_message=(
            f'Pardoned gremlins ({pardoned_pct:.1f}%) exceed the {limit:.1f}% limit.'
            f' Zap the {score.pardoned} pardoned gremlins or raise --gremlin-max-pardons-pct.'
        ),
        failed=True,
    )


def _max_pardons_outcome(gremlin_session: GremlinSession, score: MutationScore) -> GateOutcome | None:
    """Fail when more gremlins are pardoned than ``--max-pardons`` allows."""
    limit = gremlin_session.max_pardons
    if limit is None:
        return None
    if score.pardoned <= limit:
        logger.info('max-pardons OK: %d pardoned — limit is %d', score.pardoned, limit)
        return None
    logger.warning('max-pardons exceeded: %d pardoned — limit is %d', score.pardoned, limit)
    return GateOutcome(
        terminal_line=f'Max pardons exceeded: {score.pardoned} pardoned gremlins — limit is {limit}',
        failure_message=(
            f'--max-pardons={limit} exceeded — {score.pardoned} pardons active (limit: {limit}).'
            f' Zap the {score.pardoned} pardoned gremlins or raise --max-pardons.'
        ),
        failed=True,
    )


def _completeness_outcome(
    score: MutationScore, minimum: float, *, top_errored_section: bool, json_error_output: bool
) -> GateOutcome:
    """Report the completeness gate's line, failing it when completeness is below ``minimum``."""
    line = completeness_gate_line(
        score, minimum, top_errored_section=top_errored_section, json_error_output=json_error_output
    )
    if score.meets_completeness(minimum) is not False:
        logger.info('completeness gate: %s', line)
        return GateOutcome(terminal_line=line, failure_message=None, failed=False)
    logger.warning('completeness gate: %s', line)
    return GateOutcome(terminal_line=line, failure_message=line, failed=True, emphasized=True)


def _print_exit_messages_deferred_past_the_summary(config: pytest.Config) -> None:
    """Print the failed gates' ``Exit:`` lines now that the terminal summary is out, where ``pytest.exit`` put them."""
    gremlin_session = _session_for(config)
    if gremlin_session is not None:
        _print_deferred_exit_messages(gremlin_session)


@pytest.hookimpl(hookwrapper=True)
def pytest_unconfigure(config: pytest.Config) -> collections.abc.Generator[None, None, None]:
    """Clean up the session this Config owns and restore the one it displaced."""
    yield
    if any(configured is config for configured in _configured_configs):
        _print_exit_messages_deferred_past_the_summary(config)
        _release_session(config)
