#!/usr/bin/env python3
"""Verdict-parity speed scorer (#1109): time pytest-gremlins on pinned real projects, and only if verdicts match.

    score.py prepare --ref REF            # fetch pinned projects, build the venvs; needs the network the first time
    score.py run --ref REF                # score REF: cold and edit-loop timings, verdict parity for both
    score.py compare BASELINE CANDIDATE   # speedup per project and scenario, or why there is none
    score.py regenerate [--force]         # rebuild the checked-in reference verdicts from REF (default HEAD)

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

Exit codes: 0 ok, 1 parity or work check failed, 2 the scorer could not run.
"""

from __future__ import annotations

import argparse
from collections.abc import (
    Mapping,
    Sequence,
)
import datetime
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time
import tomllib
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from benchmarks.score_core import (
    SCENARIOS,
    ReferenceVerdicts,
    apply_edit,
    build_reference,
    check_parity,
    compare_results,
    summarize,
    verdicts_from_report,
)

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
EXIT_FAILED = 1
EXIT_CANNOT_RUN = 2


class ScorerError(Exception):
    """The scorer could not run; the message says why."""


def cache_root() -> Path:
    """Where pinned checkouts, venvs and work trees live; ``PYTEST_GREMLINS_SCORER_CACHE`` overrides it."""
    override = os.environ.get('PYTEST_GREMLINS_SCORER_CACHE')
    return Path(override) if override is not None else Path.home() / '.cache' / 'pytest-gremlins-scorer'


def load_corpus(path: Path = CORPUS) -> dict[str, dict[str, Any]]:
    """Read the manifest's projects."""
    projects: dict[str, dict[str, Any]] = tomllib.loads(path.read_text(encoding='utf-8'))['projects']
    return projects


def _run(command: Sequence[str], cwd: Path | None = None) -> str:
    completed = subprocess.run(command, cwd=cwd, capture_output=True, text=True, check=False)
    if completed.returncode != 0:
        raise ScorerError(f'{" ".join(command)} failed ({completed.returncode}):\n{completed.stdout}{completed.stderr}')
    return completed.stdout


def resolve_ref(ref: str) -> str:
    """Return the full commit SHA ``ref`` names in this repository."""
    return _run([GIT, 'rev-parse', '--verify', f'{ref}^{{commit}}'], REPO_ROOT).strip()


def ensure_checkout(name: str, project: dict[str, Any]) -> Path:
    """Fetch the project at its pinned commit once; later calls need no network."""
    checkout = cache_root() / 'checkouts' / f'{name}-{project["commit"]}'
    if not (checkout / '.git').is_dir():
        shutil.rmtree(checkout, ignore_errors=True)
        checkout.parent.mkdir(parents=True, exist_ok=True)
        _run([GIT, 'clone', '--quiet', '--no-checkout', project['url'], str(checkout)])
        _run([GIT, 'checkout', '--quiet', '--detach', project['commit']], checkout)
    head = _run([GIT, 'rev-parse', 'HEAD'], checkout).strip()
    if head != project['commit']:
        raise ScorerError(f'{name} checkout is at {head}, not the pinned {project["commit"]}')
    return checkout


def materialize(checkout: Path, work: Path) -> None:
    """Replace ``work`` with a fresh copy of the pinned tree; the path is stable because cache keys include it."""
    shutil.rmtree(work, ignore_errors=True)
    shutil.copytree(checkout, work, ignore=shutil.ignore_patterns('.git'))


def ensure_environment(name: str, project: dict[str, Any], gremlins_sha: str, python: str) -> tuple[Path, Path]:
    """Build the venv for this ref and project once; return its interpreter and the project's work tree."""
    tag = f'{gremlins_sha[:12]}-py{python}-{name}'
    venv = cache_root() / 'venvs' / tag
    work = cache_root() / 'work' / tag
    interpreter = venv / 'bin' / 'python'
    if not (venv / '.ready').is_file():
        shutil.rmtree(venv, ignore_errors=True)
        materialize(ensure_checkout(name, project), work)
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
                *project['requirements'],
                gremlins,
            ]
        )
        (venv / '.ready').write_text(gremlins_sha, encoding='utf-8')
    return interpreter, work


def interpreter_version(interpreter: Path) -> str:
    """The version of the venv's interpreter, which is what the timings ran on."""
    return _run([str(interpreter), '-c', 'import platform; print(platform.python_version())']).strip()


def project_environment(project: dict[str, Any], base: Mapping[str, str]) -> dict[str, str]:
    """Return ``base`` with the manifest's optional ``env`` table applied, e.g. a fixed hypothesis seed."""
    overrides = {str(key): str(value) for key, value in project.get('env', {}).items()}
    return {**base, **overrides}


