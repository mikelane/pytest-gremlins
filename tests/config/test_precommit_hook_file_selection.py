"""Commit-stage uv hooks (issue #583) select the files the remote hooks they replaced did.

The remote hooks issue #583 replaced declared ``types_or: [python, pyi]`` (the type-check hook, which issue #1150
then replaced with ty) and ``types_or: [python, pyi, jupyter]`` (ruff-pre-commit).
Selection is decided by pre-commit's own ``Classifier`` over hooks loaded with ``load_config``, so
the config's ``files``, ``exclude``, ``types``, ``types_or`` and ``exclude_types`` are applied exactly
as ``pre-commit run`` applies them.

Third-party imports here must stay covered by test_tox_testenv_provides_test_imports.py (manual sync).
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import TYPE_CHECKING

# These imports couple the test to pre-commit internals (it has no public file-classification API);
# tox pins pre-commit below 5 so a major release cannot break tox runs unnoticed.
from pre_commit.clientlib import load_config
from pre_commit.commands.run import Classifier
from pre_commit.hook import Hook
from pre_commit.prefix import Prefix
import pytest

from tests.json_documents import (
    json_list,
    json_object,
    json_objects,
    json_text,
)
from tests.ty_gated_paths import (
    TY_CHECKED_DIRECTORIES,
    TY_CHECKED_ROOT_FILES,
    TY_PYTHON_VERSIONS,
    locked_ty_check_command,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tests.json_documents import (
        JsonObject,
    )

PRE_COMMIT_CONFIG_PATH = Path(__file__).resolve().parents[2] / '.pre-commit-config.yaml'

RUFF_HOOK_IDS = ['ruff-check-commit', 'ruff-format-commit']
TY_COMMIT_HOOK_ID = 'ty-commit'
TY_PUSH_HOOK_ID = 'ty'
ALL_COMMIT_HOOK_IDS = [*RUFF_HOOK_IDS, TY_COMMIT_HOOK_ID]
_OTHER_TYPE_CHECKER = re.compile(r'\b(?:mypy|pyright|pyre|pytype|basedpyright)\b')


def _find_hook_by_id(hook_id: str) -> Hook:
    config = json_object(load_config(str(PRE_COMMIT_CONFIG_PATH)))
    hook_config: JsonObject | None = next(
        (
            hook
            for repo in json_objects(config['repos'])
            for hook in json_objects(repo['hooks'])
            if hook['id'] == hook_id
        ),
        None,
    )
    assert hook_config is not None, f'hook {hook_id!r} missing from .pre-commit-config.yaml'
    return Hook.create('local', Prefix(str(PRE_COMMIT_CONFIG_PATH.parent)), hook_config)


def _labeled_ty_runs_chained_with_and() -> str:
    """Return the pre-push entry: each version's run, labeled on stderr, joined by ``&&`` so any failure fails it."""
    runs = [
        part
        for version in TY_PYTHON_VERSIONS
        for part in (f'echo "ty check at Python {version}" >&2', locked_ty_check_command(version))
    ]
    return f"bash -c '{' && '.join(runs)}'"


def _hook_text(hook: JsonObject) -> str:
    """Return a hook's id and entry; a remote hook has no ``entry`` key, so its id is what names its tool."""
    return f'{json_text(hook["id"])} {json_text(hook.get("entry", ""))}'


def _hook_configs() -> list[JsonObject]:
    config = json_object(load_config(str(PRE_COMMIT_CONFIG_PATH)))
    return [hook for repo in json_objects(config['repos']) for hook in json_objects(repo['hooks'])]


def _stale_ci_skip_ids(config: Mapping[str, object]) -> list[str]:
    defined_ids = {
        json_text(hook['id']) for repo in json_objects(config['repos']) for hook in json_objects(repo['hooks'])
    }
    skipped_ids = [json_text(hook_id) for hook_id in json_list(json_object(config.get('ci', {})).get('skip', []))]
    return [hook_id for hook_id in skipped_ids if hook_id not in defined_ids]


