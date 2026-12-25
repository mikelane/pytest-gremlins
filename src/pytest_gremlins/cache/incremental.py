"""Incremental analysis cache coordinator.

The IncrementalCache orchestrates content hashing and result storage
to implement smart cache invalidation based on content changes.
"""

from __future__ import annotations

import json
import re
from typing import (
    TYPE_CHECKING,
    TypeAlias,
    cast,
)

from pytest_gremlins.cache.hasher import ContentHasher
from pytest_gremlins.cache.store import ResultStore
from pytest_gremlins.cache.versions import versions_fingerprint
from pytest_gremlins.operators.defaults import DEFAULT_OPERATORS

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterable,
        Mapping,
    )
    from collections.abc import Set as AbstractSet
    from pathlib import Path

    from pytest_gremlins.cache.types import CachedGremlinResult
    from pytest_gremlins.operators.protocol import GremlinOperator


# Match the built-in registry order without constructing operators: a constructor may currently fail.
# The exact-default-key regression guards this sequence against the registry's defaults.
_DEFAULT_OPERATOR_IDENTITIES = tuple(
    (operator_class.__module__, operator_class.__qualname__, name) for operator_class, name in DEFAULT_OPERATORS
)


RUNNER_FIDELITY_VERSION = 'rf23'
"""Bump when a change to how tests are executed can alter cached verdicts.

This marker covers test execution and outcome-to-verdict mapping (``parallel/``, ``control_run.py``);
``CACHE_VERSION`` in ``versions.py`` covers what gets mutated (``operators/``, ``instrumentation/``).

``rf3`` retires every verdict cached by v1.9.0 or by interim builds, which judged tests with the
lightweight runner. That runner could fabricate verdicts (async, parametrized, fixture-taking tests,
conftest state, sys.path), so those results must never be reused.

``rf4`` retires verdicts cached while a mutant that broke an import or collection was scored ERROR;
such a gremlin is now ZAPPED with killing test ``<collection>``.

``rf5`` retires verdicts cached by development builds that confirmed collection kills against an unordered
selection.

``rf6`` retires verdicts cached before a timeout was confirmed against the unmutated selection (#565); a
cached TIMEOUT from an older build may be a gremlin that timed out only because the limit was too short.

``rf7`` retires verdicts cached while instrumented modules had no ``__file__`` (#525); target code that read
``Path(__file__)`` raised ``NameError`` under every gremlin, so a survivor could be cached as ZAPPED.

``rf8`` retires verdicts cached while a package ``__init__.py`` was registered as ``pkg.__init__``, a name
nothing imports (#591); every gremlin in such a file was cached as SURVIVED however well the tests caught it.

``rf9`` retires verdicts cached while an instrumented file was registered under a module name guessed from
``sys.path`` and ``pythonpath``, which could differ from the name the tests import it under (#597); every gremlin
in such a file was cached as SURVIVED however well the tests caught it. Instrumented files are now matched by the
file the import system resolves a name to, by its real path or, when a path is spelled differently from the
disk, by its device and inode. Two targets that are one file on disk generate gremlins once.

``rf10`` retires verdicts cached while instrumented modules were compiled under their dotted module name (#563);
``inspect.getsource`` raised under every gremlin, so a test that only looked up source could be cached as ZAPPED.

``rf11`` retires verdicts cached while a target pytest's assertion-rewrite hook serves (``conftest.py``, files
matching ``python_files``) was never instrumented (#603); every gremlin in such a file was cached as SURVIVED.

``rf12`` retires verdicts cached while code run in a ``multiprocessing`` spawn child was never instrumented (#604);
a gremlin only that child exercised was cached as SURVIVED.

``rf13`` retires verdicts cached before the key carried the optimize level (#613); a gremlin only an
``assert`` kills could be served across ``PYTHONOPTIMIZE`` settings.

``rf14`` retires verdicts cached while a gremlin subprocess that crashed outside a test, such as during pytest
startup, was scored ZAPPED (#656); it is now an ERROR.

``rf15`` retires verdicts cached before the key carried the rerun budget (#671); a kill reached without reruns
could be served to a run that reruns flaky tests whenever both settings scaled to the same timeout.

``rf16`` retires verdicts cached while gremlin runs reran failing tests in a session that did not load
pytest-rerunfailures, through a command-line ``-p no:rerunfailures`` or ``--disable-plugin-autoload`` (#670);
the key said no reruns, the runs rerun.

``rf17`` retires verdicts cached while gremlin runs did not rerun in a session that loaded pytest-rerunfailures
by a command-line ``-p`` while autoload was disabled for them, by ``PYTEST_DISABLE_PLUGIN_AUTOLOAD`` or by
``--disable-plugin-autoload`` in ``addopts`` or ``PYTEST_ADDOPTS`` (#679); the key said reruns, the runs did not.

``rf18`` retires verdicts cached under a key that ignored the rerun settings beyond count and delay (backoff factor,
``only_rerun``, ``rerun_except``, ``--reruns-mode``, ``--rerun-exclude-path``, ``--max-suite-reruns``; #677).

``rf19`` retires verdicts cached under a key that ignored ``conftest.py`` files above the covering tests, and
verdicts cached for a gremlin whose selected test had no node id (#702).

``rf20`` retires verdicts cached under a key that included the mutant timeout (#567). The timeout now lives in the
stored value, so a verdict can be reused at a different limit when it would not change; old entries are pruned when
the cache opens.

It also retires verdicts cached while doctest gremlins errored, because ``--doctest-modules`` typed on the command
line never reached gremlin runs, and verdicts cached as ZAPPED while ``doctest_optionflags`` or
``doctest_encoding`` set by ``-o`` or ``-c`` never reached them, so a doctest that needed them failed under every
gremlin (#594).  The resolved doctest settings also key the cache, so changing them is a miss (#594).

Verdicts cached while an in-process pytester session (``runpytest()``, ``inline_run()``) inside a gremlin run let its
assertion-rewrite hook serve an instrumented target uninstrumented (#615) are retired without a new marker: a session
that loads the pytester plugin adds ``PYTESTER_KEY_PART`` to every key, so only those projects miss once (#891).
Every other project kept the ``rf20`` key it had under v1.13.1.

``rf21`` retires verdicts cached while gremlin runs found their own config file from the node ids they ran rather
than reading the session's (#1023).  A nested ``pytest.ini`` the session never read gave them its rerun count,
``xfail_strict``, ``filterwarnings`` and other settings, and a ``confcutdir`` that kept a ``conftest.py`` above it
from loading, so a verdict could be ZAPPED by a setting the baseline never ran with.  Which sessions were affected
depends on where their test files sit, which is not known when the cache key is built, so every key retires.

``rf22`` retires verdicts cached before the key carried the active operator sequence (#789).  Gremlin ids are
sequential per sequence, so a run with ``--gremlin-operators=boolean`` cached its ``g001`` (a boolean mutation)
under exactly the key a default run now uses for ``g001`` (a comparison mutation), and serving that row reported a
false kill.  Which rows came from a non-default selection is not recorded in those keys, so every key retires.

``rf23`` retires verdicts cached under a key that ignored the project source files a gremlin's tests import (#1302).
Editing a module that the mutated file or its tests import, such as a constant the mutated comparison reads, replayed
the verdict reached against the old module, so the report could name the wrong survivor.  Which rows depended on
such a file is not recorded in those keys, so every key retires.
"""