def run_gremlins(
    interpreter: Path, work: Path, project: dict[str, Any], gremlins_args: Sequence[str]
) -> dict[str, Any]:
    """Run pytest-gremlins once in ``work`` and return its timing, cache evidence and verdicts.

    Raises:
        ScorerError: When the run wrote no report, so a stale one can never be scored.
    """
    report_file = work / REPORT_PATH
    report_file.unlink(missing_ok=True)
    command = [
        str(interpreter), '-m', 'pytest', '-p', 'no:cacheprovider', '--gremlins',
        f'--gremlin-targets={project["gremlin_targets"]}', *project['pytest_args'], *gremlins_args,
        '--gremlin-report=json', '-q',
    ]  # fmt: skip
    load = os.getloadavg()[0]
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            cwd=work,
            capture_output=True,
            text=True,
            check=False,
            timeout=project['timeout_seconds'],
            env=project_environment(project, os.environ),
        )
    except subprocess.TimeoutExpired as error:
        raise ScorerError(f'run exceeded {project["timeout_seconds"]}s') from error
    seconds = time.monotonic() - started
    if not report_file.is_file():
        raise ScorerError(f'pytest-gremlins wrote no report (exit {completed.returncode}):\n{completed.stdout[-2000:]}')
    verdicts = verdicts_from_report(json.loads(report_file.read_text(encoding='utf-8')), work)
    cache = CACHE_SUMMARY.search(completed.stdout)
    return {
        'seconds': seconds,
        'gremlins_tested': int(cache.group(2)) if cache else len(verdicts),
        'cache_hits': int(cache.group(1)) if cache else 0,
        'load_avg': load,
        'verdicts': verdicts,
    }


def apply_manifest_edit(work: Path, project: dict[str, Any]) -> None:
    """Apply the project's scripted one-line edit to ``work``."""
    edit = project['edit']
    target = work / edit['file']
    target.write_text(apply_edit(target.read_text(encoding='utf-8'), edit['old'], edit['new']), encoding='utf-8')


def load_references(
    names: Sequence[str], directory: Path = REFERENCE_DIR, corpus: dict[str, dict[str, Any]] | None = None
) -> dict[str, dict[str, ReferenceVerdicts]]:
    """Read the checked-in reference verdicts of each project.

    Raises:
        ScorerError: When a reference was made for another tag or another edit than the manifest pins now.
    """
    pins = load_corpus() if corpus is None else corpus
    references: dict[str, dict[str, ReferenceVerdicts]] = {}
    for name in names:
        document = json.loads((directory / f'{name}.json').read_text(encoding='utf-8'))
        if document['tag'] != pins[name]['tag'] or document['edit'] != pins[name]['edit']:
            raise ScorerError(
                f'the {name} reference was made for {document["tag"]} and another edit than the manifest pins '
                f'({pins[name]["tag"]}); regenerate it with `score.py regenerate --force`'
            )
        references[name] = {
            scenario: ReferenceVerdicts(
                verdicts=document['scenarios'][scenario]['verdicts'],
                unstable=tuple(document['scenarios'][scenario]['unstable']),
            )
            for scenario in SCENARIOS
        }
    return references


def score_project(
    name: str, project: dict[str, Any], interpreter: Path, work: Path, *, repeats: int, gremlins_args: Sequence[str]
) -> dict[str, Any]:
    """Run both scenarios ``repeats`` times; each repeat is a fresh tree, a cold run, the edit, then a warm re-run."""
    checkout = ensure_checkout(name, project)
    runs: dict[str, list[dict[str, Any]]] = {scenario: [] for scenario in SCENARIOS}
    for repeat in range(repeats):
        materialize(checkout, work)
        runs['cold'].append(run_gremlins(interpreter, work, project, gremlins_args))
        apply_manifest_edit(work, project)
        runs['edit_loop'].append(run_gremlins(interpreter, work, project, gremlins_args))
        print(
            f'{name} repeat {repeat + 1}/{repeats}: cold {runs["cold"][-1]["seconds"]:.1f}s, '
            f'edit loop {runs["edit_loop"][-1]["seconds"]:.1f}s',
            flush=True,
        )
    return {'scenarios': {scenario: {'runs': runs[scenario]} for scenario in SCENARIOS}}


def _selected(corpus: dict[str, dict[str, Any]], only: Sequence[str] | None) -> dict[str, dict[str, Any]]:
    unknown = set(only or ()) - corpus.keys()
    if unknown:
        raise ScorerError(f'unknown project: {", ".join(sorted(unknown))}')
    return {name: project for name, project in corpus.items() if only is None or name in only}


