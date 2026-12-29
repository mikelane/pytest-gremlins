# Cache Module

The cache module implements **incremental analysis**, the third pillar of pytest-gremlins' speed
strategy. Results are cached keyed by content hashes, allowing unchanged code/tests to be skipped
on subsequent runs.

## Overview

Traditional mutation testing runs all gremlins every time:

```text
Run 1: 1000 gremlins tested (5 minutes)
Run 2: 1000 gremlins tested (5 minutes)  # No changes
Run 3: 1000 gremlins tested (5 minutes)  # 1 file changed
```

Incremental analysis skips unchanged code:

```text
Run 1: 1000 gremlins tested (5 minutes)
Run 2: 0 gremlins tested (0 seconds)     # Cache hit
Run 3: 10 gremlins tested (30 seconds)   # Only changed file
```

## Module Exports

```python
from pytest_gremlins.cache import (
    CachedGremlinResult,  # TypedDict for cached result shape
    ContentHasher,        # SHA-256 content hashing
    IncrementalCache,     # Cache coordinator
    ResultStore,          # SQLite-backed result cache
)
```

---

## ContentHasher

Produces deterministic SHA-256 hashes for files and strings.

::: pytest_gremlins.cache.hasher.ContentHasher
    options:
      show_root_heading: true
      show_source: true

### ContentHasher Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `hash_string(content)` | `str` | Hash a string (64 hex chars) |
| `hash_file(path)` | `str` | Hash a file's content |
| `hash_bytes(content)` | `str` | Hash raw bytes (the digest `hash_file` gives a file holding them) |
| `hash_files(paths)` | `dict[str, str]` | Hash multiple files |
| `hash_combined(hashes)` | `str` | Combine multiple hashes |

### Helper modules under the test root

A test's verdict can depend on code the test file never names: a fixture module loaded through `pytest_plugins`, a
helper that a test or a `conftest.py` imports, or a helper defined inside another test file. The cache key covers all
three.

**Helper modules.** pytest-gremlins hashes every Python file under the test root that is not a test file into the cache
key of each test file there. The test root is the top-level directory under the pytest rootdir that holds the test file
(for example `tests/`). A test file that sits directly in the rootdir has no directory to sweep, so only the `.py` files
beside it count. A file is a test file when its name matches the `python_files` setting (default `test_*.py` and
`*_test.py`); that is decided by the name alone, never by what pytest collected in the run. So a test file has the same
key whether you run it alone or with the whole suite. `conftest.py` files (hashed separately along the path to each
test) and `__pycache__` are skipped.

