"""Configuration loading for pytest-gremlins.

This module reads configuration from pyproject.toml [tool.pytest-gremlins]
section and provides sensible defaults when configuration is absent.
"""

from __future__ import annotations

from collections.abc import Callable
import configparser
from dataclasses import dataclass
import difflib
import importlib.metadata
import importlib.util
import logging
import os
from pathlib import Path
import re
import tomllib
from tomllib import TOMLDecodeError
from typing import (
    Any,
)

logger = logging.getLogger(__name__)

VALID_REPORT_FORMATS: frozenset[str] = frozenset({'console', 'html', 'json'})

# Every key load_config reads from [tool.pytest-gremlins]. The docs drift tests compare this set with
# docs/guide/configuration.md, so adding a key to the loader means adding it here and documenting it.
CONFIG_KEYS: frozenset[str] = frozenset(
    {
        'operators',
        'paths',
        'exclude',
        'workers',
        'cache',
        'report',
        'batch_size',
        'max_pardons',
        'max-pardons-pct',
        'min-completeness-pct',
        'coverage_timeout',
        'prescan_workers',
        'mutant_timeout',
    }
)


# subprocess.run overflows (OverflowError) above ~2.1M seconds; a day is far beyond any sane pre-scan.
MAX_TIMEOUT_SECONDS = 86_400

# Each pre-scan worker is a whole interpreter that imports the project and its tests, so the count is capped.
MAX_PRESCAN_WORKERS = 64
DEFAULT_PRESCAN_WORKERS = 1


@dataclass
class GremlinConfig:
    """Configuration for pytest-gremlins.

    All fields are optional and default to None, meaning the plugin
    will use CLI defaults or built-in defaults.

    Attributes:
        operators: List of mutation operator names to enable.
        paths: List of paths to scan for source files to mutate.
        exclude: List of glob patterns for files to exclude from mutation.
        workers: Number of parallel workers, "auto" for CPU count, or None.
        cache: Whether to enable incremental analysis cache.
        report: List of report formats (e.g. ["html", "json"]).
        batch_size: Number of gremlins per batch in batch mode.
        min_completeness_pct: Lowest percentage (0-100) of eligible gremlins that must reach a verdict, or None.
        coverage_timeout: Seconds the coverage pre-scan may run before it is abandoned.
        prescan_workers: Number of serial processes the coverage pre-scan is sharded across.
        mutant_timeout: Seconds one gremlin's test run may take before it is reported as a timeout.
    """

    operators: list[str] | None = None
    paths: list[str] | None = None
    exclude: list[str] | None = None
    workers: int | str | None = None
    cache: bool | None = None
    report: list[str] | None = None
    batch_size: int | None = None
    max_pardons_pct: float | None = None
    max_pardons: int | None = None
    min_completeness_pct: float | None = None
    coverage_timeout: int | None = None
    prescan_workers: int | None = None
    mutant_timeout: int | None = None


def _resolve_workers(value: int | str | None) -> int | None:
    """Resolve a workers value to an int, handling "auto" and validating range.

    Args:
        value: An integer, the string "auto", or None.

    Returns:
        Resolved integer worker count, or None if value is None.

    Raises:
        ValueError: If value is a non-"auto" string or a non-positive integer.
    """
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(  # noqa: TRY004 — config validation uses ValueError consistently
            f'Invalid workers value {value!r}. '
            f'Use a positive integer (e.g. workers = 4) or "auto" to match your CPU count.'
        )
    if isinstance(value, str):
        if value == 'auto':
            return os.cpu_count() or 4
        raise ValueError(
            f'Invalid workers value {value!r}. '
            f'Use a positive integer (e.g. workers = 4) or "auto" to match your CPU count.'
        )
    if not isinstance(value, int):
        raise ValueError(  # noqa: TRY004 — config validation uses ValueError consistently
            f'Invalid workers value {value!r}. '
            f'Use a positive integer (e.g. workers = 4) or "auto" to match your CPU count.'
        )
    if value <= 0:
        raise ValueError(
            f'Invalid workers value {value!r}. '
            f'Use a positive integer (e.g. workers = 4) or "auto" to match your CPU count.'
        )
    return value


