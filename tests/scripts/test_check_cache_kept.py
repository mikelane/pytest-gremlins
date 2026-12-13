"""Tests for scripts/check_cache_kept.py -- the release gate on verdict code changes without a cache bump (#877)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
from typing import (
    TYPE_CHECKING,
)

import pytest
import yaml

from tests.json_documents import (
    json_objects,
    json_text,
)

if TYPE_CHECKING:
    from types import ModuleType

    from tests.json_documents import JsonObject

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f'{name}.py')
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(SCRIPTS))
try:
    docs_gate = _load('check_release_docs')
    checker = _load('check_cache_kept')
finally:
    sys.path.remove(str(SCRIPTS))

PREVIOUS = checker.Markers(cache_version='3', runner_fidelity_version='rf21')
CHANGED = ['src/pytest_gremlins/cache/key.py', 'src/pytest_gremlins/plugin.py']
RAISED = checker.Markers(cache_version='9', runner_fidelity_version=PREVIOUS.runner_fidelity_version)


def _entry(preamble: str = '', body: str = '### Fix\n\n- **A fix.** (no docs: test)\n') -> str:
    return f'# Changelog\n\n## v1.14.0 (2026-11-01)\n\n{preamble}\n{body}\n## v1.13.1 (2026-10-28)\n\nOld.\n'


@pytest.mark.small
class DescribeCheckCacheKept:
    def it_passes_when_no_guarded_file_changed(self) -> None:
        assert checker.check_cache_kept([], PREVIOUS, PREVIOUS, preamble='') == []

    def it_fails_naming_the_changed_files_when_nothing_was_raised_and_no_line_exists(self) -> None:
        problems = checker.check_cache_kept(CHANGED, PREVIOUS, PREVIOUS, preamble='Prose.\n')

        assert len(problems) == 1
        assert all(path in problems[0] for path in CHANGED)
        assert '(cache kept: <reason>)' in problems[0]

    @pytest.mark.parametrize(
        'head',
        [
            checker.Markers(cache_version='4', runner_fidelity_version='rf21'),
            checker.Markers(cache_version='3', runner_fidelity_version='rf22'),
        ],
    )
    def it_passes_when_either_marker_was_raised(self, head: object) -> None:
        assert checker.check_cache_kept(CHANGED, PREVIOUS, head, preamble='') == []

    def it_passes_when_a_reason_is_given(self) -> None:
        preamble = 'Intro.\n\n(cache kept: only log wording changed)\n'

        assert checker.check_cache_kept(CHANGED, PREVIOUS, PREVIOUS, preamble=preamble) == []

    @pytest.mark.parametrize('line', ['(cache kept:)', '(cache kept:    )', '(cache kept: \t)'])
    def it_fails_when_the_reason_is_empty(self, line: str) -> None:
        problems = checker.check_cache_kept(CHANGED, PREVIOUS, PREVIOUS, preamble=f'{line}\n')

        assert len(problems) == 1
        assert 'empty' in problems[0]

    @pytest.mark.parametrize(
        'line',
        [
            '    (cache kept: x)',
            '\t(cache kept: x)',
            ' \t(cache kept: x)',
            '  \t(cache kept: x)',
            '   \t(cache kept: x)',
        ],
    )
    def it_ignores_a_line_inside_an_indented_code_block(self, line: str) -> None:
        preamble = f'Intro.\n\n{line}\n'

        assert checker.cache_kept_reasons(preamble) == []

    def it_reads_a_line_indented_by_three_spaces_as_prose(self) -> None:
        assert checker.cache_kept_reasons('Intro.\n\n   (cache kept: x)\n') == ['x']

    @pytest.mark.parametrize('line', ['(Cache kept: x)', '(CACHE KEPT: x)'])
    def it_hints_at_the_expected_spelling_when_the_case_differs(self, line: str) -> None:
        problems = checker.check_cache_kept(CHANGED, PREVIOUS, PREVIOUS, preamble=f'Intro.\n\n{line}\n')

        assert problems == [
            'the (cache kept: <reason>) line must be spelled in lowercase, exactly as shown, to be recognized'
        ]

    @pytest.mark.parametrize(
        'preamble',
        ['Intro.\n\n    (cache kept: x)\n', 'Intro `(cache kept: x)` here\n', 'Intro.\n\n    (Cache kept: x)\n'],
    )
    def it_gives_the_generic_problem_when_the_line_is_only_inside_code(self, preamble: str) -> None:
        problems = checker.check_cache_kept(CHANGED, PREVIOUS, PREVIOUS, preamble=preamble)

        assert problems == [
            'guarded code changed since the previous release (src/pytest_gremlins/cache/key.py, '
            'src/pytest_gremlins/plugin.py), but neither CACHE_VERSION nor RUNNER_FIDELITY_VERSION was raised. '
            'Raise one, or keep the cache on purpose with a line (cache kept: <reason>) in the changelog entry, '
            'before its first "###" heading.'
        ]

    @pytest.mark.parametrize(
        ('changed', 'head', 'expected'),
        [
            (CHANGED, PREVIOUS, True),
            ([], PREVIOUS, False),
            (CHANGED, RAISED, False),
        ],
        ids=['guarded-change-no-raise', 'no-guarded-change', 'marker-raised'],
    )
    def it_needs_a_line_only_when_guarded_code_changed_and_no_marker_was_raised(
        self, changed: list[str], head: object, expected: bool
    ) -> None:
        assert checker.needs_cache_kept_line(changed, PREVIOUS, head) is expected

    def it_passes_when_one_of_two_lines_has_a_reason(self) -> None:
        preamble = '(cache kept:)\n(cache kept: logging only)\n'

        assert checker.check_cache_kept(CHANGED, PREVIOUS, PREVIOUS, preamble=preamble) == []

    def it_keeps_a_reason_that_contains_parentheses(self) -> None:
        preamble = '(cache kept: renames only (no behavior change))\n'

        assert checker.check_cache_kept(CHANGED, PREVIOUS, PREVIOUS, preamble=preamble) == []


@pytest.mark.small
class DescribeEntryPreamble:
    def it_returns_the_prose_before_the_first_section_heading(self) -> None:
        changelog = _entry(preamble='Summary.\n\n(cache kept: logging only)\n')

        preamble = docs_gate.entry_preamble(changelog, '1.14.0')

        assert preamble is not None
        assert '(cache kept: logging only)' in preamble
        assert 'A fix.' not in preamble

    def it_returns_nothing_for_a_missing_entry(self) -> None:
        assert docs_gate.entry_preamble(_entry(), '9.9.9') is None

    def it_ignores_html_comments(self) -> None:
        changelog = _entry(preamble='<!-- (cache kept: hidden) -->\n')

        assert '(cache kept' not in (docs_gate.entry_preamble(changelog, '1.14.0') or '')

    def it_ignores_fenced_code(self) -> None:
        changelog = _entry(preamble='```\n(cache kept: fenced)\n```\n')

        assert '(cache kept' not in (docs_gate.entry_preamble(changelog, '1.14.0') or '')

    def it_ignores_code_spans(self) -> None:
        changelog = _entry(preamble='Write `(cache kept: <reason>)` to keep it.\n')

        assert checker.cache_kept_reasons(docs_gate.entry_preamble(changelog, '1.14.0') or '') == []

    def it_does_not_accept_the_line_under_a_section(self) -> None:
        changelog = _entry(body='### Fix\n\n- **A fix.** (no docs: x) (cache kept: wrong place)\n')

        assert checker.cache_kept_reasons(docs_gate.entry_preamble(changelog, '1.14.0') or '') == []

    def it_leaves_the_docs_gate_passing_when_the_line_is_in_the_prose(self) -> None:
        changelog = _entry(preamble='(cache kept: logging only)\n')

        class _NoSite:
            def anchors_of(self, page: str) -> frozenset[str] | None:  # noqa: ARG002
                return None

        assert docs_gate.find_problems(changelog, '1.14.0', _NoSite()) == []


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        [checker.GIT, '-c', 'user.name=t', '-c', 'user.email=t@example.com', '-c', 'commit.gpgsign=false', *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    work = tmp_path / 'work'
    work.mkdir()
    _git(work, 'init', '-q')
    (work / 'f.txt').write_text('a\n', encoding='utf-8')
    _git(work, 'add', '.')
    _git(work, 'commit', '-q', '-m', 'one')
    _git(work, 'tag', 'v1.0.0')
    (work / 'f.txt').write_text('b\n', encoding='utf-8')
    _git(work, 'commit', '-q', '-am', 'two')
    _git(work, 'tag', 'v1.1.0')
    return work


@pytest.mark.medium
class DescribePreviousReleaseTag:
    def it_finds_the_newest_release_tag_reachable_from_head(self, repo: Path) -> None:
        assert checker.previous_release_tag('1.2.0', repo) == 'v1.1.0'

    def it_does_not_count_the_tag_being_released(self, repo: Path) -> None:
        assert checker.previous_release_tag('1.1.0', repo) == 'v1.0.0'

    def it_counts_every_tag_when_no_version_is_being_released(self, repo: Path) -> None:
        assert checker.previous_release_tag(None, repo) == 'v1.1.0'

    def it_accepts_a_version_with_a_leading_v(self, repo: Path) -> None:
        assert checker.previous_release_tag('v1.1.0', repo) == 'v1.0.0'

    def it_returns_nothing_without_an_earlier_release_tag(self, repo: Path) -> None:
        _git(repo, 'tag', '-d', 'v1.0.0')

        assert checker.previous_release_tag('1.1.0', repo) is None


class _Git:
    """Stand-ins for the git-reading helpers, so main() runs without a repository."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        changed: list[str],
        head: object,
        tag: str | None = 'v1.13.1',
        tagged: bool = False,
    ) -> None:
        monkeypatch.setattr(checker, 'previous_release_tag', lambda *_: tag)
        monkeypatch.setattr(checker, 'released_markers', lambda *_: PREVIOUS)
        monkeypatch.setattr(checker, '_changed_guarded_files', lambda *_: changed)
        monkeypatch.setattr(checker, '_head_markers', lambda: head)
        monkeypatch.setattr(checker, '_is_tagged', lambda *_: tagged)