The trade-off is coarse on purpose: **editing any helper under the test root re-runs gremlins for every test file
under that root.** The cost is extra misses after a helper edit. Python files outside the test root count only
when something reaches them through imports, or when a reached file holds an import the walk cannot name (see
[Imported source files](#imported-source-files)).

**Imported test files.** Other test files that a test, or a `conftest.py` on its path, imports are hashed into its key
too, so editing `make()` in `tests/test_b.py` re-runs the gremlins of a `tests/test_a.py` that imports it.
pytest-gremlins reads each file's `import x`, `from x import y` and relative imports with `ast`, resolves them to `.py`
files under the test root, and follows them transitively (import cycles are safe). A module named in a module-level
`pytest_plugins` assignment (a string, or a list or tuple of strings) counts as an import, so a test-named fixture
module loaded that way is in the key. An absolute import is looked up from rootdir, from each directory between the
importing file and rootdir, and from each `pythonpath` entry in your pytest ini (resolved against rootdir). Source with
a byte-order mark or a `coding:` declaration is read correctly. A file that cannot be parsed widens the key as [Imported
source files](#imported-source-files) describes. A test file that nothing imports does not affect other files' keys,
unless a reached file imports a computed module name (see [Imported source files](#imported-source-files)).

### Imported source files

<!-- cspell:ignore pyvenv fromlist importorskip monkeypatch syspath -->

A verdict also depends on the project code the mutated file and its tests import: a constant the mutated comparison
reads, a function the test calls to build its input, a package `__init__.py` that sets a value. Since
[#1302](https://github.com/mikelane/pytest-gremlins/issues/1302) the key covers every **project file** reachable through
static imports, followed transitively, from:

- the covering test files,
- the mutated file,
- the `conftest.py` files on each test's path, and
- the helper modules the test-root sweep above finds, whether or not anything imports them.

A project file is a `.py` file under the rootdir that is not in a virtual environment (a directory holding
`pyvenv.cfg`), `site-packages`, `dist-packages` or `__pycache__`, or a `.py` file the coverage pre-scan loaded from
outside the standard library, `site-packages`, `dist-packages` and pytest-gremlins itself (see below). A file inside a
virtual environment also counts when an import names it from outside, as `from env.limits import ALLOW` does, and so
does what an import finds behind a link to an environment (`app.current.limits`); the rest of that environment does
not. A project file counts whether or not it is a target, so editing a module outside `--gremlin-targets` re-runs the
gremlins that depend on it. Importing `pkg.sub.mod` also reaches `pkg/__init__.py` and `pkg/sub/__init__.py`. When a
name could resolve to several files, all of them count. Deleting or renaming a reached file changes the key too, and so
does making it unreadable.

An absolute import is looked up from rootdir, from each directory between the importing file and rootdir, from each ini
`pythonpath` entry, and from every `sys.path` entry under the rootdir when pytest was configured. That last set holds
`PYTHONPATH` and the directory a path-style editable install's `.pth` file adds, so a `src/` layout resolves through the
ini `pythonpath`, `PYTHONPATH` or an editable install alike. For a finder-style editable install (setuptools, hatchling
and others map a top-level name with a `sys.meta_path` finder), each finder the install added is asked where the
top-level name lives, and its submodules are looked up in the directory the finder names, even when that directory has
another name (a setuptools `package-dir` such as `{"pkg" = "lib"}`). A finder is asked the way the import system asks
it, with the name, no parent path and no target. When it raises, the file whose import asked counts as one that may
change where imports resolve (see below): with a pre-scan, every file of that name under the rootdir is in every key;
without one, its gremlins are not cached. The lookup is the same with and without xdist, so a cache written by one is
read by the other.

The walk cannot see a `sys.path` entry that a test file or `conftest.py` adds while it runs (`sys.path.insert(0,
"scripts")`, then `import limits`). So each coverage pre-scan process records, when its session ends, the name and file
of every project module in `sys.modules`, and the keys are computed after the pre-scan from that record. An absolute
import of a recorded name, or of a name inside a recorded package, also reaches the file that name was loaded from, and
that file's own imports are followed in turn, wherever it lives. With a sharded pre-scan (`--gremlin-prescan-workers`)
the records of all shards are combined, and a name loaded from different files in different shards reaches all of them.
A recorded file that no walk reaches is part of every gremlin's key, with what it imports. That costs extra cache
misses, never a stale verdict, and only in projects that load files no walk names. A module whose `__file__` is a
relative name that names no existing file (one a test builds with `types.ModuleType` and gives a made-up `__file__`) is
not recorded, so it does not widen every key.

A recorded file outside the rootdir, such as a module a test writes to `tmp_path` or `tempfile.mkdtemp()` and
imports, or a project file it copies there, enters the key as its module name and a digest of its content, never as
its path, because a temporary directory has a new path every run. The pre-scan process takes the digest when it
writes the record, so a file already gone by then (a `tempfile.TemporaryDirectory`, or a `tmp_path` that pytest's
retention policy removed) is recorded under its name with a fixed "missing" marker and the run stays cacheable. When a
name was loaded with different contents in different shards, all of them go into the key, sorted. A file under the
rootdir keeps its path in the key. So a module whose content really changes every run (it holds a timestamp or the
temporary path it was written to), or whose name is random, misses the cache on every run; that is a miss, never a
stale verdict. A test that writes such a module to `tmp_path` while pytest's base temporary directory sits inside the
rootdir misses for the same reason, because that file is under the rootdir and keeps its path, which changes every
run; keep the base temporary directory outside the rootdir.

A gremlin can take a branch the pre-scan never took and import a name the record does not hold. So when a reached file
may change where imports resolve (it touches `sys.path`, also as `os.sys.path` or `getattr(sys, 'path')`,
`site.addsitedir` or `monkeypatch.syspath_prepend`), every file under the rootdir that an absolute import in the run's
reach could load by its name is part of every gremlin's key, with what it imports: `limits.py` and `limits/__init__.py`
for `import limits`, and `tools/limits.py` with `tools/__init__.py` for `import tools.limits`, in any directory a sweep
reads (it skips virtual environments, `site-packages`, `dist-packages`, `node_modules` and `__pycache__`), even when the
walk resolved the name to another file, because an inserted path entry can shadow it. The one exception is a file that
every importer of the name resolved it to: it stays in the keys of the gremlins that reach it, so editing a module with
one such file still leaves the cached verdicts of other gremlins in place. In this case the sweeps read hidden
directories too (see below). A file of that name added later changes the key too. An import that names no file under the
rootdir (`try: import tomli`) adds nothing, so it never keeps a gremlin out of the cache. A module outside the rootdir
that only a gremlin imports is not covered (see the limits below).

A project can keep helpers in a hidden directory (`.ci`) and add it to the import path under a name it computes, inside
one test, only in a mutated branch, or in a module that only a computed import loads. No scan can tell which directory
that is. So when a reached file changes the import path, or holds an import the walk cannot name (see below), the sweeps
read every hidden directory under the rootdir, at any depth. They leave out version control directories (`.git`, `.hg`,
`.svn`, `.jj`), virtual environments, and the environment pytest runs in. In a project with neither, no hidden directory
is searched, except one on the import path. What this means for a project that has large hidden directories:

- An edit in any hidden directory that holds a module of an imported name can rerun gremlins that never load it. That
  includes other checkouts, such as Git worktrees in `.worktrees`. A conda or pixi environment that pytest does not run
  in has no `pyvenv.cfg`, so it is read like any hidden directory, without its `site-packages`.
- With more than 1,000 Python files in hidden directories, they are no longer parsed. Every hidden file's content is
  then part of the key of every gremlin these rules cover, so any edit there reruns them.
- With more than 20,000 Python files, or 200,000 files and directories, the search stops. Those gremlins are not
  cached, and the run names the directory that holds the most:

  ```text
  pytest-gremlins: could not list every directory the cache keys depend on (.data: hidden directories hold more than
  20,000 Python files, this one the most), so the gremlins that code in there could affect are neither read from nor
  written to the cache. Verdicts are not affected; those gremlins are run again.
  ```

  To cache them again, move that directory out of the rootdir.

`importlib.import_module`, `pytest.importorskip` and `runpy.run_module` with a string literal resolve like an import
(`run_module` on a package also reaches its `__main__.py`), and so does `__import__` when the literal is its only
argument. `from pkg import *` reaches the submodules that `pkg/__init__.py` names in a literal `__all__`; a package
without `__all__` loads none. Some cases widen the key instead:

- **A target no test reaches.** A target that no test file, `conftest.py` or helper reaches through static imports is
  loaded some way the walk cannot see, so it and what it imports are part of every gremlin's key. Every test file
  under the rootdir counts here, chosen by its name as for helpers, so a run of one test file or one test root reads
  the keys a full run wrote. The search skips hidden directories, virtual environments (a directory with a
  `pyvenv.cfg`), `site-packages`, `dist-packages`, `node_modules` and `__pycache__`, and the helper sweep skips them
  too.
- **A plugin the plugin manager loads by name.** A module named by `-p` (on the command line or in `addopts`) or in
  `PYTEST_PLUGINS`, and a `pytest11` entry-point plugin pytest loaded from a project or editable install, is imported
  by pytest itself, so it and what it imports are part of every gremlin's key, whether or not a test imports the same
  files. For an entry point that names an object (`pkg.plugin:PLUGIN`), that is the module before the colon. An
  entry-point plugin that `PYTEST_DISABLE_PLUGIN_AUTOLOAD` or `-p no:<name>` keeps from loading adds nothing, and
  neither does one installed in `site-packages`, which is keyed by nothing like any third-party package.
- **An import the walk cannot name.** When a reached file calls one of those functions with a computed or relative name,
  calls `__import__` with a fromlist or a level, passes one of the functions around or looks it up with `getattr`,
  star-imports a package whose `__all__` is not one literal list of strings (built, added to, extended or imported),
  mentions `__path__`, or cannot be read or parsed, the key of every gremlin that reaches it covers every target, every
  project file the run reaches statically, and every `.py` file a sweep of the rootdir sees (#1329). A computed name can
  load a module that nothing else imports and that the pre-scan never loaded, because only a mutated branch runs the
  import, so any of those files may be the one it loads. Editing, adding, deleting or renaming any of them retires the
  verdicts of those gremlins; a gremlin whose reach holds no such import keeps the narrower key above. The sweeps read
  the files in the rootdir itself and under each of its directories, hidden ones included (see above), skipping virtual
  environments, `site-packages`, `dist-packages`, `node_modules` and `__pycache__`. A file there that one of the read
  files imports by name (`from env.limits import ALLOW`) counts too. A rootdir at the filesystem root has only its own
  files read, so these gremlins are not cached there. A `.py` file that appears under the rootdir between runs
  (generated code, a build directory, pytest's base temporary directory when it sits inside the rootdir) also retires
  those verdicts.

  **What this costs.** Only a project with a computed or otherwise unresolved import in the reach of some gremlin pays,
  and only for those gremlins. Any edit to a swept `.py` file, even one unrelated to the import, is a miss for each of
  them. Two measurements: a synthetic worst case of 432 gremlins went from 432 to 19 cache hits and from 25.0 to 90.8 s
  (median of five runs); a natural project went from 302 to 0 hits of 362 gremlins and from 1156 to 1281 s (one run
  each). Computing the keys took about the same time in both. The cost is lost reuse, never a wrong verdict. No row an
  earlier release wrote is reused for any gremlin: some of those keys left out a file an import could load, and when
  that file is gone by the upgrade nothing shows which rows depended on it. The first run after upgrading rebuilds the
  cache once.

  An import function counts however its name is written, as long as Python reads it as one name: adjacent string
  literals (`getattr(importlib, 'import_' 'module')`), escapes and identifiers Python normalizes are read as Python
  reads them. A name the program builds while it runs (`'import_' + 'module'`, a variable) is not recognized; see the
  limits below.
- **A link to a directory.** Pointing `app/current` from `app/blue` to `app/green` changes no file, but it changes what
  `app.current.limits` is. The key of every gremlin with an import the walk cannot name also holds where each directory
  link in the project leads, so adding, removing or retargeting one retires those verdicts. When a reached file changes
  the import path, any import could go through a link, so every key holds the links, and in a project with at least one
  link every key also covers every `.py` file a sweep sees. A sweep does not follow a link it meets below a top-level
  directory; it reads the target under the target's own path. When no sweep reads the target, because it is outside the
  rootdir, is itself a virtual environment or lies in a directory a sweep skips, an edit there could not change a key.
  This includes a link inside a hidden directory the sweeps read, such as one a tool made to its own store. The
  gremlins these rules cover are then not cached, and the run says so. Only a hidden link to a virtual environment
  (`.venv`) is left out of this rule:

  ```text
  pytest-gremlins: a directory link leads to code the cache keys do not cover (app/current), so the gremlins an
  import through it could affect are neither read from nor written to the cache. Verdicts are not affected; those
  gremlins are run again.
  ```

  To cache them again, move the target under the rootdir, or link it as a top-level directory, which a sweep does read.
- **A directory that cannot be listed.** Python can import a file below a directory whose permissions hide its listing,
  so a sweep that could not list a directory may have missed the module an import loads. The gremlins with an import
  the walk cannot name are then not cached, nor, when a reached file changes the import path, is any gremlin. A
  directory under a test root that cannot be listed may hold a helper, so the gremlins that test root's files cover are
  not cached either. This holds even when nothing imports from the directory (a database volume owned by another user,
  say), because the sweep cannot tell. All other gremlins keep their cached verdicts. The run names the directories:

  ```text
  pytest-gremlins: could not list every directory the cache keys depend on (private: Permission denied), so the
  gremlins that code in there could affect are neither read from nor written to the cache. Verdicts are not affected;
  those gremlins are run again.
  ```

  To cache them again, make the directory listable or move it out of the rootdir.

Coverage data is deliberately not used: a branch that only the gremlin takes can import a module the unmutated run
never loads. For the same reason the pre-scan's record only adds files to a key; the static walk still decides the
rest.

**A run without a pre-scan.** When an `api.run` plan names the tests of every gremlin, no pre-scan runs and so there is
no record; the keys come from the static walk alone. A gremlin is then not cached (nothing is read or written for it)
when the files its tests or its target reach include one that may change where imports resolve: one that touches
`sys.path` (also through an alias of `sys` or `from sys import path`), `site.addsitedir` or
`monkeypatch.syspath_prepend`, or that imports a name an editable install's finder raised on. A reach that holds an
import the walk cannot name counts every file it widens the key to (see above). Plugin modules named by `-p` or
`PYTEST_PLUGINS`, and project entry-point plugins, are in every key in every run, with or without a pre-scan.

**Deferred writes under `review`.** When `api.run` is given a `review` callback, a finished result is held in memory
instead of being handed to the cache, so nothing reaches the cache's pending list or `results.db` until the callback
commits it. A rejected result is never written. See [Python API](../guide/api.md#review-results-before-they-are-cached).

**When nothing is cached.** If the pre-scan ran but a process left no readable record (it timed out, could not start,
crashed, or a shard failed), no gremlin result is read from or written to the cache in that run, and the run says so on
stderr. A pre-scan process writes its record only when its session ran every test it collected: it ended with exit code
0 or 1, and pytest did not stop it early (`-x`, a maximum failure count, or a plugin that asks the session to stop). A
session that `pytest.exit` ends, or one that stops on an internal error, leaves no record. So does an object in
`sys.modules` whose every lookup of `__file__` and `__spec__` raises; a lazy-import placeholder whose `__getattr__`
raises is read from its namespace instead. The run says:
`the coverage pre-scan left no complete record of the modules it loaded, so no gremlin result is read from or written
to the cache in this run. Verdicts are not affected; every gremlin is run again.`

**Limits.** The key does not cover:

- data files a test or the code reads (JSON, CSV, templates) and anything else that is not a `.py` file,
- third-party packages and the standard library, which are keyed by nothing (upgrade them and clear the cache with
  `--gremlin-clear-cache` if a verdict depends on their behavior),
- code a test runs in a child process from a path or a command line rather than an import,
- a non-target module loaded by file path (`importlib.util.spec_from_file_location`, `runpy.run_path`) rather than
  imported by name,
- a module named only in a string given to `mock.patch`, `monkeypatch.setattr` or `pkgutil.resolve_name`, which
  imports it at run time without an import statement,
- a package's `__all__` that another module sets (`pkg.__all__ = [...]`) or that the package's `__init__.py` takes
  from its own star import of a module whose `__all__` lists `"__all__"`,
- a module a test removes from `sys.modules` before its pre-scan session ends, which the record does not see,
- the content of a module outside the rootdir that was already deleted when its pre-scan session ended, which the
  record keys only by its name and a "missing" marker, so an edit to a project file a test copied there is not seen,
- a module that only a child process loads (a test that starts `python -c ...` or a subprocess pool), since the
  record lists the pre-scan process's own modules,
- a module outside the rootdir that only a gremlin imports, through a `sys.path` entry a test adds, since neither the
  record nor the rootdir holds it,
- a module that only a gremlin imports from a directory the sweeps skip (a version control directory, an environment,
  `site-packages`, `dist-packages`, `node_modules`) after a file adds that directory to the import path, unless the
  pre-scan sees it there. The pre-scan looks when collection ends and just before and after each test's call,
- a module that only a gremlin imports after a file changes the import path in a way the walk does not recognize:
  through `vars(sys)` or `sys.__dict__`, or with a name the program builds (`getattr(sys, 'pa' + 'th')`),
- a module that only a gremlin loads through an import the walk cannot name, when the module is outside the rootdir,
  in a directory a sweep skips, or not a `.py` file,
- a module in a virtual environment (a directory that holds `pyvenv.cfg`) under the rootdir that only a gremlin loads
  through a computed name (`importlib.import_module(name)`), through an import function under another name (`from
  importlib import import_module as load`) or from the environment's own `sys.path` entry. After an edit to such a
  module the cache can report an old verdict, with no notice. If your project keeps its own code inside a virtual
  environment, leave `--gremlin-cache` off, or pass `--gremlin-clear-cache` whenever that code changes. An import that
  names the file from outside (`from env.limits import ALLOW`, or `from app.current.limits import ALLOW` where
  `app/current` links to an environment) is covered,
- code run with `exec` or `eval` from a string or a file that is not a module, which no import names,
- a module only a gremlin loads through an import function whose name the program builds while it runs
  (`getattr(importlib, 'import_' + 'module')`), or through another loader, such as
  `importlib.util.spec_from_file_location`.

Each key covers whole files, not the functions a gremlin reaches, so editing any function of a reached module re-runs
every gremlin that reaches it. Finer keys are not implemented.

### Usage Example

```python
from pathlib import Path
from pytest_gremlins.cache import ContentHasher

hasher = ContentHasher()

# Hash a string
code = 'def foo(): return 42'
hash1 = hasher.hash_string(code)
print(hash1)  # 64-character hex string

# Hash a file
file_hash = hasher.hash_file(Path('src/module.py'))

# Hash multiple files
hashes = hasher.hash_files([
    Path('src/module.py'),
    Path('tests/test_module.py'),
])
# {'src/module.py': 'abc...', 'tests/test_module.py': 'def...'}

# Combine hashes for composite keys
combined = hasher.hash_combined([hash1, file_hash])
```

### Hash Properties

- **Deterministic**: Same content always produces same hash
- **Collision-resistant**: Different content produces different hashes
- **Fast**: One pass over the content, no per-file setup
- **Fixed-size**: Always 64 hexadecimal characters

---

## ResultStore

SQLite-backed cache for gremlin test results.

::: pytest_gremlins.cache.store.ResultStore
    options:
      show_root_heading: true
      show_source: true

### ResultStore Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `get(cache_key)` | `dict \| None` | Retrieve cached result |
| `put(cache_key, result)` | `None` | Store result (immediate commit) |
| `put_deferred(cache_key, result)` | `None` | Store result (batch commit) |
| `flush()` | `None` | Commit all deferred writes |
| `has(cache_key)` | `bool` | Check if key exists |
| `delete(cache_key)` | `None` | Remove single entry |
| `delete_by_prefix(prefix)` | `None` | Remove entries by prefix |
| `delete_keys_not_ending_with(suffix)` | `None` | Remove entries whose key does not end with `suffix` (the cache uses it to drop rows written under an older runner-fidelity marker) |
| `prune_stale_source_hashes(current_hashes)` | `None` | Remove rows whose source hash is not a current hash of their file prefix |
| `clear()` | `None` | Remove all entries |
| `keys()` | `list[str]` | Get all cache keys |
| `count()` | `int` | Get entry count |
| `close()` | `None` | Close database connection |

### Usage Example

```python
from pathlib import Path
from pytest_gremlins.cache import ResultStore

# Create store (creates parent directories if needed)
store = ResultStore(Path('.gremlins_cache/results.db'))

# Store a result (immediate commit)
store.put('pricing_685a_g001:abc123:def456', {
    'status': 'zapped',
    'killing_test': 'test_boundary',
    'execution_time_ms': 150.5,
})

# Retrieve a result
result = store.get('pricing_685a_g001:abc123:def456')
if result:
    print(f"Status: {result['status']}")

# Batch operations (faster for bulk inserts)
for i in range(100):
    store.put_deferred(f'key_{i}', {'value': i})
store.flush()  # Single commit for all 100

# Clean up
store.close()
```

### Context Manager

```python
from pathlib import Path
from pytest_gremlins.cache import ResultStore

with ResultStore(Path('.cache/results.db')) as store:
    store.put('key', {'data': 'value'})
# Automatically closes on exit
```

### Database Schema

```sql
CREATE TABLE results (
    cache_key TEXT PRIMARY KEY,
    result_json TEXT NOT NULL
);
```

### Error Recovery

If the database is corrupted, `ResultStore` automatically:

1. Detects the corruption on open
2. Logs a warning
3. Deletes the corrupted file
4. Creates a fresh database

---

## IncrementalCache

Coordinates content hashing and result storage for smart cache invalidation.

::: pytest_gremlins.cache.incremental.IncrementalCache
    options:
      show_root_heading: true
      show_source: true

### IncrementalCache Methods

| Method | Returns | Description |
|--------|---------|-------------|
| `get_cached_result(gremlin_id, source_hash, test_hashes)` | `dict \| None` | Get cached result |
| `cache_result(gremlin_id, source_hash, test_hashes, result)` | `None` | Cache result (immediate) |
| `cache_result_deferred(...)` | `None` | Cache result (batch) |
| `flush()` | `None` | Commit deferred writes |
| `invalidate_file(file_prefix)` | `None` | Invalidate file's gremlins |
| `prune_stale_sources(current_hashes)` | `None` | Delete rows stranded by an edited source file |
| `clear()` | `None` | Clear entire cache |
| `get_stats()` | `dict` | Get hit/miss statistics |
| `close()` | `None` | Close and release resources |

### Cache Key Structure

A cache key starts with three components and then carries the settings and versions the verdict depends on:

```text
{gremlin_id}:{source_hash}:{combined_test_hash}:opt={n}:reruns={r}x{d}:rr={rerun_settings}[:ops=...]:v={versions}[:pytester-615][:xdist-668][:config-file-951]:rf24
```

Parts in square brackets appear only when they apply. The key ends with the runner-fidelity marker
(`RUNNER_FIDELITY_VERSION`, currently `rf24`).

| Component | Changes When |
|-----------|--------------|
| `gremlin_id` | Never for the same file path and operator order (`<file stem>_<4 hex chars>_g<NNN>`, e.g. `pricing_685a_g001`) |
| `source_hash` | Source file content changes, or a project file it reaches through imports changes |
| `combined_test_hash` | Any covering test file changes, or a `conftest.py`, helper or project file it reaches changes |
| `opt=<n>` | The optimize level of the gremlin subprocess changes |
| `reruns=<r>x<d>` | The rerun count or rerun delay changes |
| `rr=<settings>` | Any other resolved rerun setting changes |
| `ops=<hash>` | The run uses an operator sequence other than the built-in default. The part is absent for the default sequence |
| `v=<hash>` | An operator package, the cache version, the Python interpreter or platform (implementation and version, Python version, free-threaded build, pointer width, `sys.platform`, machine), or a registered `conftest.py` operator changes |
| `pytester-615`, `xdist-668`, `config-file-951` | The session loads pytester, loads xdist itself, or forwards a `-c` file |
| `rf24` | The runner-fidelity marker changes |

The cache also records which code produced its verdicts: an internal cache version, and every distribution that
provides a `pytest_gremlins.operators` entry point or owns the module of an operator registered for the run
(including operators a `conftest.py` registers). Upgrading pytest-gremlins keeps the cache, unless the release
changes how verdicts are computed and raises the cache version (then the first run is cold). Installing, removing,
upgrading or downgrading an operator package invalidates it: every cached verdict misses. The old rows stay in
`results.db` until their source file changes (see [Pruning stranded rows](#pruning-stranded-rows)).

Two sessions add a part to the key so that only they miss once after an upgrade: one that loads the pytester plugin
adds `pytester-615` (#891), and one whose gremlin runs load pytest-xdist themselves because plugin autoload is
disabled adds `xdist-668` (#668). Earlier versions could report false kills for tests using `worker_id` or
`testrun_uid` when xdist was loaded with `-p xdist.plugin` (spaced or joined) on the command line, or when
`--disable-plugin-autoload` came with `-p pytest_rerunfailures` in `addopts`, because the gremlin runs went without
xdist. A session that keeps autoload on but inherits `-p no:xdist` and loads xdist on its command line gets the part as
well (#685). Other sessions with the part just re-test once. Every other session keeps its key.

<!-- cspell:ignore conftests -->

The `IncrementalCache` constructor takes the inputs that feed these parts: `operators` (the active operators, in
mutation order), `project_root` (the pytest rootdir), `pytester_loaded` and `xdist_loader_loaded` (callables), plus the
keyword arguments `loaded_conftests` and `config_file_forwarded`.

### Invalidation Rules

| Change | Cache Effect |
|--------|--------------|
| Source file modified | Miss for all gremlins in that file |
| Test file modified | Miss for gremlins covered by that test |
| New test added | Miss for gremlins the new test covers |
| Test deleted | Miss for gremlins that test was zapping |
| Run under another Python interpreter or platform (implementation or its version, Python version including the patch level, free-threaded build, pointer width, `sys.platform` or machine architecture) | Miss for every gremlin; each interpreter's entries are kept side by side, so returning to the first one hits again |
| pytest-gremlins upgraded | Hit, unless the release raised the cache version (then a miss for every gremlin) |
| Distribution providing a `pytest_gremlins.operators` entry point installed, removed or changed version | Miss for every gremlin (old entries stop matching) |
| Installed package (including a PEP 610 editable install) that owns the module of a `conftest.py`-registered operator changes version | Miss for every gremlin (old entries stop matching) |
| Operator defined in a `conftest.py` that is registered as a plugin (its module is named `conftest` or ends in `.conftest` and its file is such a `conftest.py`, or a function in its class body comes from one). An operator from an installed package whose module is merely named `conftest` is not one: it is keyed by the package version, including one that subclasses the `GremlinOperator` protocol or is a dataclass | Hits stay intact while no loaded `conftest.py` changes. The versions part of every key gets one `conftest-operators=` label that hashes every `conftest.py` registered as a plugin when the cache opens (the rootdir's and those of the command-line arguments, such as `a/` and `b/` in `pytest a b`): its path, relative to the rootdir or absolute outside it, and its content. Editing any of them is a miss for every gremlin, wherever the operator's code comes from (a decorator or a method borrowed from another `conftest.py`). The test key alone hashes only the `conftest.py` files on the path to each covering test, so a gremlin covered only by tests in a sibling directory would otherwise replay a stale verdict. A loaded `conftest.py` that cannot be read misses on every run. A `conftest.py` pytest loads later, during collection, is not in the label. The label also hashes the project-local modules those `conftest.py` files import, followed transitively: a helper beside the operator's `conftest.py` or in another directory, and a `conftest.py` that is imported but not registered (`from b.conftest import ...`). The path of each is relative to the rootdir. Imports are read statically. A relative import is resolved to files beside the importer whether or not the session loaded them. An absolute import is hashed only when the session has loaded it, and the parent packages of a dotted import count too, so editing `pkg/__init__.py` is a miss. A relative dotted import such as `from .sub.deep import z` also hashes each intermediate package's `__init__.py` (`sub/__init__.py`, and the importer's own package `__init__.py`). A symlink under the rootdir is hashed through its content even when it points outside the rootdir. A module outside the rootdir and one in an installed package are not hashed (installed packages are keyed by version). A conftest that imports the package under test from source, under the rootdir, hashes that source, so any edit to it is a miss for every gremlin. A module that cannot be read or parsed misses on every run ([#924](https://github.com/mikelane/pytest-gremlins/issues/924)). An operator in a `conftest.py` that an installed package ships and registers as a plugin (`-p pkg.conftest`, a `pytest11` entry point or `pytest_plugins`) also keeps its `pkg==<version>` label, so an upgrade that changes only another file of the package is a miss. A project with no such operator gets the same keys as before |
| Operator that does not come from an installed distribution: a project-local helper module, a module loaded by file path or sharing a name with another module, a namespace-package module (unless an installed distribution owns its file, which for a regular install means the distribution's install record lists it), a class defined inside a function, a module with no file, or an editable install recorded only through a `.pth` file or a setuptools import finder | Every run misses the cache for every gremlin: the key carries a fresh random token, so the run is slower but never serves a stale verdict. The run also writes no results to the cache, since no later run could read them, so `results.db` does not grow. An operator keeps hits only when it is importable by its qualified name and an installed package owns its module. Restoring cache hits for the others is tracked in [#887](https://github.com/mikelane/pytest-gremlins/issues/887). An operator from an installed distribution still keys on that distribution's version |
| Helper module under the test root edited, added or removed: a `pytest_plugins` fixture module, or a module a test or `conftest.py` imports | Miss for every gremlin covered by any test file under that test root. The key folds in every `.py` file there whose name matches no `python_files` pattern, other than a `conftest.py` or a file under `__pycache__` |
| Helper code inside a test file edited, imported (statically) by another test file or its `conftest.py` | Miss for every gremlin covered by the importing test file. See [Helper modules under the test root](#helper-modules-under-the-test-root) |
| Project source file edited, added, deleted or renamed that the mutated file, a covering test, a `conftest.py` on its path or a swept helper reaches through imports | Miss for every gremlin whose key reaches it. A target no test reaches, a reached file with a computed-name import, a plugin the plugin manager loads, a file the pre-scan recorded that no walk reaches, and a reached file that changes the import path widen the keys as [Imported source files](#imported-source-files) describes |
| Python file under the rootdir edited, added, deleted or renamed that nothing reaches through imports, and not a target | Miss for every gremlin whose key reaches an import the walk cannot name, when a sweep sees the file. Otherwise no effect on the key, unless the pre-scan recorded it as loaded, or a reached file changes the import path and an imported name could load it: then it is in every key (see [Imported source files](#imported-source-files)) |
| Data file, third-party package or standard-library module changed | No effect on the key |
| Nothing changed | Hit (return cached result) |

The table and the paragraph below it together cover every case. The paragraph gives the rules for when an installed
distribution owns an operator's module, and the cases that miss under them: a source checkout with a leftover
`egg-info`, an editable install without `top_level.txt`, and a `.egg` install.

A regular installed distribution owns an operator's module only when the distribution's install record (`RECORD` or
`installed-files.txt`) lists the module's file. A source checkout's `SOURCES.txt` is not an install record, so a
checkout on `sys.path` with a leftover `<pkg>.egg-info` and an unrecorded file in a shared namespace package both miss.
A PEP 660 editable install's `RECORD` lists only a `.pth` or finder file, so an editable install (PEP 610
`direct_url.json`) owns a module instead when the module's file is under the editable project directory and the
module's top-level name is in the install's `top_level.txt`. A helper elsewhere under an editable project directory
misses. An editable install without `top_level.txt` (non-setuptools backends such as hatchling,
uv_build, flit and pdm) always misses, because its `.pth` directory can hold packages the wheel does not
ship. Setuptools editables and normal wheels keep stable keys. An empty `RECORD` or `installed-files.txt` counts as
no install record. A `.egg` install has no install record, so it misses; zip installs keep their version label.

### Pruning stranded rows

Editing a source file changes its hash, so every row cached for that file stops matching. At the start of each run,
the controller process deletes, for each target file in the run, the rows whose gremlin id belongs to that file but
whose source-hash segment is not the file's current hash. The delete is one transaction and an indexed range scan on
the primary key, anchored on `{stem}_{path_hash}_g<digits>:` so a longer stem cannot be caught by mistake. Rows for
files outside the run are kept, unless the file shares a gremlin prefix with a file in the run (see below). Rows with
the current hash under any other key part are kept. `results.db` therefore
holds at most one source version per file instead of growing with every edit. xdist workers and
`--gremlin-parallel` workers never prune or write the cache. There is no flag or config key for it, and the key
format and `CACHE_VERSION` are unchanged.

Switching branches can cost hits: a branch that edits a file prunes the rows of the other branch's version of it, so
switching back re-tests that file's gremlins. Rows for deleted or renamed files are not pruned. The `v=` part is not a
prune criterion: rows with the current source hash and an old `v=` part are kept, and rows with an old `v=` part and a
stale source hash are pruned like any other stale row.

A file left out of the run keeps its rows unless it shares a gremlin prefix with a file in the run. That means the
same file name and the same first 4 hex characters of the path hash, which is rare. Then its rows may be pruned. This
costs one cache miss for those gremlins and never changes a verdict.

### Usage Example

```python
from pathlib import Path
from pytest_gremlins.cache import IncrementalCache

cache = IncrementalCache(Path('.gremlins_cache'))

# Define content hashes
source_hash = 'abc123...'  # Hash of source file
test_hashes = {
    'test_login': 'def456...',  # Hash of test file
    'test_logout': 'ghi789...',
}

# Try to get cached result
result = cache.get_cached_result(
    gremlin_id='pricing_685a_g001',
    source_hash=source_hash,
    test_hashes=test_hashes,
)

if result is not None:
    print(f"Cache hit: {result['status']}")
else:
    # Run the test
    actual_result = run_mutation_test('pricing_685a_g001')

    # Cache the result
    cache.cache_result(
        gremlin_id='pricing_685a_g001',
        source_hash=source_hash,
        test_hashes=test_hashes,
        result={
            'status': actual_result.status.value,
            'killing_test': actual_result.killing_test,
            'execution_time_ms': actual_result.execution_time_ms,
        },
    )

# Check statistics
stats = cache.get_stats()
print(f"Hits: {stats['hits']}, Misses: {stats['misses']}")

cache.close()
```

### Batch Caching

For better performance during mutation testing runs:

```python
cache = IncrementalCache(Path('.gremlins_cache'))

# Use deferred writes (batched commits)
for gremlin_id, result in results:
    cache.cache_result_deferred(
        gremlin_id=gremlin_id,
        source_hash=source_hashes[gremlin_id],
        test_hashes=test_hashes[gremlin_id],
        result=result,
    )

# Single commit for all results
cache.flush()
cache.close()
```

### Context Manager

```python
from pathlib import Path
from pytest_gremlins.cache import IncrementalCache

with IncrementalCache(Path('.gremlins_cache')) as cache:
    result = cache.get_cached_result('pricing_685a_g001', 'abc', {'test': 'def'})
# Automatically closes
```

---

## CLI Integration

Enable caching via command line:

```bash
# Enable incremental caching
pytest --gremlins --gremlin-cache

# Clear cache and start fresh
pytest --gremlins --gremlin-cache --gremlin-clear-cache
```

### Cache Location

By default, cache is stored in `.gremlins_cache/` in the project root:

```text
.gremlins_cache/
└── results.db    # SQLite database
```

---

## Performance Impact

### Example Scenario

```text
Initial run (cold cache):
  1000 gremlins x 50ms average = 50 seconds

Second run (no changes):
  1000 cache hits x 0.1ms lookup = 0.1 seconds

After changing one 50-gremlin file:
  50 cache misses x 50ms = 2.5 seconds
  950 cache hits x 0.1ms = 0.1 seconds
  Total: 2.6 seconds (vs 50 seconds without cache)
```

### Best Practices

1. **Enable caching in development** - Faster feedback during TDD
2. **Keep the cache in CI** - Store `.gremlins_cache/` between runs, keyed on a hash of source, test files and
   `pyproject.toml`. The cache key covers source, tests, versions and operators, so a hit is safe to reuse. Pass
   `--gremlin-clear-cache` for a from-scratch run. See the [CI cookbook](../cookbook/ci-integration.md)
3. **Clear cache after refactoring** - Major changes may confuse the cache
4. **Monitor hit rates** - Low hit rates may indicate frequent test changes