def _read_prescan_workers(tool_config: dict[str, object], pyproject_path: Path) -> int | None:
    """Return ``tool_config['prescan_workers']`` as a count in 1..MAX_PRESCAN_WORKERS, or None when absent.

    Raises:
        ValueError: If the value is not an integer in that range, naming the key and the value.
    """
    raw = tool_config.get('prescan_workers')
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 < raw <= MAX_PRESCAN_WORKERS:
        logger.warning('Invalid prescan_workers in %s: expected positive integer, got %r', pyproject_path, raw)
        raise ValueError(
            f'[tool.pytest-gremlins].prescan_workers must be a positive integer no greater than '
            f'{MAX_PRESCAN_WORKERS} (e.g. prescan_workers = 4), got {raw!r}'
        )
    return raw


def _read_timeout_seconds(tool_config: dict[str, object], key: str, example: int, pyproject_path: Path) -> int | None:
    """Return ``tool_config[key]`` as whole seconds in 1..MAX, or None when the key is absent.

    Raises:
        ValueError: If the value is not an integer in that range, naming the key and the value.
    """
    raw = tool_config.get(key)
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 < raw <= MAX_TIMEOUT_SECONDS:
        logger.warning('Invalid %s in %s: expected positive integer, got %r', key, pyproject_path, raw)
        raise ValueError(
            f'[tool.pytest-gremlins].{key} must be a positive integer number of seconds '
            f'no greater than {MAX_TIMEOUT_SECONDS} (e.g. {key} = {example}), got {raw!r}'
        )
    return raw


TomlTable = dict[str, Any]  # any: a TOML table is read before any key or value is validated

_NORMALIZED_KEYS: dict[str, str] = {key.replace('-', '_'): key for key in CONFIG_KEYS}


def _normalize_keys(tool_config: dict[str, object], on_warning: Callable[[str], None]) -> TomlTable:
    """Return the section keyed by underscore spelling, warning about unknown keys.

    Every key is accepted with hyphens or underscores. An unknown key is reported through
    ``on_warning`` with the closest valid key, and left out of the result.

    Raises:
        ValueError: If one key is given in both spellings.
    """
    settings: TomlTable = {}
    spelled_as: dict[str, str] = {}
    for key, value in tool_config.items():
        underscored = key.replace('-', '_')
        if underscored not in _NORMALIZED_KEYS:
            on_warning(_unknown_key_message(key, underscored))
            continue
        if underscored in spelled_as:
            raise ValueError(
                f'[tool.pytest-gremlins] sets both {spelled_as[underscored]!r} and {key!r}, which are '
                f'the same key. Use only one.'
            )
        spelled_as[underscored] = key
        settings[underscored] = value
    return settings


def _unknown_key_message(key: str, underscored: str) -> str:
    closest = difflib.get_close_matches(underscored, sorted(_NORMALIZED_KEYS), n=1)
    if closest:
        return (
            f"[tool.pytest-gremlins] has unknown key {key!r} (ignored); did you mean '{_NORMALIZED_KEYS[closest[0]]}'?"
        )
    return f'[tool.pytest-gremlins] has unknown key {key!r} (ignored); valid keys: {", ".join(sorted(CONFIG_KEYS))}'


def _read_string_list(settings: dict[str, object], key: str, example: str) -> list[str] | None:
    """Return ``settings[key]`` as a list of non-empty strings, or None when the key is absent.

    Raises:
        ValueError: If the value is not a list of non-empty strings, naming the key and the value.
    """
    raw = settings.get(key)
    if raw is None:
        return None
    if isinstance(raw, str):
        raise ValueError(  # noqa: TRY004 — config validation uses ValueError consistently
            f'[tool.pytest-gremlins].{key} must be a list of strings (e.g. {key} = {example}); '
            f'use a list, not a bare string, got {raw!r}'
        )
    if not isinstance(raw, list) or not all(isinstance(item, str) and item for item in raw):
        raise ValueError(
            f'[tool.pytest-gremlins].{key} must be a list of strings (e.g. {key} = {example}), got {raw!r}'
        )
    return list(raw)