@pytest.fixture
def changelog(tmp_path: Path) -> Path:
    path = tmp_path / 'CHANGELOG.md'
    path.write_text(_entry(), encoding='utf-8')
    return path


@pytest.mark.medium
class DescribeMain:
    def it_exits_1_and_names_the_files_when_guarded_code_changed_without_a_marker(
        self, monkeypatch: pytest.MonkeyPatch, changelog: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        _Git(monkeypatch, changed=CHANGED, head=PREVIOUS)

        assert checker.main(['--newest', '--changelog', str(changelog)]) == 1
        assert CHANGED[0] in capsys.readouterr().out

    def it_exits_0_when_a_marker_was_raised(self, monkeypatch: pytest.MonkeyPatch, changelog: Path) -> None:
        _Git(monkeypatch, changed=CHANGED, head=checker.Markers(cache_version='4', runner_fidelity_version='rf21'))

        assert checker.main(['1.14.0', '--changelog', str(changelog)]) == 0

    def it_exits_0_when_the_entry_states_a_reason(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        _Git(monkeypatch, changed=CHANGED, head=PREVIOUS)
        path = tmp_path / 'CHANGELOG.md'
        path.write_text(_entry(preamble='(cache kept: logging only)\n'), encoding='utf-8')

        assert checker.main(['--newest', '--changelog', str(path)]) == 0

    def it_exits_0_without_a_changelog_entry_when_no_guarded_code_changed(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        _Git(monkeypatch, changed=[], head=PREVIOUS)
        path = tmp_path / 'CHANGELOG.md'
        path.write_text(_entry(), encoding='utf-8')

        assert checker.main(['1.14.0', '--changelog', str(path)]) == 0

    def it_exits_2_when_there_is_no_previous_release_tag(
        self, monkeypatch: pytest.MonkeyPatch, changelog: Path
    ) -> None:
        _Git(monkeypatch, changed=CHANGED, head=PREVIOUS, tag=None)

        assert checker.main(['--newest', '--changelog', str(changelog)]) == 2

    def it_exits_2_when_the_entry_is_missing_and_a_line_is_needed(
        self, monkeypatch: pytest.MonkeyPatch, changelog: Path
    ) -> None:
        _Git(monkeypatch, changed=CHANGED, head=PREVIOUS)

        assert checker.main(['9.9.9', '--changelog', str(changelog)]) == 2

    def it_exits_0_when_the_newest_entry_is_already_released(
        self, monkeypatch: pytest.MonkeyPatch, changelog: Path
    ) -> None:
        _Git(monkeypatch, changed=CHANGED, head=PREVIOUS, tagged=True)

        assert checker.main(['--newest', '--changelog', str(changelog)]) == 0

    @pytest.mark.parametrize('flag', ['--skip', '--force', '--bypass', '--no-check'])
    def it_has_no_flag_that_skips_the_check(self, flag: str) -> None:
        with pytest.raises(SystemExit):
            checker.main(['--newest', flag])


WORKFLOWS = Path(__file__).resolve().parents[2] / '.github' / 'workflows'
GATE = 'check_cache_kept.py'


def _steps(workflow: str, job: str) -> list[JsonObject]:
    jobs = yaml.safe_load((WORKFLOWS / workflow).read_text(encoding='utf-8'))['jobs']
    return json_objects(jobs[job]['steps'])


def _gate_step(workflow: str, job: str) -> dict[str, object]:
    return next(step for step in _steps(workflow, job) if GATE in json_text(step.get('run', '')))


def _index(workflow: str, job: str, text: str) -> int:
    return next(i for i, step in enumerate(_steps(workflow, job)) if text in json_text(step.get('run', '')))


@pytest.mark.medium
class DescribeWorkflowGate:
    @pytest.mark.parametrize(
        ('workflow', 'job', 'expected_if'),
        [
            ('ci.yml', 'docs', "needs.changes.outputs.changelog == 'true'"),
            ('ci.yml', 'release-pr', "steps.guard.outputs.version_changed == 'true'"),
            ('release.yml', 'verify-tag', None),
        ],
    )
    def it_runs_the_check_under_the_expected_condition_and_never_tolerates_failure(
        self, workflow: str, job: str, expected_if: str | None
    ) -> None:
        step = _gate_step(workflow, job)

        assert step.get('if') == expected_if
        assert 'continue-on-error' not in step

    def it_runs_in_the_changelog_pr_check_when_the_changelog_changes(self) -> None:
        step = _gate_step('ci.yml', 'docs')

        assert step['if'] == "needs.changes.outputs.changelog == 'true'"
        assert '--newest' in str(step['run'])

    def it_fetches_tags_in_the_changelog_pr_check(self) -> None:
        checkout = _steps('ci.yml', 'docs')[0]

        assert checkout['with'] == {'fetch-depth': 0}

    def it_checks_the_release_pr_version_only_when_the_version_changed_with_the_version_from_the_guard(self) -> None:
        step = _gate_step('ci.yml', 'release-pr')

        assert step['if'] == "steps.guard.outputs.version_changed == 'true'"
        assert step['env'] == {'VERSION': '${{ steps.guard.outputs.version }}'}
        assert '"$VERSION"' in str(step['run'])

    def it_checks_the_tag_being_released_after_checking_it_out(self) -> None:
        checkout = _index('release.yml', 'verify-tag', 'git checkout --detach "refs/tags/$RELEASE_TAG"')

        assert checkout < _index('release.yml', 'verify-tag', GATE)

    def it_runs_in_the_project_environment_so_the_guard_can_import_the_package(self) -> None:
        run = str(_gate_step('release.yml', 'verify-tag')['run'])

        assert '--no-project' not in run
        assert '"$RELEASE_TAG"' in run


GUARD_STUB = (
    'from pathlib import Path\n'
    "PACKAGE_ROOT = Path(__file__).resolve().parents[2] / 'src' / 'pytest_gremlins'\n"
    'def guarded_sources():\n'
    "    return sorted(PACKAGE_ROOT.rglob('*.py'))\n"
)
GATE_SCRIPTS = ('check_cache_kept.py', 'check_verdict_change.py', 'check_release_docs.py')


def _write(root: Path, relative: str, text: str) -> None:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')


def _changelog(*versions: str) -> str:
    entries = ''.join(f'## v{version} (2026-11-01)\n\nSummary.\n\n### Internal\n\n- Work.\n\n' for version in versions)
    return f'# Changelog\n\n{entries}'


def _commit(repo: Path, message: str) -> None:
    _git(repo, 'add', '.')
    _git(repo, 'commit', '-q', '-m', message)


@pytest.fixture
def released_project(tmp_path: Path) -> Path:
    """A project at v1.1.0 (a release that raised CACHE_VERSION), with guarded code changed again after it."""
    root = tmp_path / 'project'
    for script in GATE_SCRIPTS:
        _write(root, f'scripts/{script}', (SCRIPTS / script).read_text(encoding='utf-8'))
    _write(root, 'tests/cache/test_cache_version_guard.py', GUARD_STUB)
    _write(root, 'src/pytest_gremlins/cache/versions.py', 'CACHE_VERSION = 3\n')
    _write(root, 'src/pytest_gremlins/cache/incremental.py', "RUNNER_FIDELITY_VERSION = 'rf21'\n")
    _write(root, 'src/pytest_gremlins/plugin.py', 'A = 1\n')
    _write(root, 'CHANGELOG.md', _changelog('1.0.0'))
    _git(root, 'init', '-q')
    _commit(root, 'one')
    _git(root, 'tag', 'v1.0.0')
    _write(root, 'src/pytest_gremlins/plugin.py', 'A = 2\n')
    _write(root, 'src/pytest_gremlins/cache/versions.py', 'CACHE_VERSION = 4\n')
    _write(root, 'CHANGELOG.md', _changelog('1.1.0', '1.0.0'))
    _commit(root, 'two')
    _git(root, 'tag', 'v1.1.0')
    _write(root, 'src/pytest_gremlins/plugin.py', 'A = 3\n')
    _commit(root, 'unreleased guarded change')
    return root


def _run_gate(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(root / 'scripts' / GATE), *args],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.medium
class DescribeNewestEntryAgainstARealRepository:
    def it_does_not_ask_an_already_released_entry_to_justify_later_changes(self, released_project: Path) -> None:
        completed = _run_gate(released_project, '--newest')

        assert completed.returncode == 0, completed.stdout + completed.stderr
        assert 'cache kept' not in completed.stdout

    def it_fails_an_unreleased_entry_for_the_changes_since_the_last_release(self, released_project: Path) -> None:
        _write(released_project, 'CHANGELOG.md', _changelog('1.2.0', '1.1.0', '1.0.0'))
        _commit(released_project, 'changelog for 1.2.0')

        completed = _run_gate(released_project, '--newest')

        assert completed.returncode == 1, completed.stdout + completed.stderr
        assert 'src/pytest_gremlins/plugin.py' in completed.stdout

    def it_passes_an_unreleased_entry_that_keeps_the_cache_on_purpose(self, released_project: Path) -> None:
        changelog = _changelog('1.2.0', '1.1.0', '1.0.0').replace(
            'Summary.', 'Summary.\n\n(cache kept: renamed a constant)', 1
        )
        _write(released_project, 'CHANGELOG.md', changelog)
        _commit(released_project, 'changelog for 1.2.0')

        assert _run_gate(released_project, '--newest').returncode == 0