PYTESTER_KEY_PART = 'pytester-615'
"""Key part added only while the pytester plugin is loaded, so just those sessions retire #615 verdicts."""

XDIST_KEY_PART = 'xdist-668'
"""Key part added only to sessions whose gremlin runs load xdist themselves (plugin autoload disabled, #668).

Before #668 those runs had no xdist, so a test using ``worker_id`` or ``testrun_uid`` errored and was cached as ZAPPED.
Only those sessions miss once; every other session keeps its key.
"""

CONFIG_FILE_KEY_PART = 'config-file-951'
"""Key part added only to sessions that forward ``-c``/``--config-file`` to gremlin runs (#951).

Before #951 those runs read an auto-discovered config file instead of the ``-c`` file, so a verdict cached then may
differ from the one the runs now reach. Only those sessions miss once; sessions without ``-c`` keep their key.
"""


RerunBudget: TypeAlias = tuple[int, float]
"""``(reruns, reruns_delay)`` a gremlin run may use; see ``pytest_gremlins.rerun_options.session_rerun_budget``."""

NO_RERUNS: RerunBudget = (0, 0.0)
"""The budget of a run that never reruns a failing test: no reruns and no delay."""


def _never_loaded() -> bool:
    """Report that the plugin is not loaded; the default for caches opened outside a pytest session.

    Returns:
        Always ``False``, so the key carries no ``PYTESTER_KEY_PART`` or ``XDIST_KEY_PART``.
    """
    return False