def _check_operator_names(names: list[str], source: str = '[tool.pytest-gremlins].operators') -> None:
    """Raise ValueError naming the first operator that is not registered, listing the valid ones.

    Args:
        names: Operator names to check against the default registry.
        source: Where the names came from (a TOML key or a CLI flag), used in the error message.
    """
    from pytest_gremlins.instrumentation.transformer import (  # noqa: PLC0415 — avoids an import cycle
        get_default_registry,
    )

    valid = sorted(get_default_registry().available())
    for name in names:
        if name not in valid:
            raise ValueError(f'{source} has unknown operator {name!r}. Valid operators: {", ".join(valid)}')


def _split_cli_list(raw: str) -> list[str]:
    """Split a comma-separated CLI value into trimmed entries, dropping empty ones.

    A trailing comma is legitimate (the pre-commit recipe builds one), so empty entries are dropped. A value made
    only of commas keeps its empty entries, as it did before validation existed.

    Args:
        raw: The raw option value, such as ``'comparison, boolean'``.

    Returns:
        The non-empty entries with surrounding whitespace removed.
    """
    entries = [entry.strip() for entry in raw.split(',')]
    return [entry for entry in entries if entry] or entries


def _read_workers(tool_config: TomlTable, pyproject_path: Path) -> int | str | None:
    """Return the raw ``workers`` value after validating it; ``"auto"`` stays a str and resolves in merge_configs."""
    workers_raw = tool_config.get('workers')
    try:
        _resolve_workers(workers_raw)
    except ValueError:
        logger.warning('Invalid workers in %s: got %r', pyproject_path, workers_raw)
        raise
    return workers_raw if isinstance(workers_raw, (int, str)) else None


def _read_batch_size(tool_config: TomlTable, pyproject_path: Path) -> int | None:
    """Return ``batch_size`` as a positive integer, or None when the key is absent.

    Raises:
        ValueError: If the value is not a positive integer.
    """
    raw = tool_config.get('batch_size')
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        logger.warning('Invalid batch_size in %s: expected positive integer, got %r', pyproject_path, raw)
        raise ValueError(
            f'[tool.pytest-gremlins].batch_size must be a positive integer (e.g. batch_size = 50), got {raw!r}'
        )
    return raw


def _read_cache(tool_config: TomlTable, pyproject_path: Path) -> bool | None:
    """Return ``cache`` as a boolean, or None when the key is absent.

    Raises:
        ValueError: If the value is not a boolean.
    """
    raw = tool_config.get('cache')
    if raw is not None and not isinstance(raw, bool):
        logger.warning('Invalid cache in %s: expected boolean, got %r', pyproject_path, raw)
        raise ValueError(f'[tool.pytest-gremlins].cache must be a boolean (e.g. cache = true), got {raw!r}')
    return raw


def _report_type_error(raw: object) -> ValueError:
    return ValueError(
        f'[tool.pytest-gremlins].report must be a string or list of strings '
        f'(e.g. report = "html" or report = ["html", "json"]), got {raw!r}'
    )


def _split_report_formats(raw: object, pyproject_path: Path) -> list[str]:
    """Return the stripped format names of a comma-separated string or a list of strings."""
    if isinstance(raw, str):
        return [fmt.strip() for fmt in raw.split(',')]
    if not isinstance(raw, list):
        logger.warning('Invalid report in %s: expected string or list, got %r', pyproject_path, raw)
        raise _report_type_error(raw)
    if not all(isinstance(fmt, str) for fmt in raw):
        logger.warning('Invalid report in %s: expected list of strings, got %r', pyproject_path, raw)
        raise _report_type_error(raw)
    return [fmt.strip() for fmt in raw]


