#!/usr/bin/env python3
"""Verdict-parity speed scorer (#1109): time pytest-gremlins on pinned real projects, and only if verdicts match.

    score.py prepare --ref REF            # fetch pinned projects, build the venvs; needs the network the first time
    score.py run --ref REF                # score REF: cold and edit-loop timings, verdict parity for both
    score.py compare BASELINE CANDIDATE   # speedup per project and scenario, or why there is none
    score.py regenerate [--force]         # rebuild the checked-in reference verdicts from REF (default HEAD)
    score.py backfill-environment --ref REF  # record the venv's Python and packages in an existing reference

Scenarios, per project and repeat (default 5), each on a fresh copy of the pinned tree:

* ``cold``: no ``.gremlins_cache``, a full run.
* ``edit_loop``: the cache the cold run left behind, then the manifest's scripted edit, then a re-run.

Every run's verdicts are checked against the checked-in reference (``benchmarks/reference/<project>.json``). The
edit-loop reference comes from a cold, uncached run of the *edited* tree, not from the unedited reference.

The scorer takes no timing lock itself. Wrap the whole command in whatever lock the machine uses, e.g.
``lockf -k /path/timing.lock python benchmarks/score.py run --ref HEAD``; ``prepare`` first keeps downloads out of it.
Numbers compare only within one machine, one Python and one session: ``compare`` refuses anything else.

Test executions: the pytest-gremlins report does not count child test executions and does not mark which results
came from the cache. The scorer reports ``gremlins_tested`` instead, the cache misses printed in the run's
``Cache:`` line: how many gremlins were actually sent to child test runs.

Exit codes: 0 ok, 1 parity or work check failed, 2 the scorer could not run, 130 interrupted.
"""

from __future__ import annotations

import argparse
from collections.abc import (
    Generator,
    Mapping,
    Sequence,
)
import contextlib
import dataclasses
import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shutil
import subprocess
import sys
import time
import tomllib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.score_core import (
    EditError,
    ReferenceRejectedError,
    apply_edit,
    build_reference,
    check_parity,
    compare_results,
    environment_drift,
    summarize,
    verdicts_from_report,
)
from benchmarks.score_files import (
    SCENARIOS,
    REFERENCE_SCHEMA,
    SCORE_SCHEMA,
    Edit,
    Pin,
    Project,
    ReferenceDocument,
    ReferenceEnvironment,
    ReferenceVerdicts,
    RunRecord,
    ScoreFile,
    ScorerError,
    as_object,
    parse_corpus,
    parse_reference,
    parse_score_file,
)
from pytest_gremlins import process_tree

BENCHMARKS = Path(__file__).resolve().parent
REPO_ROOT = BENCHMARKS.parent
CORPUS = BENCHMARKS / 'corpus.toml'
REFERENCE_DIR = BENCHMARKS / 'reference'
RESULTS_DIR = BENCHMARKS / 'results'
DEFAULT_REPEATS = 5
REFERENCE_RUNS = 3
DEFAULT_PYTHON = '3.13'
DEFAULT_GREMLINS_ARGS = ('--gremlin-parallel', '--gremlin-cache')
REPORT_PATH = Path('coverage') / 'gremlins' / 'gremlins.json'
CACHE_SUMMARY = re.compile(r'^Cache: (\d+) hits, (\d+) misses', re.MULTILINE)
UV = shutil.which('uv') or 'uv'
GIT = shutil.which('git') or 'git'
DROPPED_ENVIRONMENT_PREFIXES = ('PYTEST_', 'COVERAGE_', 'GREMLIN_', 'HYPOTHESIS_', 'PYTHON')
DROPPED_ENVIRONMENT_NAMES = frozenset({'ACTIVE_GREMLIN', 'PY_COLORS', 'NO_COLOR', 'FORCE_COLOR'})
OUTPUT_TAIL_CHARACTERS = 2000
EXIT_FAILED = 1
EXIT_CANNOT_RUN = 2
EXIT_INTERRUPTED = 130


def cache_root() -> Path:
    """Where pinned checkouts, venvs and work trees live; ``PYTEST_GREMLINS_SCORER_CACHE`` overrides it."""
    override = os.environ.get('PYTEST_GREMLINS_SCORER_CACHE')
    return Path(override) if override is not None else Path.home() / '.cache' / 'pytest-gremlins-scorer'


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8')
    except UnicodeDecodeError as error:
        raise ScorerError(f'{path} is not UTF-8: {error}') from error
    except OSError as error:
        raise ScorerError(f'cannot read {path}: {error.strerror or error}') from error