def _selected_filenames(hook_id: str, filename: str, workdir: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Return what pre-commit passes the hook when ``filename`` is staged (Classifier needs the file on disk)."""
    (workdir / filename).parent.mkdir(parents=True, exist_ok=True)
    (workdir / filename).touch()
    monkeypatch.chdir(workdir)
    return list(Classifier([filename]).filenames_for_hook(_find_hook_by_id(hook_id)))


@pytest.mark.medium
class DescribeCommitStageUvHooks:
    @pytest.mark.parametrize('hook_id', ALL_COMMIT_HOOK_IDS)
    @pytest.mark.parametrize(
        'filename', ['src/pytest_gremlins/_mod.py', 'src/pytest_gremlins/_stub.pyi', 'tests/test_x.py']
    )
    def it_selects_python_and_stub_sources_under_src_and_tests(
        self, hook_id: str, filename: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert _selected_filenames(hook_id, filename, tmp_path, monkeypatch) == [filename]

    @pytest.mark.parametrize('hook_id', RUFF_HOOK_IDS)
    def it_selects_notebooks_for_ruff(self, hook_id: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        assert _selected_filenames(hook_id, 'tests/notebook.ipynb', tmp_path, monkeypatch) == ['tests/notebook.ipynb']

    @pytest.mark.parametrize('hook_id', RUFF_HOOK_IDS)
    @pytest.mark.parametrize('filename', ['README.md', 'tox.ini'])
    def it_skips_non_python_files_for_ruff(
        self, hook_id: str, filename: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert _selected_filenames(hook_id, filename, tmp_path, monkeypatch) == []

    @pytest.mark.parametrize('directory', TY_CHECKED_DIRECTORIES)
    def it_selects_python_files_under_every_directory_ty_gates(
        self, directory: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        filename = f'{directory}/_mod.py'

        assert _selected_filenames(TY_COMMIT_HOOK_ID, filename, tmp_path, monkeypatch) == [filename]

    @pytest.mark.parametrize('filename', TY_CHECKED_ROOT_FILES)
    def it_selects_every_root_file_ty_gates(
        self, filename: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert _selected_filenames(TY_COMMIT_HOOK_ID, filename, tmp_path, monkeypatch) == [filename]

    @pytest.mark.parametrize('filename', ['src/pytest_gremlins/notes.md', 'docs/conf.py', 'noxfile.py'])
    def it_skips_files_ty_does_not_check(self, filename: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        assert _selected_filenames(TY_COMMIT_HOOK_ID, filename, tmp_path, monkeypatch) == []

    def it_checks_the_gated_paths_at_the_oldest_python_in_the_commit_hook(self) -> None:
        entry = json_text(next(hook['entry'] for hook in _hook_configs() if hook['id'] == TY_COMMIT_HOOK_ID))

        assert entry == locked_ty_check_command(TY_PYTHON_VERSIONS[0])

    def it_names_the_missing_hook_when_the_id_is_unknown(self) -> None:
        with pytest.raises(AssertionError, match="hook 'no-such-hook' missing"):
            _find_hook_by_id('no-such-hook')

    @pytest.mark.parametrize('hook_id', ALL_COMMIT_HOOK_IDS)
    def it_runs_commit_hooks_through_the_locked_uv_environment(self, hook_id: str) -> None:
        entry = json_text(next(hook['entry'] for hook in _hook_configs() if hook['id'] == hook_id))

        assert entry.startswith('uv run --frozen '), f'{hook_id} must run its tool from uv.lock, got {entry!r}'

    @pytest.mark.parametrize('python_version', TY_PYTHON_VERSIONS)
    def it_runs_ty_at_each_python_version_in_the_pre_push_hook(self, python_version: str) -> None:
        entry = json_text(next(hook['entry'] for hook in _hook_configs() if hook['id'] == TY_PUSH_HOOK_ID))

        assert locked_ty_check_command(python_version) in entry

    def it_fails_the_pre_push_hook_when_ty_fails_at_either_python_version(self) -> None:
        # Pinned whole: a substring check passes ``A; B`` or ``A && B || true``, which hide a 3.11 failure.
        entry = json_text(next(hook['entry'] for hook in _hook_configs() if hook['id'] == TY_PUSH_HOOK_ID))

        assert entry == _labeled_ty_runs_chained_with_and()

    def it_runs_the_ty_commit_hook_at_commit_time_on_the_whole_tree(self) -> None:
        hook = next(hook for hook in _hook_configs() if hook['id'] == TY_COMMIT_HOOK_ID)

        assert (hook['stages'], hook['pass_filenames']) == (['pre-commit'], False)

    def it_runs_no_type_checker_but_ty(self) -> None:
        other_checkers = [hook['id'] for hook in _hook_configs() if _OTHER_TYPE_CHECKER.search(_hook_text(hook))]

        assert other_checkers == []

    def it_runs_the_ty_pre_push_hook_on_every_push_without_filenames(self) -> None:
        hook = next(hook for hook in _hook_configs() if hook['id'] == TY_PUSH_HOOK_ID)

        assert (hook['stages'], hook['always_run'], hook['pass_filenames']) == (['pre-push'], True, False)

    def it_lists_only_existing_hook_ids_in_ci_skip(self) -> None:
        assert _stale_ci_skip_ids(load_config(str(PRE_COMMIT_CONFIG_PATH))) == []

    def it_names_ci_skip_ids_that_no_hook_defines(self) -> None:
        config = {'repos': [{'hooks': [{'id': 'real'}]}], 'ci': {'skip': ['real', 'ruff-check-fix']}}

        assert _stale_ci_skip_ids(config) == ['ruff-check-fix']