def _read_report(tool_config: TomlTable, pyproject_path: Path) -> list[str] | None:
    """Return ``report`` as a deduplicated list of valid formats, or None when the key is absent.

    Raises:
        ValueError: If the value has the wrong type, holds no format, or names an unknown format.
    """
    raw = tool_config.get('report')
    if raw is None:
        return None
    formats = list(dict.fromkeys(fmt for fmt in _split_report_formats(raw, pyproject_path) if fmt))
    if not formats:
        raise ValueError(
            '[tool.pytest-gremlins].report must contain at least one valid format '
            f'(e.g. report = "html"). Valid formats: {sorted(VALID_REPORT_FORMATS)}'
        )
    invalid = set(formats) - VALID_REPORT_FORMATS
    if invalid:
        raise ValueError(f'Unknown report format(s): {sorted(invalid)}. Valid formats: {sorted(VALID_REPORT_FORMATS)}')
    return formats


def _read_max_pardons_pct(tool_config: TomlTable, pyproject_path: Path) -> float | None:
    """Return ``max_pardons_pct`` as a number in [0, 100], or None when the key is absent.

    Raises:
        ValueError: If the value is not a number, or is outside 0..100.
    """
    raw = tool_config.get('max_pardons_pct')
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        logger.warning('Invalid max-pardons-pct in %s: expected float in [0, 100], got %r', pyproject_path, raw)
        raise ValueError(  # noqa: TRY004 — config validation uses ValueError consistently
            f'[tool.pytest-gremlins].max-pardons-pct must be a number between 0 and 100 '
            f'(e.g. max-pardons-pct = 5.0), got {raw!r}'
        )
    if not (0 <= raw <= 100):  # noqa: PLR2004
        logger.warning('Invalid max-pardons-pct in %s: expected float in [0, 100], got %r', pyproject_path, raw)
        raise ValueError(
            f'[tool.pytest-gremlins].max-pardons-pct must be between 0 and 100 '
            f'(e.g. max-pardons-pct = 5.0), got {raw!r}'
        )
    return raw


def _read_min_completeness_pct(tool_config: TomlTable, pyproject_path: Path) -> float | None:
    """Return ``min_completeness_pct`` as a number in [0, 100], or None when the key is absent.

    Raises:
        ValueError: If the value is not a number, or is outside 0..100 (``nan`` included).
    """
    raw = tool_config.get('min_completeness_pct')
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        logger.warning('Invalid min-completeness-pct in %s: expected float in [0, 100], got %r', pyproject_path, raw)
        raise ValueError(  # noqa: TRY004 — config validation uses ValueError consistently
            f'[tool.pytest-gremlins].min-completeness-pct must be a number between 0 and 100 '
            f'(e.g. min-completeness-pct = 95), got {raw!r}'
        )
    if not (0 <= raw <= 100):  # noqa: PLR2004
        logger.warning('Invalid min-completeness-pct in %s: expected float in [0, 100], got %r', pyproject_path, raw)
        raise ValueError(
            f'[tool.pytest-gremlins].min-completeness-pct must be between 0 and 100 '
            f'(e.g. min-completeness-pct = 95), got {raw!r}'
        )
    return raw


def _read_max_pardons(tool_config: TomlTable, pyproject_path: Path) -> int | None:
    """Return ``max_pardons`` as a non-negative integer, or None when the key is absent.

    Raises:
        ValueError: If the value is not a non-negative integer.
    """
    raw = tool_config.get('max_pardons')
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int):
        logger.warning('Invalid max_pardons in %s: expected non-negative integer, got %r', pyproject_path, raw)
        raise ValueError(  # noqa: TRY004 — config validation uses ValueError consistently
            f'[tool.pytest-gremlins].max_pardons must be a non-negative integer (e.g. max_pardons = 5), got {raw!r}'
        )
    if raw < 0:
        logger.warning('Invalid max_pardons in %s: expected non-negative integer, got %r', pyproject_path, raw)
        raise ValueError(f'[tool.pytest-gremlins].max_pardons must be >= 0 (e.g. max_pardons = 5), got {raw!r}')
    return raw