def _print_scores(document: dict[str, Any], references: dict[str, dict[str, ReferenceVerdicts]]) -> bool:
    ok = True
    for name, scored in document['projects'].items():
        for scenario in SCENARIOS:
            runs = scored['scenarios'][scenario]['runs']
            timing = summarize([run['seconds'] for run in runs])
            problems = {p for run in runs for p in check_parity(references[name][scenario], run['verdicts']).problems()}
            excluded = check_parity(references[name][scenario], runs[0]['verdicts']).unstable_excluded
            tested = sorted({run['gremlins_tested'] for run in runs})
            print(
                f'{name} {scenario}: median {timing.median:.1f}s spread {timing.spread:.1f}s '
                f'({timing.low:.1f}-{timing.high:.1f}) gremlins re-tested (not test executions) {tested} '
                f'parity {"FAIL" if problems else "PASS"} unstable_excluded {len(excluded)}'
            )
            for problem in sorted(problems):
                print(f'  {problem}')
            ok = ok and not problems
    return ok


def _run_command(args: argparse.Namespace) -> int:
    corpus = _selected(load_corpus(args.corpus), args.project)
    sha = resolve_ref(args.ref)
    references = load_references(list(corpus), args.reference_dir, load_corpus(args.corpus))
    document: dict[str, Any] = {
        'schema': 1,
        'ref': args.ref,
        'ref_sha': sha,
        'node': platform.node(),
        'system': platform.platform(),
        'started_at': datetime.datetime.now(datetime.UTC).isoformat(timespec='seconds'),
        'repeats': args.repeats,
        'gremlins_args': list(args.gremlins_arg or DEFAULT_GREMLINS_ARGS),
        'corpus': {name: {'url': p['url'], 'tag': p['tag'], 'commit': p['commit']} for name, p in corpus.items()},
        'projects': {},
    }
    for name, project in corpus.items():
        interpreter, work = ensure_environment(name, project, sha, args.python)
        document['python'] = interpreter_version(interpreter)
        document['projects'][name] = score_project(
            name, project, interpreter, work, repeats=args.repeats, gremlins_args=document['gremlins_args']
        )
    out = args.out or RESULTS_DIR / f'score_{args.ref.replace("/", "-")}_{time.strftime("%Y%m%d-%H%M%S")}.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(document, indent=1, sort_keys=True), encoding='utf-8')
    print(f'wrote {out}')
    ok = _print_scores(document, references)
    comparison = compare_results(document, document, references)
    for problem in comparison.problems:
        if 'did no work' in problem:
            print(problem)
            ok = False
    return 0 if ok else EXIT_FAILED


def _compare_command(args: argparse.Namespace) -> int:
    baseline = json.loads(args.baseline.read_text(encoding='utf-8'))
    candidate = json.loads(args.candidate.read_text(encoding='utf-8'))
    shared = sorted(baseline['projects'].keys() & candidate['projects'].keys())
    comparison = compare_results(
        baseline,
        candidate,
        load_references(shared, args.reference_dir, load_corpus(args.corpus)),
        allow_cross_machine=args.allow_cross_machine,
    )
    if comparison.refusal is not None:
        print(comparison.refusal, file=sys.stderr)
        return EXIT_CANNOT_RUN
    if baseline.get('gremlins_args') != candidate.get('gremlins_args'):
        print(
            f'warning: gremlins arguments differ: {baseline.get("gremlins_args")} vs {candidate.get("gremlins_args")}'
        )
    for row in comparison.rows:
        speedup = f'{row.speedup:.2f}x' if row.speedup is not None else 'no speedup reported'
        print(
            f'{row.project} {row.scenario}: {row.change} ({speedup}); baseline {row.baseline.median:.1f}s '
            f'+/-{row.baseline.spread:.1f}, candidate {row.candidate.median:.1f}s +/-{row.candidate.spread:.1f}'
        )
        for problem in row.parity_problems:
            print(f'  {problem}')
    for problem in comparison.problems:
        if 'did no work' in problem:
            print(problem)
    return 0 if comparison.ok else EXIT_FAILED


def _prepare_command(args: argparse.Namespace) -> int:
    sha = resolve_ref(args.ref)
    for name, project in _selected(load_corpus(args.corpus), args.project).items():
        ensure_environment(name, project, sha, args.python)
        print(f'{name}: ready for {sha[:12]}')
    return 0


