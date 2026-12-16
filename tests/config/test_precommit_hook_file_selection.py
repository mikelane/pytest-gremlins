"""Commit-stage uv hooks (issue #583) select the files the remote hooks they replaced did.

The remote hooks issue #583 replaced declared ``types_or: [python, pyi]`` (mirrors-mypy, limited to
``src/`` by the local ``files`` filter) and ``types_or: [python, pyi, jupyter]`` (ruff-pre-commit).
Selection is decided by pre-commit's own ``Classifier`` over hooks loaded with ``load_config``, so
the config's ``files``, ``exclude``, ``types``, ``types_or`` and ``exclude_types`` are applied exactly
as ``pre-commit run`` applies them.

Third-party imports here must stay covered by test_tox_testenv_provides_test_imports.py (manual sync).
"""

from __future__ import annotations

from pathlib import Path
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

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tests.json_documents import (
        JsonObject,
    )

PRE_COMMIT_CONFIG_PATH = Path(__file__).resolve().parents[2] / '.pre-commit-config.yaml'

RUFF_HOOK_IDS = ['ruff-check-commit', 'ruff-format-commit']
ALL_COMMIT_HOOK_IDS = [*RUFF_HOOK_IDS, 'mypy-commit']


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

    @pytest.mark.parametrize('filename', ['src/pytest_gremlins/notes.md', 'docs/conf.py'])
    def it_skips_files_mypy_does_not_check(
        self, filename: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert _selected_filenames('mypy-commit', filename, tmp_path, monkeypatch) == []

    def it_names_the_missing_hook_when_the_id_is_unknown(self) -> None:
        with pytest.raises(AssertionError, match="hook 'no-such-hook' missing"):
            _find_hook_by_id('no-such-hook')

    @pytest.mark.parametrize('hook_id', ALL_COMMIT_HOOK_IDS)
    def it_runs_commit_hooks_through_the_locked_uv_environment(self, hook_id: str) -> None:
        entry = json_text(next(hook['entry'] for hook in _hook_configs() if hook['id'] == hook_id))

        assert entry.startswith('uv run --frozen '), f'{hook_id} must run its tool from uv.lock, got {entry!r}'

    def it_lists_only_existing_hook_ids_in_ci_skip(self) -> None:
        assert _stale_ci_skip_ids(load_config(str(PRE_COMMIT_CONFIG_PATH))) == []

    def it_names_ci_skip_ids_that_no_hook_defines(self) -> None:
        config = {'repos': [{'hooks': [{'id': 'real'}]}], 'ci': {'skip': ['real', 'ruff-check-fix']}}

        assert _stale_ci_skip_ids(config) == ['ruff-check-fix']