def _read_operators(
    tool_config: TomlTable, on_warning: Callable[[str], None], *, warn_when_empty: bool
) -> list[str] | None:
    """Return ``operators`` as a list of registered names, or None when the key is absent.

    An empty list keeps meaning "all operators", and says so through ``on_warning`` unless ``warn_when_empty`` is
    False (the command line names the operators, so the empty list is not what the run uses).
    """
    operators = _read_string_list(tool_config, 'operators', '["comparison", "boundary"]')
    if operators is None:
        return None
    if not operators and warn_when_empty:
        on_warning(
            '[tool.pytest-gremlins].operators is empty, which runs all operators. '
            'To run only some, name them (e.g. operators = ["comparison", "boundary"]); '
            'to run all operators, remove the key.'
        )
    _check_operator_names(operators)
    return operators


def _read_section(pyproject_content: TomlTable) -> TomlTable:
    """Return the ``[tool.pytest-gremlins]`` table, or an empty dict when it is absent.

    Raises:
        ValueError: If ``tool`` or ``tool.pytest-gremlins`` exists but is not a table.
    """
    tool = pyproject_content.get('tool', {})
    if not isinstance(tool, dict):
        raise ValueError(f'[tool] must be a table of settings, got {tool!r}')  # noqa: TRY004
    section = tool.get('pytest-gremlins', {})
    if not isinstance(section, dict):
        raise ValueError(f'[tool.pytest-gremlins] must be a table of settings, got {section!r}')  # noqa: TRY004
    return section


def load_config(
    rootdir: Path, on_warning: Callable[[str], None] | None = None, *, warn_when_operators_empty: bool = True
) -> GremlinConfig:
    """Load configuration from pyproject.toml.

    Reads the [tool.pytest-gremlins] section from pyproject.toml in the
    given directory. Returns default configuration if the file or section
    does not exist.

    Args:
        rootdir: Directory containing pyproject.toml.
        on_warning: Receives one message per unknown key, and one for an empty ``operators`` list.
            Defaults to ``logging``.
        warn_when_operators_empty: Set False when the command line overrides ``operators``, so an empty list in
            the file is not what the run uses and the warning would be false.

    Returns:
        GremlinConfig with values from pyproject.toml or defaults.

    Raises:
        ValueError: If a value has the wrong type or shape, or a key is given in both spellings.
    """
    pyproject_path = rootdir / 'pyproject.toml'

    if not pyproject_path.exists():
        return GremlinConfig()

    try:
        with pyproject_path.open('rb') as f:
            pyproject_content = tomllib.load(f)
    except TOMLDecodeError:
        logger.warning('Skipping gremlin config: malformed TOML in %s', pyproject_path)
        return GremlinConfig()

    warn = on_warning or logger.warning
    tool_config = _normalize_keys(_read_section(pyproject_content), warn)

    workers = _read_workers(tool_config, pyproject_path)
    batch_size = _read_batch_size(tool_config, pyproject_path)
    coverage_timeout = _read_timeout_seconds(tool_config, 'coverage_timeout', 300, pyproject_path)
    prescan_workers = _read_prescan_workers(tool_config, pyproject_path)
    mutant_timeout = _read_timeout_seconds(tool_config, 'mutant_timeout', 120, pyproject_path)
    cache = _read_cache(tool_config, pyproject_path)
    report = _read_report(tool_config, pyproject_path)
    max_pardons_pct = _read_max_pardons_pct(tool_config, pyproject_path)
    max_pardons = _read_max_pardons(tool_config, pyproject_path)
    min_completeness_pct = _read_min_completeness_pct(tool_config, pyproject_path)
    operators = _read_operators(tool_config, warn, warn_when_empty=warn_when_operators_empty)
    paths = _read_string_list(tool_config, 'paths', '["src"]')
    exclude = _read_string_list(tool_config, 'exclude', '["tests/*"]')

    return GremlinConfig(
        operators=operators,
        paths=paths,
        exclude=exclude,
        workers=workers,
        cache=cache,
        report=report,
        batch_size=batch_size,
        max_pardons_pct=max_pardons_pct,
        max_pardons=max_pardons,
        min_completeness_pct=min_completeness_pct,
        coverage_timeout=coverage_timeout,
        prescan_workers=prescan_workers,
        mutant_timeout=mutant_timeout,
    )