def _effective_rerun_budget(rerun_budget: RerunBudget) -> RerunBudget:
    """Return ``rerun_budget`` reduced to what the runs actually do, so equal behavior keys equally.

    A non-positive count means no reruns, and a delay only applies before a rerun; a negative or
    ``-0.0`` delay waits no time. A NaN delay is kept: pytest-rerunfailures sleeps it, which raises, so it
    behaves like neither no delay nor any real one and keys as ``nan``.
    """
    reruns, reruns_delay = rerun_budget
    if reruns <= 0:
        return NO_RERUNS
    return reruns, 0.0 if reruns_delay <= 0 else float(reruns_delay)


MILLISECONDS_PER_SECOND = 1000

_C_INTEGER = re.compile(r'[ \t\n\v\f\r]*(?P<sign>[+-]?)(?P<digits>[0-9]+)')
_C_INT_MAX = 2**31 - 1
_C_INT_MAX_DIGITS = len(str(_C_INT_MAX))


def subprocess_optimize_level(environ: Mapping[str, str]) -> int:
    """The optimize level a gremlin subprocess launched with ``environ`` compiles under.

    The subprocess gets no ``-O`` flag, so only ``PYTHONOPTIMIZE`` applies, read as CPython reads it
    (``strtol`` over the whole string): unset or empty is 0, a value that is not a plain integer (trailing
    characters, ``_``, non-ASCII digits, overflow past a C ``int``) counts as 1, a negative value counts as 1,
    and levels above 2 compile like 2. Length does not matter: thousands of leading zeros still read as the
    number they spell, and the child interpreter starts normally either way.

    Args:
        environ: The environment the gremlin subprocess inherits.

    Returns:
        0, 1 or 2.
    """
    value = environ.get('PYTHONOPTIMIZE', '')
    if not value:
        return 0
    match = _C_INTEGER.fullmatch(value)
    if match is None:
        return 1
    return _level_from_digits(match['sign'], match['digits'].lstrip('0'))


def _level_from_digits(sign: str, significant_digits: str) -> int:
    """Return the level for a C integer given as a sign and digits without leading zeros.

    The digit count is checked before ``int`` runs, so a value of any length is read without tripping
    the interpreter's int/str conversion digit limit.
    """
    if len(significant_digits) > _C_INT_MAX_DIGITS:
        return 1
    level = int(significant_digits or '0')
    if level > _C_INT_MAX or (sign == '-' and level > 0):
        return 1
    return min(level, 2)


_STORED_TIMEOUT_FIELD = '_mutant_timeout'
"""Bookkeeping field holding the limit a verdict was reached under; stripped before a result is returned."""

_TIMEOUT_STATUS = 'timeout'


def _with_timeout(result: CachedGremlinResult, mutant_timeout: int | None) -> CachedGremlinResult:
    """Return a copy of ``result`` that also records the limit it was reached under."""
    stored: dict[str, object] = {**result, _STORED_TIMEOUT_FIELD: mutant_timeout}
    # cast: the dict was built from a CachedGremlinResult plus one bookkeeping field
    return cast('CachedGremlinResult', stored)


def stamped_row(result: CachedGremlinResult, mutant_timeout: int | None) -> CachedGremlinResult:
    """Return ``result`` as the cache stores it: with the timeout it was reached under, for the reuse rule."""
    return _with_timeout(result, mutant_timeout)


def _reusable_result(stored: CachedGremlinResult | None, mutant_timeout: int | None) -> CachedGremlinResult | None:
    """Return the stored verdict without bookkeeping if it still holds at ``mutant_timeout``, else None."""
    if stored is None:
        return None
    fields = dict(stored)
    stored_timeout = fields.pop(_STORED_TIMEOUT_FIELD, None)
    if not _holds_at_timeout(stored['status'], stored.get('execution_time_ms'), stored_timeout, mutant_timeout):
        return None
    # cast: the dict is the stored result without its bookkeeping field
    return cast('CachedGremlinResult', fields)