def write_atomically(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` so a reader, or a kill mid-write, never sees half a file.

    The text goes to a temporary file in the same directory, which ``Path.replace`` then moves over ``path``. The
    temporary file is created with the usual mode, so the umask applies as it would to ``write_text``.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f'.{path.name}.{secrets.token_hex(8)}')
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            handle.write(text)
            handle.flush()
        temporary.replace(path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _read_json(path: Path) -> object:
    try:
        return json.loads(_read_text(path))
    except json.JSONDecodeError as error:
        raise ScorerError(f'{path} is not valid JSON: {error}') from error


def load_corpus(path: Path = CORPUS) -> dict[str, Project]:
    """Read the manifest's projects."""
    try:
        document: object = tomllib.loads(_read_text(path))
    except tomllib.TOMLDecodeError as error:
        raise ScorerError(f'{path} is not valid TOML: {error}') from error
    return parse_corpus(document, str(path))


def load_score_file(path: Path) -> ScoreFile:
    """Read a score file written by ``run``."""
    return parse_score_file(_read_json(path), str(path))


def load_reference_document(path: Path) -> ReferenceDocument:
    """Read one reference file without checking it against the manifest."""
    return parse_reference(_read_json(path), str(path))


def _run(command: Sequence[str], cwd: Path | None = None, env: Mapping[str, str] | None = None) -> str:
    completed = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise ScorerError(f'{" ".join(command)} failed ({completed.returncode}):\n{completed.stdout}{completed.stderr}')
    return completed.stdout


def resolve_ref(ref: str) -> str:
    """Return the full commit SHA ``ref`` names in this repository."""
    return _run([GIT, 'rev-parse', '--verify', f'{ref}^{{commit}}'], REPO_ROOT).strip()


def describe_commit(sha: str) -> str:
    """Return git's short version name for ``sha``, such as ``v1.18.0-4-g0acbf382104f``."""
    return _run([GIT, 'describe', '--tags', '--abbrev=12', sha], REPO_ROOT).strip()


def _fetch(project: Project, checkout: Path) -> None:
    """Clone and check out in a sibling directory, then rename, so a failure leaves no half-made checkout."""
    staging = checkout.with_name(f'{checkout.name}.partial')
    shutil.rmtree(staging, ignore_errors=True)
    staging.parent.mkdir(parents=True, exist_ok=True)
    try:
        _run([GIT, 'clone', '--quiet', '--no-checkout', project.url, str(staging)])
        _run([GIT, 'checkout', '--quiet', '--detach', project.commit], staging)
    except ScorerError:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    write_atomically(_fetch_token_file(checkout), secrets.token_hex(8))
    shutil.rmtree(checkout, ignore_errors=True)
    staging.rename(checkout)


def _fetch_token_file(checkout: Path) -> Path:
    return checkout.with_name(f'{checkout.name}.fetched')


def checkout_token(checkout: Path) -> str | None:
    """Name of the fetch that made ``checkout``, or ``None`` for one fetched before tokens were recorded.

    Every fetch writes a new token next to the checkout. A venv records the token of the checkout it was built from,
    so a checkout deleted and fetched again, without the files that build generated, is noticed.
    """
    token_file = _fetch_token_file(checkout)
    return token_file.read_text(encoding='utf-8') if token_file.is_file() else None


def ensure_checkout(name: str, project: Project) -> Path:
    """Fetch the project at its pinned commit once; later calls need no network."""
    checkout = cache_root() / 'checkouts' / f'{name}-{project.commit}'
    if not (checkout / '.git').is_dir():
        _fetch(project, checkout)
    head = _run([GIT, 'rev-parse', 'HEAD'], checkout).strip()
    if head != project.commit:
        raise ScorerError(f'{name} checkout is at {head}, not the pinned {project.commit}')
    return checkout


def install_environment(project: Project, base: Mapping[str, str]) -> dict[str, str]:
    """Return ``base`` plus the version pin a project that takes its version from git needs to build.

    The work tree has no ``.git``, so setuptools-scm and hatch-vcs cannot read a version and the build fails. The
    manifest's tag is the version.
    """
    return {**base, 'SETUPTOOLS_SCM_PRETEND_VERSION': project.tag.removeprefix('v')}


def keep_generated_files(work: Path, checkout: Path) -> None:
    """Copy files the install generated in ``work`` (a ``_version.py``, say) into ``checkout``.

    ``materialize`` replaces the work tree from the checkout before every run, which would delete them and break the
    editable install. Files the checkout already has stay as pinned, and bytecode caches are not kept.
    """
    for path in work.rglob('*'):
        relative = path.relative_to(work)
        target = checkout / relative
        if path.is_file() and '__pycache__' not in relative.parts and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)


def materialize(checkout: Path, work: Path) -> None:
    """Replace ``work`` with a fresh copy of the pinned tree; the path is stable because cache keys include it."""
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(checkout, work, ignore=shutil.ignore_patterns('.git'))


def environment_tag(name: str, project: Project, gremlins_sha: str, python: str) -> str:
    """Name a venv by everything it was built from, so a changed pin or requirement never reuses an old one."""
    built_from = json.dumps([project.commit, list(project.requirements)])
    digest = hashlib.sha256(built_from.encode('utf-8')).hexdigest()[:8]
    return f'{gremlins_sha[:12]}-py{python}-{name}-{digest}'


@contextlib.contextmanager
def exclusive_use(name: str, project: Project, gremlins_sha: str, python: str) -> Generator[None]:
    """Hold the venv and work tree of one environment for this process, or fail at once if another has them.

    Two scorers sharing a cache folder would otherwise rebuild or delete the work tree under each other's timing.
    The lock is ``flock`` on a file, so the OS releases it when the process ends, however it ends. It never waits,
    because a wait would overlap the other scorer's timed runs with this one's.

    Raises:
        ScorerError: When another process holds the environment.
    """
    import fcntl  # POSIX only; a top-level import would stop this module loading on Windows

    lock_file = cache_root() / 'locks' / f'{environment_tag(name, project, gremlins_sha, python)}.lock'
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    with lock_file.open('a', encoding='utf-8') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ScorerError(
                f'another scorer holds {lock_file}; wait for it to finish, because two scorers sharing a work tree '
                f"would corrupt each other's timing"
            ) from error
        yield


def ensure_environment(name: str, project: Project, gremlins_sha: str, python: str) -> tuple[Path, Path]:
    """Build the venv for this ref and project once; return its interpreter and the project's work tree."""
    tag = environment_tag(name, project, gremlins_sha, python)
    venv = cache_root() / 'venvs' / tag
    work = cache_root() / 'work' / tag
    interpreter = venv / 'bin' / 'python'
    checkout = ensure_checkout(name, project)
    built_from = venv / '.checkout'
    recorded = built_from.read_text(encoding='utf-8') if built_from.is_file() else None
    if not (venv / '.ready').is_file() or recorded != checkout_token(checkout):
        shutil.rmtree(venv, ignore_errors=True)
        materialize(checkout, work)
        _run([UV, 'venv', '--quiet', '--python', python, str(venv)])
        gremlins = f'pytest-gremlins @ git+file://{REPO_ROOT}@{gremlins_sha}'
        _run(
            [
                UV,
                'pip',
                'install',
                '--quiet',
                '--python',
                str(interpreter),
                '-e',
                str(work),
                *project.requirements,
                gremlins,
            ],
            env=install_environment(project, os.environ),
        )
        keep_generated_files(work, checkout)
        token = checkout_token(checkout)
        if token is not None:
            built_from.write_text(token, encoding='utf-8')
        (venv / '.ready').write_text(gremlins_sha, encoding='utf-8')
    return interpreter, work


def interpreter_version(interpreter: Path) -> str:
    """The version of the venv's interpreter, which is what the timings ran on."""
    return _run([str(interpreter), '-c', 'import platform; print(platform.python_version())']).strip()


def filter_packages(freeze_output: str) -> tuple[str, ...]:
    """Reduce ``uv pip freeze`` output to the third-party packages: no editable installs, no pytest-gremlins."""
    packages: list[str] = []
    for line in freeze_output.splitlines():
        entry = line.strip()
        if not entry or entry.startswith('-e '):
            continue
        written = re.split(r'[ =@<>~!;\[]', entry, maxsplit=1)[0]
        name = written.lower().replace('_', '-')
        if name != 'pytest-gremlins':
            packages.append(f'{name}{entry[len(written) :]}')
    return tuple(sorted(packages))


def installed_packages(interpreter: Path) -> tuple[str, ...]:
    """The packages installed in the venv, which is what a score file records next to its timings."""
    return filter_packages(_run([UV, 'pip', 'freeze', '--python', str(interpreter)]))


def project_environment(project: Project, base: Mapping[str, str]) -> dict[str, str]:
    """Return ``base`` without the variables that change a run, plus the manifest's optional ``env`` table.

    The same command must score the same in any shell, so inherited pytest, coverage, interpreter and gremlins
    variables are dropped (``DROPPED_ENVIRONMENT_NAMES``, ``DROPPED_ENVIRONMENT_PREFIXES``). The manifest may set
    any of them on purpose, e.g. a fixed hypothesis seed in ``PYTEST_ADDOPTS``.
    """
    kept = {key: value for key, value in base.items() if not _changes_a_run(key)}
    return {**kept, **project.env}


def _changes_a_run(name: str) -> bool:
    return name in DROPPED_ENVIRONMENT_NAMES or name.startswith(DROPPED_ENVIRONMENT_PREFIXES)


def _output_tail(stdout: bytes | None, stderr: bytes | None) -> str:
    """The end of both streams of a failed run, labelled, for an error message."""
    return '\n'.join(
        f'{label}:\n{(stream or b"").decode("utf-8", errors="replace")[-OUTPUT_TAIL_CHARACTERS:].rstrip() or "(empty)"}'
        for label, stream in (('stdout', stdout), ('stderr', stderr))
    )


def run_gremlins(interpreter: Path, work: Path, project: Project, gremlins_args: Sequence[str]) -> RunRecord:
    """Run pytest-gremlins once in ``work`` and return its timing, cache evidence and verdicts.

    Raises:
        ScorerError: When the run wrote no report, so a stale one can never be scored.
    """
    report_file = work / REPORT_PATH
    report_file.unlink(missing_ok=True)
    command = [
        str(interpreter), '-m', 'pytest', '-p', 'no:cacheprovider', '--gremlins',
        f'--gremlin-targets={project.gremlin_targets}', *project.pytest_args, *gremlins_args,
        '--gremlin-report=json', '-q',
    ]  # fmt: skip
    load = os.getloadavg()[0]
    started = time.monotonic()
    try:
        completed = process_tree.run_bounded(
            command,
            cwd=str(work),
            env=project_environment(project, os.environ),
            timeout=project.timeout_seconds,
        )
    except subprocess.TimeoutExpired as error:
        raise ScorerError(
            f'the run in {work} exceeded {project.timeout_seconds}s; its process tree was ended\n'
            f'{_output_tail(error.stdout, error.stderr)}'
        ) from error
    stdout = completed.stdout.decode('utf-8', errors='replace')
    seconds = time.monotonic() - started
    if not report_file.is_file():
        raise ScorerError(
            f'the run in {work} wrote no report (exit {completed.returncode})\n'
            f'{_output_tail(completed.stdout, completed.stderr)}'
        )
    report = as_object(_read_json(report_file), str(report_file))
    try:
        verdicts = verdicts_from_report(report, work)
    except (KeyError, TypeError, ValueError) as error:
        raise ScorerError(f'{report_file} is not a pytest-gremlins report for {work}: {error!r}') from error
    cache = CACHE_SUMMARY.search(stdout)
    if cache is None and '--gremlin-cache' in gremlins_args:
        raise ScorerError(
            f'--gremlin-cache is set but the run in {work} printed no "Cache:" line, so what was re-tested is '
            f'unknown (exit {completed.returncode})\n{_output_tail(completed.stdout, completed.stderr)}'
        )
    return RunRecord(
        seconds=seconds,
        gremlins_tested=int(cache.group(2)) if cache else len(verdicts),
        cache_hits=int(cache.group(1)) if cache else 0,
        load_avg=load,
        verdicts=verdicts,
    )


def apply_manifest_edit(work: Path, project: Project) -> None:
    """Apply the project's scripted one-line edit to ``work``."""
    edit = project.edit
    target = work / edit.file
    try:
        edited = apply_edit(_read_text(target), edit.old, edit.new)
    except EditError as error:
        raise EditError(f'{target}: {error}') from error
    target.write_text(edited, encoding='utf-8')


def pin_problem(name: str, reference: ReferenceDocument, project: Project) -> str | None:
    """Say how a reference differs from the manifest's pin, or ``None`` when it was made for it."""
    if reference.tag != project.tag and reference.edit != project.edit:
        return f'the {name} reference was made for {reference.tag} and another edit; the manifest pins {project.tag}'
    if reference.tag != project.tag:
        return f'the {name} reference was made for {reference.tag}; the manifest pins {project.tag}'
    if reference.edit != project.edit:
        return f'the {name} reference was made for another edit than the manifest pins'
    return None


def load_references(
    names: Sequence[str], directory: Path = REFERENCE_DIR, corpus: dict[str, Project] | None = None
) -> dict[str, dict[str, ReferenceVerdicts]]:
    """Read the checked-in reference verdicts of each project.

    Raises:
        ScorerError: When a reference is missing or malformed, or was made for another tag or edit than the manifest.
    """
    manifest = load_corpus() if corpus is None else corpus
    references: dict[str, dict[str, ReferenceVerdicts]] = {}
    for name in names:
        if name not in manifest:
            raise ScorerError(f'{name} is not in the manifest')
        document = load_reference_document(directory / f'{name}.json')
        problem = pin_problem(name, document, manifest[name])
        if problem is not None:
            raise ScorerError(f'{problem}; regenerate it with `score.py regenerate --force`')
        references[name] = document.scenarios
    return references


def score_project(
    name: str,
    project: Project,
    interpreter: Path,
    work: Path,
    *,
    repeats: int,
    gremlins_args: Sequence[str],
) -> dict[str, tuple[RunRecord, ...]]:
    """Run both scenarios ``repeats`` times; each repeat is a fresh tree, a cold run, the edit, then a warm re-run."""
    checkout = ensure_checkout(name, project)
    runs: dict[str, list[RunRecord]] = {scenario: [] for scenario in SCENARIOS}
    for repeat in range(repeats):
        materialize(checkout, work)
        runs['cold'].append(run_gremlins(interpreter, work, project, gremlins_args))
        apply_manifest_edit(work, project)
        runs['edit_loop'].append(run_gremlins(interpreter, work, project, gremlins_args))
        print(
            f'{name} repeat {repeat + 1}/{repeats}: cold {runs["cold"][-1].seconds:.1f}s, '
            f'edit loop {runs["edit_loop"][-1].seconds:.1f}s',
            flush=True,
        )
    return {scenario: tuple(runs[scenario]) for scenario in SCENARIOS}


def _selected(corpus: dict[str, Project], only: Sequence[str] | None, *, include_holdout: bool) -> dict[str, Project]:
    """The projects a command works on: those named by ``--project``, never a held-out one without its flag."""
    unknown = set(only or ()) - corpus.keys()
    if unknown:
        raise ScorerError(f'unknown project: {", ".join(sorted(unknown))}')
    chosen = {name: project for name, project in corpus.items() if only is None or name in only}
    if include_holdout:
        return chosen
    named_held_out = sorted(name for name, project in chosen.items() if project.holdout and only is not None)
    if named_held_out:
        raise ScorerError(f'{", ".join(named_held_out)} is a held-out project; pass --include-holdout to use it')
    return {name: project for name, project in chosen.items() if not project.holdout}


def reference_environments(
    names: Sequence[str], directory: Path = REFERENCE_DIR
) -> dict[str, ReferenceEnvironment | None]:
    """The environment each project's reference was made in; ``None`` for a reference that records none."""
    return {name: load_reference_document(directory / f'{name}.json').environment for name in names}


def _drift_lines(environment: ReferenceEnvironment | None, python: str, packages: Sequence[str]) -> list[str]:
    drift = environment_drift(environment, python, packages)
    return [f'  environment: {line}' for line in drift] or ['  environment: same as the reference']


def _print_scores(
    score: ScoreFile,
    references: dict[str, dict[str, ReferenceVerdicts]],
    environments: Mapping[str, ReferenceEnvironment | None],
) -> bool:
    ok = True
    for name, scored in score.projects.items():
        failed = False
        for scenario in SCENARIOS:
            runs = scored[scenario]
            timing = summarize([run.seconds for run in runs])
            problems = {p for run in runs for p in check_parity(references[name][scenario], run.verdicts).problems()}
            excluded = check_parity(references[name][scenario], runs[0].verdicts).unstable_excluded
            tested = sorted({run.gremlins_tested for run in runs})
            print(
                f'{name} {scenario}: median {timing.median:.1f}s spread {timing.spread:.1f}s '
                f'({timing.low:.1f}-{timing.high:.1f}) gremlins re-tested (not test executions) {tested} '
                f'parity {"FAIL" if problems else "PASS"} unstable_excluded {len(excluded)}'
            )
            for problem in sorted(problems):
                print(f'  {problem}')
            failed = failed or bool(problems)
            ok = ok and not problems
        if failed:
            print('\n'.join(_drift_lines(environments[name], score.python, score.corpus[name].packages)))
    return ok


def _score_document(score: ScoreFile) -> dict[str, object]:
    document: dict[str, object] = dict(dataclasses.asdict(score))
    document['projects'] = {
        name: {
            'scenarios': {
                scenario: {'runs': [dataclasses.asdict(run) for run in runs]} for scenario, runs in by.items()
            }
        }
        for name, by in score.projects.items()
    }
    return document


def _run_command(args: argparse.Namespace) -> int:
    if args.repeats < 1:
        raise ScorerError('--repeats must be at least 1')
    manifest = load_corpus(args.corpus)
    corpus = _selected(manifest, args.project, include_holdout=args.include_holdout)
    sha = resolve_ref(args.ref)
    references = load_references(list(corpus), args.reference_dir, manifest)
    gremlins_args = tuple(args.gremlins_arg or DEFAULT_GREMLINS_ARGS)
    projects: dict[str, dict[str, tuple[RunRecord, ...]]] = {}
    python = ''
    packages: dict[str, tuple[str, ...]] = {}
    for name, project in corpus.items():
        with exclusive_use(name, project, sha, args.python):
            interpreter, work = ensure_environment(name, project, sha, args.python)
            python = interpreter_version(interpreter)
            packages[name] = installed_packages(interpreter)
            projects[name] = score_project(
                name, project, interpreter, work, repeats=args.repeats, gremlins_args=gremlins_args
            )
    score = ScoreFile(
        schema=SCORE_SCHEMA,
        ref=args.ref,
        ref_sha=sha,
        node=platform.node(),
        system=platform.platform(),
        python=python,
        started_at=datetime.datetime.now(datetime.UTC).isoformat(timespec='seconds'),
        repeats=args.repeats,
        gremlins_args=gremlins_args,
        corpus={name: Pin(p.url, p.tag, p.commit, p.edit, packages[name]) for name, p in corpus.items()},
        projects=projects,
    )
    out = args.out or RESULTS_DIR / f'score_{args.ref.replace("/", "-")}_{time.strftime("%Y%m%d-%H%M%S")}.json'
    write_atomically(out, json.dumps(_score_document(score), indent=1, sort_keys=True))
    print(f'wrote {out}')
    ok = _print_scores(score, references, reference_environments(list(corpus), args.reference_dir))
    comparison = compare_results(score, score, references, check_baseline_work=False)
    for finding in comparison.non_parity_problems:
        print(finding)
        ok = False
    for note in comparison.notes:
        print(f'note: {note}')
    return 0 if ok else EXIT_FAILED


def _compare_command(args: argparse.Namespace) -> int:
    baseline = load_score_file(args.baseline)
    candidate = load_score_file(args.candidate)
    shared = sorted(baseline.projects.keys() & candidate.projects.keys())
    references = load_references(shared, args.reference_dir, load_corpus(args.corpus))
    comparison = compare_results(
        baseline,
        candidate,
        references,
        allow_different_environment=args.allow_different_environment,
        allow_different_args=args.allow_different_args,
    )
    if comparison.refusal is not None:
        print(comparison.refusal, file=sys.stderr)
        return EXIT_CANNOT_RUN
    for row in comparison.rows:
        speedup = f'{row.speedup:.2f}x' if row.speedup is not None else 'no speedup reported'
        print(
            f'{row.project} {row.scenario}: {row.change} ({speedup}); baseline {row.baseline.median:.1f}s '
            f'spread {row.baseline.spread:.1f}s, candidate {row.candidate.median:.1f}s '
            f'spread {row.candidate.spread:.1f}s'
        )
        for problem in row.parity_problems:
            print(f'  {problem}')
        if row.parity_problems:
            environment = reference_environments([row.project], args.reference_dir)[row.project]
            packages = candidate.corpus[row.project].packages
            print('\n'.join(_drift_lines(environment, candidate.python, packages)))
    for finding in comparison.non_parity_problems:
        print(finding)
    for note in comparison.notes:
        print(f'note: {note}')
    return 0 if comparison.ok else EXIT_FAILED


def _prepare_command(args: argparse.Namespace) -> int:
    sha = resolve_ref(args.ref)
    for name, project in _selected(
        load_corpus(args.corpus), args.project, include_holdout=args.include_holdout
    ).items():
        with exclusive_use(name, project, sha, args.python):
            ensure_environment(name, project, sha, args.python)
        print(f'{name}: ready for {sha[:12]}')
    return 0


def _reference_runs(
    interpreter: Path, work: Path, project: Project, checkout: Path, *, edited: bool
) -> list[dict[str, str]]:
    runs: list[dict[str, str]] = []
    for _ in range(REFERENCE_RUNS):
        materialize(checkout, work)
        if edited:
            apply_manifest_edit(work, project)
        runs.append(run_gremlins(interpreter, work, project, []).verdicts)
    return runs


def _scenario_reference(name: str, scenario: str, runs: Sequence[Mapping[str, str]]) -> ReferenceVerdicts:
    try:
        return build_reference(runs)
    except ReferenceRejectedError as error:
        raise ReferenceRejectedError(f'{name} {scenario}: {error}') from error


def _edit_document(edit: Edit) -> dict[str, str]:
    return {'file': edit.file, 'old': edit.old, 'new': edit.new, 'description': edit.description}


def _environment_document(environment: ReferenceEnvironment) -> dict[str, object]:
    return {'python': environment.python, 'packages': list(environment.packages), 'backfilled': environment.backfilled}


def _reference_document(
    name: str,
    project: Project,
    generated_from: str,
    scenarios: dict[str, ReferenceVerdicts],
    environment: ReferenceEnvironment,
) -> dict[str, object]:
    return {
        'schema': REFERENCE_SCHEMA,
        'project': name,
        'tag': project.tag,
        'generated_from': generated_from,
        'configuration': 'sequential, no cache, no batch',
        'runs': REFERENCE_RUNS,
        'edit': _edit_document(project.edit),
        'environment': _environment_document(environment),
        'scenarios': {
            scenario: {'verdicts': dict(sorted(ref.verdicts.items())), 'unstable': list(ref.unstable)}
            for scenario, ref in scenarios.items()
        },
    }


def _unreadable_reason(target: Path) -> str | None:
    """Why the reference at ``target`` cannot be read, or ``None`` when it is absent or readable."""
    if not target.is_file():
        return None
    try:
        load_reference_document(target)
    except ScorerError as error:
        return str(error)
    return None


def _regenerate_project(name: str, project: Project, sha: str, generated_from: str, args: argparse.Namespace) -> int:
    target = args.reference_dir / f'{name}.json'
    unreadable = _unreadable_reason(target)
    if unreadable is not None and not args.force:
        raise ScorerError(f'{target} cannot be read ({unreadable}); pass --force to replace it')
    interpreter, work = ensure_environment(name, project, sha, args.python)
    checkout = ensure_checkout(name, project)
    scenarios = {
        'cold': _scenario_reference(name, 'cold', _reference_runs(interpreter, work, project, checkout, edited=False)),
        'edit_loop': _scenario_reference(
            name, 'edit_loop', _reference_runs(interpreter, work, project, checkout, edited=True)
        ),
    }
    environment = ReferenceEnvironment(interpreter_version(interpreter), installed_packages(interpreter), False)
    fresh = _reference_document(name, project, generated_from, scenarios, environment)
    if unreadable is not None:
        print(f'{name}: the old reference was unreadable, so no differences could be listed: {unreadable}')
    elif target.is_file():
        old = load_reference_document(target)
        differences = [
            f'{scenario}: {line}'
            for scenario in SCENARIOS
            for line in check_parity(old.scenarios[scenario], scenarios[scenario].verdicts).problems()
        ]
        moved = pin_problem(name, old, project)
        if moved is not None:
            print(f'{name}: the pin changed: {moved}')
        print(f'{name}: {len(differences)} per-gremlin differences from the checked-in reference')
        for line in differences:
            print(f'  {line}')
        if not args.force:
            print(f'refusing to overwrite {target} without --force', file=sys.stderr)
            return EXIT_FAILED
    write_atomically(target, json.dumps(fresh, indent=1, sort_keys=True) + '\n')
    print(f'wrote {target}')
    return 0


def _regenerate_command(args: argparse.Namespace) -> int:
    sha = resolve_ref(args.ref)
    generated_from = describe_commit(sha)
    for name, project in _selected(
        load_corpus(args.corpus), args.project, include_holdout=args.include_holdout
    ).items():
        with exclusive_use(name, project, sha, args.python):
            code = _regenerate_project(name, project, sha, generated_from, args)
        if code != 0:
            return code
    return 0


def reference_made_at(target: Path) -> float:
    """When the reference file was made: its modification time, or its commit time if that is earlier."""
    modified = target.stat().st_mtime
    try:
        committed = _run([GIT, 'log', '-1', '--format=%ct', '--', str(target)], REPO_ROOT).strip()
    except ScorerError:
        return modified
    return min(modified, float(committed)) if committed else modified


def newest_modification(venv: Path) -> float:
    """The latest modification time of any file in ``venv``, not counting bytecode caches."""
    times = [0.0]
    for directory, subdirectories, files in os.walk(venv):
        subdirectories[:] = [name for name in subdirectories if name != '__pycache__']
        times.extend(os.lstat(Path(directory) / name).st_mtime for name in files)
    return max(times)


def _backfill_project(name: str, project: Project, sha: str, args: argparse.Namespace) -> None:
    """Record the environment of the venv that made a reference, once it is shown that nothing rebuilt it since.

    Raises:
        ScorerError: When the reference already records an environment, was generated from another commit, or the
            venv was built for another commit or changed after the reference was made.
    """
    target = args.reference_dir / f'{name}.json'
    document = load_reference_document(target)
    if document.environment is not None:
        raise ScorerError(f'{target} already records an environment; backfilling would replace what was measured')
    if not document.generated_from.endswith(f'g{sha[:12]}'):
        raise ScorerError(
            f'{target} was generated from {document.generated_from or "an unknown commit"}, not {sha[:12]}'
        )
    venv = cache_root() / 'venvs' / environment_tag(name, project, sha, args.python)
    ready = venv / '.ready'
    built_for = ready.read_text(encoding='utf-8').strip() if ready.is_file() else 'nothing'
    if built_for != sha:
        raise ScorerError(f'the {name} venv {venv} was built for {built_for}, not {sha}')
    if newest_modification(venv) > reference_made_at(target):
        raise ScorerError(f'the {name} venv {venv} changed after the reference was made, so it may not have made it')
    interpreter = venv / 'bin' / 'python'
    environment = ReferenceEnvironment(interpreter_version(interpreter), installed_packages(interpreter), True)
    raw = as_object(_read_json(target), str(target))
    raw['environment'] = _environment_document(environment)
    write_atomically(target, json.dumps(raw, indent=1, sort_keys=True) + '\n')
    print(f'{name}: recorded the environment of {venv.name} in {target} (backfilled)')


def _backfill_command(args: argparse.Namespace) -> int:
    sha = resolve_ref(args.ref)
    for name, project in _selected(
        load_corpus(args.corpus), args.project, include_holdout=args.include_holdout
    ).items():
        _backfill_project(name, project, sha, args)
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)

    def common(command: argparse.ArgumentParser, default_ref: str | None) -> None:
        command.add_argument(
            '--ref', default=default_ref, required=default_ref is None, help='git ref of pytest-gremlins'
        )
        command.add_argument('--project', action='append', help='only this project (repeatable)')
        command.add_argument(
            '--include-holdout', action='store_true', help='also work on held-out projects (left out by default)'
        )
        command.add_argument('--python', default=DEFAULT_PYTHON, help='interpreter for the venvs (default %(default)s)')
        command.add_argument('--corpus', type=Path, default=CORPUS, help='the manifest of pinned projects')
        command.add_argument('--reference-dir', type=Path, default=REFERENCE_DIR, help='the reference verdict files')

    prepare = commands.add_parser('prepare', help='fetch pinned projects and build venvs (untimed)')
    common(prepare, None)
    prepare.set_defaults(handler=_prepare_command, needs_posix=True)

    run = commands.add_parser('run', help='score a ref')
    common(run, None)
    run.add_argument('--repeats', type=int, default=DEFAULT_REPEATS)
    run.add_argument('--gremlins-arg', action='append', help='replace the default pytest-gremlins options (repeatable)')
    run.add_argument('--out', type=Path, help='result file (default benchmarks/results/score_<ref>_<time>.json)')
    run.set_defaults(handler=_run_command, needs_posix=True)

    compare = commands.add_parser('compare', help='compare two score files')
    compare.add_argument('baseline', type=Path)
    compare.add_argument('candidate', type=Path)
    compare.add_argument(
        '--allow-different-environment', action='store_true', help='compare files from different machines or Pythons'
    )
    compare.add_argument(
        '--allow-different-args', action='store_true', help='compare files run with different gremlins arguments'
    )
    compare.add_argument('--reference-dir', type=Path, default=REFERENCE_DIR)
    compare.add_argument('--corpus', type=Path, default=CORPUS)
    compare.set_defaults(handler=_compare_command, needs_posix=False)

    regenerate = commands.add_parser('regenerate', help='rebuild the checked-in reference verdicts')
    common(regenerate, 'HEAD')
    regenerate.add_argument('--force', action='store_true', help='overwrite an existing reference')
    regenerate.set_defaults(handler=_regenerate_command, needs_posix=True)

    backfill = commands.add_parser(
        'backfill-environment', help='record the Python and packages of the venv that made an existing reference'
    )
    common(backfill, None)
    backfill.set_defaults(handler=_backfill_command, needs_posix=True)
    return parser


def _require_posix(args: argparse.Namespace) -> None:
    if args.needs_posix and sys.platform == 'win32':
        raise ScorerError(f'{args.command} needs POSIX (venv/bin/python, flock); run it on macOS or Linux')


def main(argv: Sequence[str] | None = None) -> int:
    """Run one subcommand and return its exit code."""
    args = _parser().parse_args(argv)
    try:
        _require_posix(args)
        return int(args.handler(args))
    except (ScorerError, EditError, ReferenceRejectedError, OSError) as error:
        print(f'score.py: {error}', file=sys.stderr)
        return EXIT_CANNOT_RUN
    except KeyboardInterrupt:
        print('score.py: interrupted', file=sys.stderr)
        return EXIT_INTERRUPTED


if __name__ == '__main__':
    sys.exit(main())