def _collect_setuptools_candidates(setuptools_config: dict[str, object]) -> list[str]:
    """Extract candidate source paths from setuptools configuration.

    Args:
        setuptools_config: The parsed [tool.setuptools] dictionary.

    Returns:
        List of candidate path strings (not yet validated against disk).
    """
    candidates: list[str] = []

    packages = setuptools_config.get('packages')
    if isinstance(packages, list):
        candidates.extend(pkg.split('.')[0] for pkg in packages)
    elif isinstance(packages, dict):
        find_config = packages.get('find', {})
        if isinstance(find_config, dict):
            where = find_config.get('where')
            if isinstance(where, list):
                candidates.extend(where)
            elif isinstance(where, str):
                candidates.append(where)

    package_dir = setuptools_config.get('package-dir')
    if isinstance(package_dir, dict):
        candidates.extend(v for v in package_dir.values() if v)

    return candidates


def discover_source_paths(rootdir: Path) -> list[Path]:
    """Discover source paths from setuptools packaging metadata in pyproject.toml.

    Reads setuptools configuration as a fallback when [tool.pytest-gremlins].paths
    is not configured. Checks three locations in order:

    1. ``[tool.setuptools].packages`` -- explicit package list
    2. ``[tool.setuptools].package-dir`` -- directory mapping values
    3. ``[tool.setuptools.packages.find].where`` -- find-packages search roots

    Only paths that exist on disk are returned. Duplicates are removed while
    preserving discovery order.

    Args:
        rootdir: Directory containing pyproject.toml.

    Returns:
        List of discovered source paths, or empty list if none found.

    Examples:
        >>> from pathlib import Path
        >>> discover_source_paths(Path('/nonexistent'))
        []
    """
    pyproject_path = rootdir / 'pyproject.toml'

    if not pyproject_path.exists():
        return []

    try:
        with pyproject_path.open('rb') as f:
            pyproject_content = tomllib.load(f)
    except TOMLDecodeError:
        logger.warning('Skipping source path discovery: malformed TOML in %s', pyproject_path)
        return []

    setuptools_config = pyproject_content.get('tool', {}).get('setuptools', {})
    if not setuptools_config:
        return []

    candidates = _collect_setuptools_candidates(setuptools_config)

    seen: set[str] = set()
    validated_paths: list[Path] = []
    for candidate in candidates:
        if candidate not in seen and (rootdir / candidate).is_dir():
            seen.add(candidate)
            validated_paths.append(Path(candidate))

    return validated_paths


def discover_by_project_name(rootdir: Path) -> list[Path]:
    """Discover source path from [project].name in pyproject.toml.

    Normalizes the project name (replace - and . with _, lowercase), then checks:

    1. ``rootdir / normalized_name`` (e.g. ``my_package/``)
    2. ``rootdir / 'src' / normalized_name`` (e.g. ``src/my_package/``)

    Returns the first candidate that exists and contains ``__init__.py``, or ``[]``.

    Args:
        rootdir: Directory containing pyproject.toml.

    Returns:
        List with one discovered Path, or empty list if none found.

    Examples:
        >>> from pathlib import Path
        >>> discover_by_project_name(Path('/nonexistent'))
        []
    """
    pyproject_path = rootdir / 'pyproject.toml'

    if not pyproject_path.exists():
        return []

    try:
        with pyproject_path.open('rb') as f:
            pyproject_content = tomllib.load(f)
    except TOMLDecodeError:
        return []

    name = pyproject_content.get('project', {}).get('name')
    if not isinstance(name, str) or not name:
        return []

    normalized = re.sub(r'[-.]', '_', name).lower()

    candidates = [
        rootdir / normalized,
        rootdir / 'src' / normalized,
    ]
    for candidate in candidates:
        if (candidate / '__init__.py').exists():
            return [candidate.relative_to(rootdir)]

    return []