def _reference_runs(
    interpreter: Path, work: Path, project: dict[str, Any], checkout: Path, *, edited: bool
) -> list[dict[str, str]]:
    runs: list[dict[str, str]] = []
    for _ in range(REFERENCE_RUNS):
        materialize(checkout, work)
        if edited:
            apply_manifest_edit(work, project)
        runs.append(run_gremlins(interpreter, work, project, [])['verdicts'])
    return runs


def _reference_document(
    name: str, project: dict[str, Any], ref: str, scenarios: dict[str, ReferenceVerdicts]
) -> dict[str, Any]:
    return {
        'schema': 1,
        'project': name,
        'tag': project['tag'],
        'generated_from': ref,
        'configuration': 'sequential, no cache, no batch',
        'runs': REFERENCE_RUNS,
        'edit': project['edit'],
        'scenarios': {
            scenario: {'verdicts': dict(sorted(ref.verdicts.items())), 'unstable': list(ref.unstable)}
            for scenario, ref in scenarios.items()
        },
    }


def _regenerate_command(args: argparse.Namespace) -> int:
    sha = resolve_ref(args.ref)
    for name, project in _selected(load_corpus(args.corpus), args.project).items():
        interpreter, work = ensure_environment(name, project, sha, args.python)
        checkout = ensure_checkout(name, project)
        scenarios = {
            'cold': build_reference(_reference_runs(interpreter, work, project, checkout, edited=False)),
            'edit_loop': build_reference(_reference_runs(interpreter, work, project, checkout, edited=True)),
        }
        target = args.reference_dir / f'{name}.json'
        fresh = _reference_document(name, project, args.ref, scenarios)
        if target.is_file():
            old = load_references([name], args.reference_dir, load_corpus(args.corpus))[name]
            differences = [
                f'{scenario}: {line}'
                for scenario in SCENARIOS
                for line in check_parity(old[scenario], scenarios[scenario].verdicts).problems()
            ]
            print(f'{name}: {len(differences)} per-gremlin differences from the checked-in reference')
            for line in differences:
                print(f'  {line}')
            if not args.force:
                print(f'refusing to overwrite {target} without --force', file=sys.stderr)
                return EXIT_FAILED
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(fresh, indent=1, sort_keys=True) + '\n', encoding='utf-8')
        print(f'wrote {target}')
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(required=True)

    def common(command: argparse.ArgumentParser, default_ref: str | None) -> None:
        command.add_argument(
            '--ref', default=default_ref, required=default_ref is None, help='git ref of pytest-gremlins'
        )
        command.add_argument('--project', action='append', help='only this project (repeatable)')
        command.add_argument('--python', default=DEFAULT_PYTHON, help='interpreter for the venvs (default %(default)s)')
        command.add_argument('--corpus', type=Path, default=CORPUS, help='the manifest of pinned projects')
        command.add_argument('--reference-dir', type=Path, default=REFERENCE_DIR, help='the reference verdict files')

    prepare = commands.add_parser('prepare', help='fetch pinned projects and build venvs (untimed)')
    common(prepare, None)
    prepare.set_defaults(handler=_prepare_command)

    run = commands.add_parser('run', help='score a ref')
    common(run, None)
    run.add_argument('--repeats', type=int, default=DEFAULT_REPEATS)
    run.add_argument('--gremlins-arg', action='append', help='replace the default pytest-gremlins options (repeatable)')
    run.add_argument('--out', type=Path, help='result file (default benchmarks/results/score_<ref>_<time>.json)')
    run.set_defaults(handler=_run_command)

    compare = commands.add_parser('compare', help='compare two score files')
    compare.add_argument('baseline', type=Path)
    compare.add_argument('candidate', type=Path)
    compare.add_argument(
        '--allow-cross-machine', action='store_true', help='compare files from different machines or Pythons'
    )
    compare.add_argument('--reference-dir', type=Path, default=REFERENCE_DIR)
    compare.add_argument('--corpus', type=Path, default=CORPUS)
    compare.set_defaults(handler=_compare_command)

    regenerate = commands.add_parser('regenerate', help='rebuild the checked-in reference verdicts')
    common(regenerate, 'HEAD')
    regenerate.add_argument('--force', action='store_true', help='overwrite an existing reference')
    regenerate.set_defaults(handler=_regenerate_command)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run one subcommand and return its exit code."""
    args = _parser().parse_args(argv)
    try:
        return int(args.handler(args))
    except ScorerError as error:
        print(f'score.py: {error}', file=sys.stderr)
        return EXIT_CANNOT_RUN


if __name__ == '__main__':
    sys.exit(main())