def _holds_at_timeout(
    status: str,
    execution_time_ms: float | None,
    stored_timeout: object,
    mutant_timeout: int | None,
) -> bool:
    """Whether a verdict reached under ``stored_timeout`` is the verdict a cold run at ``mutant_timeout`` reaches.

    The same limit always holds. At another limit only a non-TIMEOUT verdict that finished strictly inside the new
    limit holds; an elapsed time equal to the limit is a miss, and an unknown elapsed time is a miss.

    A TIMEOUT verdict is reused only at the identical limit. That is deliberate: reuse at another limit would
    need the unmutated confirmation run's time stored with the result, and exact-limit reuse is the conservative
    choice (#795).

    SAFETY: the stored ``execution_time_ms`` may be a total over reruns, so it is at least any single attempt's
    time. Comparing it strictly below the new limit therefore never reuses a verdict a cold run would not
    reach. If elapsed time ever became smaller than a single attempt's time, this rule would need revisiting.
    """
    if stored_timeout == mutant_timeout:
        return True
    if status == _TIMEOUT_STATUS or execution_time_ms is None or mutant_timeout is None:
        return False
    return execution_time_ms / MILLISECONDS_PER_SECOND < mutant_timeout


class IncrementalCache:
    """Coordinator for incremental analysis caching.

    Combines content hashing with result storage to implement the
    incremental analysis invalidation rules:

    - Source file modified: cache miss (re-run gremlins in that file)
    - Test file modified: cache miss (re-run gremlins covered by those tests)
    - New test added: cache miss (re-run gremlins the new test covers)
    - Test deleted: cache miss (re-run gremlins that test was zapping)
    - Nothing changed: cache hit (return cached results instantly)

    The cache key is composed of:
    - gremlin_id: Unique identifier for the mutation
    - source_hash: SHA-256 hash of the source file content
    - test_hashes: Combined hash of all test files covering this gremlin
    - mutant_timeout: not part of the key; stored with the verdict and checked on lookup (see below)
    - optimize_level: the optimize level the gremlin subprocess compiled under
    - rerun_budget: the ``(reruns, reruns_delay)`` the gremlin runs were allowed
    - rerun_settings: the other resolved rerun settings (backoff factor, filters, mode, exclusions, suite cap)
    - operators: ordered identities, only when the sequence differs from the built-in default
    - versions: ``CACHE_VERSION`` and operator-package versions (any change retires the whole cache)
    - PYTESTER_KEY_PART: present only while the session loads the pytester plugin (#891)
    - XDIST_KEY_PART: present only when gremlin runs load xdist themselves because autoload is disabled (#668)
    - CONFIG_FILE_KEY_PART: present only when the session forwards ``-c``/``--config-file`` to gremlin runs (#951)
    - RUNNER_FIDELITY_VERSION: execution-semantics marker, so verdicts from an older
      runner are recomputed once

    A verdict is reused at a different ``mutant_timeout`` only when the new limit cannot change it: a non-TIMEOUT
    verdict whose elapsed time is strictly below the new limit. A TIMEOUT verdict is reused only at the limit it was
    reached under, because its confirmation (the unmutated run fitting in half the limit) is not known to hold at
    another limit.

    Example:
        >>> from pathlib import Path
        >>> cache = IncrementalCache(Path('.gremlins_cache'))
        >>> cache.cache_result('example_3b5e_g001', 'src_hash', {'test_foo': 'hash'}, {'status': 'zapped'})
        >>> cache.get_cached_result('example_3b5e_g001', 'src_hash', {'test_foo': 'hash'})
        {'status': 'zapped'}
        >>> cache.close()
    """

    def __init__(
        self,
        cache_dir: Path,
        operators: Iterable[GremlinOperator] = (),
        project_root: Path | None = None,
        pytester_loaded: Callable[[], bool] = _never_loaded,
        *,
        loaded_conftests: Iterable[Path] = (),
        xdist_loader_loaded: Callable[[], bool] = _never_loaded,
        config_file_forwarded: bool = False,
    ) -> None:
        """Initialize the incremental cache.

        Args:
            cache_dir: Directory to store cache files.
            operators: The instantiated operators active for this run, in mutation order. Non-default sequences
                add their ordered identities to the key; the built-in default sequence keeps its existing key.
                Owning installed distributions are also part of the key.
            project_root: The pytest rootdir; an operator module under it is project code, so no distribution
                label is added. An operator keeps a stable key only when it is importable by its qualified name and
                an installed distribution owns its module. Every other operator, a conftest operator excepted,
                misses the cache on every run (#887 tracks restoring hits), and such a run writes no results, since
                no later run could read them.
            pytester_loaded: Reports whether the session loads the pytester plugin. It is asked each time a key is
                built, because a nested ``conftest.py`` can enable pytester after the cache opens.
            loaded_conftests: The ``conftest.py`` files the session has loaded when the cache opens. When an operator
                is defined in a conftest, all of them are hashed into the versions part of every key (#899). A
                conftest pytest loads later, during collection, is not included.
            xdist_loader_loaded: Reports whether gremlin runs load xdist themselves (plugin autoload disabled and
                xdist loaded in the session); such sessions add ``XDIST_KEY_PART`` (#668).
            config_file_forwarded: Whether gremlin runs are given the session's ``-c`` file; such sessions add
                ``CONFIG_FILE_KEY_PART`` (#951).
        """
        self._pytester_loaded = pytester_loaded
        self._xdist_loader_loaded = xdist_loader_loaded
        self._config_file_forwarded = config_file_forwarded
        self._cache_dir = cache_dir
        self._hasher = ContentHasher()
        self._store = ResultStore(cache_dir / 'results.db')
        self._store.delete_keys_not_ending_with(f':{RUNNER_FIDELITY_VERSION}')
        active_operators = tuple(operators)
        # Sequential gremlin IDs depend on operator order, even when supplier versions match.
        operator_identities = tuple(
            (type(operator).__module__, type(operator).__qualname__, operator.name) for operator in active_operators
        )
        self._operators_key_part = (
            ''
            if operator_identities == _DEFAULT_OPERATOR_IDENTITIES
            else f':ops={self._hasher.hash_string(json.dumps(operator_identities))}'
        )
        fingerprint = versions_fingerprint(active_operators, project_root, loaded_conftests)
        self._versions_hash = self._hasher.hash_string(fingerprint.text)
        self._writes_are_readable = fingerprint.writes_are_readable
        self._hits = 0
        self._misses = 0

    def _build_cache_key(
        self,
        gremlin_id: str,
        source_hash: str,
        test_hashes: dict[str, str],
        optimize_level: int = 0,
        *,
        rerun_budget: RerunBudget = NO_RERUNS,
        rerun_settings: str = '',
        key_suffix: str = '',
    ) -> str:
        """Build a cache key from gremlin and content hashes.

        The key incorporates:
        - gremlin_id: unique mutation identifier
        - source_hash: content hash of the source file
        - test_hashes: combined hash of all relevant test files (names AND hashes)
        - optimize_level: the optimize level the gremlin subprocess compiles under
        - rerun_budget: the reruns and rerun delay the gremlin runs were allowed
        - rerun_settings: the other resolved rerun settings the gremlin runs used

        Args:
            gremlin_id: Unique identifier for the gremlin.
            source_hash: SHA-256 hash of the source file.
            test_hashes: Mapping of test name to content hash.
            optimize_level: Optimize level of the gremlin subprocess; a different level is a miss.
            rerun_budget: ``(reruns, reruns_delay)`` the gremlin runs were allowed; a different budget is a miss
                even when it scales the timeout to the same value.
            rerun_settings: The other resolved rerun settings (backoff factor, filters, mode, exclusions, suite
                cap) the gremlin runs used; different settings are a miss.
            key_suffix: Extra key part for a run driven through :mod:`pytest_gremlins.api` (its selection digest and
                cache namespace). ``''`` leaves the key exactly as the command line writes it.

        Returns:
            A cache key string.
        """
        # Include both test names AND hashes for correct invalidation
        # Renaming a test file (same content) should invalidate the cache
        sorted_test_items = [f'{name}:{test_hashes[name]}' for name in sorted(test_hashes.keys())]
        combined_test_hash = self._hasher.hash_string('|'.join(sorted_test_items)) if sorted_test_items else 'no_tests'

        reruns, reruns_delay = _effective_rerun_budget(rerun_budget)
        pytester_part = f':{PYTESTER_KEY_PART}' if self._pytester_loaded() else ''
        xdist_part = f':{XDIST_KEY_PART}' if self._xdist_loader_loaded() else ''
        config_file_part = f':{CONFIG_FILE_KEY_PART}' if self._config_file_forwarded else ''
        suffix_part = f':{key_suffix}' if key_suffix else ''
        return (
            f'{gremlin_id}:{source_hash}:{combined_test_hash}'
            f':opt={optimize_level}:reruns={reruns}x{reruns_delay}:rr={rerun_settings}'
            f'{self._operators_key_part}:v={self._versions_hash}{pytester_part}{xdist_part}'
            f'{config_file_part}{suffix_part}:{RUNNER_FIDELITY_VERSION}'
        )

    def entry_key(
        self,
        identity: str,
        test_hashes: dict[str, str],
        optimize_level: int = 0,
        *,
        rerun_budget: RerunBudget = NO_RERUNS,
        rerun_settings: str = '',
        key_suffix: str = '',
    ) -> str:
        """Return the key an entry-reuse record is stored under: today's key without its project-source part.

        ``identity`` stands in for the gremlin id, which an edit renumbers, and ``test_hashes`` must leave out the
        project sources the record checks itself. Every other part, the versions and runner fidelity included, is
        the result key's own.
        """
        identity_digest = self._hasher.hash_string(identity)
        return self._build_cache_key(
            f'entry:{identity_digest}',
            'entry',
            test_hashes,
            optimize_level,
            rerun_budget=rerun_budget,
            rerun_settings=rerun_settings,
            key_suffix=key_suffix,
        )

    def store_reused_result(
        self,
        gremlin_id: str,
        source_hash: str,
        test_hashes: dict[str, str],
        result: CachedGremlinResult,
        mutant_timeout: int | None = None,
        *,
        optimize_level: int = 0,
        rerun_budget: RerunBudget = NO_RERUNS,
        rerun_settings: str = '',
        key_suffix: str = '',
    ) -> CachedGremlinResult | None:
        """Take a verdict entry reuse found as this lookup's hit, store it under today's key, and return it.

        The verdict is reused under the same timeout rule as a stored row; ``None`` means the rule rejects it and the
        lookup stays a miss. The stored row lets the next run of the same code hit without the record.
        """
        reusable = _reusable_result(result, mutant_timeout)
        if reusable is None:
            return None
        self._misses -= 1
        self._hits += 1
        self.cache_result_deferred(
            gremlin_id,
            source_hash,
            test_hashes,
            reusable,
            mutant_timeout,
            optimize_level=optimize_level,
            rerun_budget=rerun_budget,
            rerun_settings=rerun_settings,
            key_suffix=key_suffix,
        )
        return reusable

    def get_cached_result(
        self,
        gremlin_id: str,
        source_hash: str,
        test_hashes: dict[str, str],
        mutant_timeout: int | None = None,
        optimize_level: int = 0,
        *,
        rerun_budget: RerunBudget = NO_RERUNS,
        rerun_settings: str = '',
        key_suffix: str = '',
    ) -> CachedGremlinResult | None:
        """Retrieve a cached result if available.

        Returns None (cache miss) if:
        - No cached result exists for this gremlin
        - Source file content has changed
        - Any relevant test file content has changed
        - Tests have been added or removed

        Args:
            gremlin_id: Unique identifier for the gremlin.
            source_hash: Current SHA-256 hash of the source file.
            test_hashes: Current mapping of test name to content hash.
            mutant_timeout: Per-gremlin test timeout in seconds; a verdict reached under another limit is
                reused only if it still holds there.
            optimize_level: Optimize level of the gremlin subprocess; a different level is a miss.
            rerun_budget: ``(reruns, reruns_delay)`` of the run; a different budget is a miss.
            rerun_settings: The other resolved rerun settings of the run; different settings are a miss.
            key_suffix: Extra key part for an API run; ``''`` keeps the command-line key.

        Returns:
            Cached result dictionary, or None if cache miss.
        """
        cache_key = self._build_cache_key(
            gremlin_id,
            source_hash,
            test_hashes,
            optimize_level,
            rerun_budget=rerun_budget,
            rerun_settings=rerun_settings,
            key_suffix=key_suffix,
        )
        result = _reusable_result(self._store.get(cache_key), mutant_timeout)

        if result is None:
            self._misses += 1
        else:
            self._hits += 1

        return result

    def cache_result(
        self,
        gremlin_id: str,
        source_hash: str,
        test_hashes: dict[str, str],
        result: CachedGremlinResult,
        mutant_timeout: int | None = None,
        *,
        optimize_level: int = 0,
        rerun_budget: RerunBudget = NO_RERUNS,
        rerun_settings: str = '',
        key_suffix: str = '',
    ) -> None:
        """Cache a gremlin test result.

        The result is stored with a key that incorporates the gremlin ID
        and content hashes. Any change to source or test files will
        produce a different key, causing a cache miss.

        Args:
            gremlin_id: Unique identifier for the gremlin.
            source_hash: SHA-256 hash of the source file.
            test_hashes: Mapping of test name to content hash.
            result: The result dictionary to cache.
            mutant_timeout: Per-gremlin test timeout in seconds the result was reached under.
            optimize_level: Optimize level of the gremlin subprocess the result was reached under.
            rerun_budget: ``(reruns, reruns_delay)`` the result was reached under.
            rerun_settings: The other resolved rerun settings the result was reached under.
            key_suffix: Extra key part for an API run; ``''`` keeps the command-line key.
        """
        if not self._writes_are_readable:
            return
        cache_key = self._build_cache_key(
            gremlin_id,
            source_hash,
            test_hashes,
            optimize_level,
            rerun_budget=rerun_budget,
            rerun_settings=rerun_settings,
            key_suffix=key_suffix,
        )
        self._store.put(cache_key, _with_timeout(result, mutant_timeout))

    def cache_result_deferred(
        self,
        gremlin_id: str,
        source_hash: str,
        test_hashes: dict[str, str],
        result: CachedGremlinResult,
        mutant_timeout: int | None = None,
        *,
        optimize_level: int = 0,
        rerun_budget: RerunBudget = NO_RERUNS,
        rerun_settings: str = '',
        key_suffix: str = '',
    ) -> None:
        """Cache a gremlin test result without committing immediately.

        Results are batched and committed on flush() or close(). This is
        faster for bulk inserts during mutation testing runs.

        Args:
            gremlin_id: Unique identifier for the gremlin.
            source_hash: SHA-256 hash of the source file.
            test_hashes: Mapping of test name to content hash.
            result: The result dictionary to cache.
            mutant_timeout: Per-gremlin test timeout in seconds the result was reached under.
            optimize_level: Optimize level of the gremlin subprocess the result was reached under.
            rerun_budget: ``(reruns, reruns_delay)`` the result was reached under.
            rerun_settings: The other resolved rerun settings the result was reached under.
            key_suffix: Extra key part for an API run; ``''`` keeps the command-line key.
        """
        if not self._writes_are_readable:
            return
        cache_key = self._build_cache_key(
            gremlin_id,
            source_hash,
            test_hashes,
            optimize_level,
            rerun_budget=rerun_budget,
            rerun_settings=rerun_settings,
            key_suffix=key_suffix,
        )
        self._store.put_deferred(cache_key, _with_timeout(result, mutant_timeout))

    def flush(self) -> None:
        """Commit all pending deferred cache writes."""
        self._store.flush()

    def invalidate_file(self, file_prefix: str) -> None:
        """Invalidate all cached results for gremlins in a file.

        Removes all cache entries where the gremlin_id starts with
        the given prefix. Useful when a source file changes and all
        its gremlins need re-testing.

        Args:
            file_prefix: Prefix to match in gremlin IDs.
        """
        self._store.delete_by_prefix(f'{file_prefix}:')

    def prune_stale_sources(self, current_hashes: Mapping[str, AbstractSet[str]]) -> None:
        """Delete rows that an edit left unreadable, for the files in this run.

        A row whose gremlin id belongs to one of ``current_hashes`` but whose source-hash segment is not a current
        hash of its prefix can never hit again, so it is removed in one transaction. Rows of other files and
        rows with the current hash are untouched. Call this from the controller process only.

        Args:
            current_hashes: Maps each file's gremlin-id prefix (``{stem}_{path_hash}``) to the current source
                hashes of every file sharing that prefix (the path hash is short, so distinct files can collide).
        """
        self._store.prune_stale_source_hashes(current_hashes)

    def clear(self) -> None:
        """Remove all cached results."""
        self._store.clear()
        self._hits = 0
        self._misses = 0

    def get_stats(self) -> dict[str, int]:
        """Get cache statistics.

        Returns:
            Dictionary with hits, misses, and total_entries counts.
        """
        return {
            'hits': self._hits,
            'misses': self._misses,
            'total_entries': self._store.count(),
        }

    def close(self) -> None:
        """Close the cache and release resources."""
        self._store.close()

    def __enter__(self) -> IncrementalCache:
        """Context manager entry."""
        return self

    def __exit__(
        self,
        _exc_type: type[BaseException] | None,
        _exc_val: BaseException | None,
        _exc_tb: object,
    ) -> None:
        """Context manager exit - closes the cache."""
        self.close()