def discover_by_setup_cfg(rootdir: Path) -> list[Path]:
    """Discover source paths from setup.cfg.

    Reads:

    - ``[options].packages`` (comma-separated package names)
    - ``[options.packages.find].where`` (directory to search)

    Only returns paths that exist on disk. Returns ``[]`` if setup.cfg is
    absent or cannot be parsed.

    Args:
        rootdir: Directory that may contain setup.cfg.

    Returns:
        List of discovered paths that exist on disk.

    Examples:
        >>> from pathlib import Path
        >>> discover_by_setup_cfg(Path('/nonexistent'))
        []
    """
    setup_cfg_path = rootdir / 'setup.cfg'

    if not setup_cfg_path.exists():
        return []

    parser = configparser.ConfigParser()
    try:
        parser.read(setup_cfg_path)
    except Exception:
        return []

    candidates: list[str] = []

    if parser.has_option('options', 'packages'):
        raw = parser.get('options', 'packages')
        candidates.extend(pkg.strip() for pkg in raw.split(',') if pkg.strip())

    if parser.has_option('options.packages.find', 'where'):
        where = parser.get('options.packages.find', 'where').strip()
        if where:
            candidates.append(where)

    seen: set[str] = set()
    validated: list[Path] = []
    for candidate in candidates:
        if candidate not in seen and (rootdir / candidate).is_dir():
            seen.add(candidate)
            validated.append(Path(candidate))

    return validated


def _packages_distributions() -> dict[str, list[str]]:
    """Return importlib.metadata.packages_distributions().

    Isolated into its own function so tests can monkeypatch it without
    patching deep into importlib internals.

    Returns:
        Mapping of top-level package name to list of distribution names.
    """
    return dict(importlib.metadata.packages_distributions())


def discover_by_importlib_metadata(rootdir: Path) -> list[Path]:
    """Discover source paths from installed package metadata.

    Uses ``importlib.metadata.packages_distributions()`` to map package names
    to installed distributions, then filters to packages whose top-level
    ``__init__.py`` lives under ``rootdir``.

    Returns ``[]`` on any failure (package not found, missing metadata, etc.).

    Args:
        rootdir: The project root to search within.

    Returns:
        List of relative paths for packages found under rootdir.

    Examples:
        >>> from pathlib import Path
        >>> discover_by_importlib_metadata(Path('/nonexistent'))
        []
    """
    try:
        pkg_map = _packages_distributions()
    except Exception:
        return []

    discovered: list[Path] = []
    seen: set[str] = set()

    for pkg_name in pkg_map:
        try:
            spec = importlib.util.find_spec(pkg_name)
        except Exception:
            logger.debug('Skipping package %r: find_spec raised', pkg_name)
            continue

        if spec is None or spec.origin is None:
            continue

        origin = Path(spec.origin)
        try:
            rel = origin.relative_to(rootdir)
        except ValueError:
            continue

        top_level = rel.parts[0]
        if top_level.startswith('.'):
            continue
        if top_level not in seen:
            seen.add(top_level)
            discovered.append(Path(top_level))

    return discovered


def merge_configs(
    file_config: GremlinConfig,
    *,
    cli_operators: str | None = None,
    cli_targets: str | None = None,
    cli_exclude: list[str] | None = None,
    cli_workers: int | None = None,
    cli_cache: bool | None = None,
    cli_report: list[str] | None = None,
    cli_batch_size: int | None = None,
    cli_max_pardons_pct: float | None = None,
    cli_max_pardons: int | None = None,
    cli_min_completeness_pct: float | None = None,
    cli_coverage_timeout: int | None = None,
    cli_prescan_workers: int | None = None,
    cli_mutant_timeout: int | None = None,
) -> GremlinConfig:
    """Merge CLI arguments with file configuration.

    CLI arguments take precedence over pyproject.toml configuration.
    Empty strings are treated as not provided. Every ``cli_*`` argument is keyword-only.

    Args:
        file_config: Configuration loaded from pyproject.toml.
        cli_operators: Comma-separated operator names from CLI (--gremlin-operators).
        cli_targets: Comma-separated target paths from CLI (--gremlin-targets).
        cli_exclude: Glob patterns from CLI (--gremlin-exclude, repeatable).
        cli_workers: Worker count from CLI (--gremlin-workers), already resolved to int.
        cli_cache: Cache flag from CLI (--gremlin-cache).
        cli_report: Report format list from CLI (--gremlin-report).
        cli_batch_size: Batch size from CLI (--gremlin-batch-size).
        cli_max_pardons_pct: Max pardoned % from CLI (--gremlin-max-pardons-pct).
        cli_max_pardons: Max absolute pardon count from CLI (--max-pardons).
        cli_min_completeness_pct: Lowest completeness percentage from CLI (--gremlin-min-completeness-pct).
        cli_coverage_timeout: Pre-scan timeout in seconds from CLI (--gremlin-coverage-timeout).
        cli_prescan_workers: Pre-scan shard count from CLI (--gremlin-prescan-workers).
        cli_mutant_timeout: Per-gremlin test timeout in seconds from CLI (--gremlin-mutant-timeout).

    Returns:
        GremlinConfig with CLI values overriding file config where provided.

    Raises:
        ValueError: If ``cli_operators`` names an unregistered operator.
    """
    operators: list[str] | None = None
    if cli_operators is not None and cli_operators.strip():
        operators = _split_cli_list(cli_operators)
        _check_operator_names([name for name in operators if name], '--gremlin-operators')
    elif file_config.operators is not None:
        operators = file_config.operators

    paths: list[str] | None = None
    if cli_targets is not None and cli_targets.strip():
        paths = _split_cli_list(cli_targets)
    elif file_config.paths is not None:
        paths = file_config.paths

    exclude: list[str] | None = cli_exclude if cli_exclude is not None else file_config.exclude

    workers: int | None = cli_workers if cli_workers is not None else _resolve_workers(file_config.workers)
    cache: bool | None = cli_cache if cli_cache is not None else file_config.cache
    report: list[str] | None = cli_report if cli_report is not None else file_config.report
    batch_size: int | None = cli_batch_size if cli_batch_size is not None else file_config.batch_size
    max_pardons_pct: float | None = (
        cli_max_pardons_pct if cli_max_pardons_pct is not None else file_config.max_pardons_pct
    )
    max_pardons: int | None = cli_max_pardons if cli_max_pardons is not None else file_config.max_pardons
    min_completeness_pct: float | None = (
        cli_min_completeness_pct if cli_min_completeness_pct is not None else file_config.min_completeness_pct
    )
    coverage_timeout: int | None = (
        cli_coverage_timeout if cli_coverage_timeout is not None else file_config.coverage_timeout
    )
    prescan_workers: int | None = (
        cli_prescan_workers if cli_prescan_workers is not None else file_config.prescan_workers
    )
    mutant_timeout: int | None = cli_mutant_timeout if cli_mutant_timeout is not None else file_config.mutant_timeout

    return GremlinConfig(
        operators=operators,
        paths=paths,
        exclude=exclude,
        workers=workers,
        cache=cache,
        report=report,
        batch_size=batch_size,
        max_pardons_pct=max_pardons_pct,
        max_pardons=max_pardons,
        min_completeness_pct=min_completeness_pct,
        coverage_timeout=coverage_timeout,
        prescan_workers=prescan_workers,
        mutant_timeout=mutant_timeout,
    )
