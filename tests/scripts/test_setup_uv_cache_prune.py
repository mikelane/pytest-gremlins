"""Every setup-uv step that can save a cache prunes it first.

A step saves a cache when ``enable-cache`` is ``true`` or left at its default ``auto``, which counts as on for
``workflow_dispatch`` runs (release.yml and docs.yml are dispatched by hand). Only
``enable-cache: false`` opts out.

setup-uv v9.0.0 changed the ``prune-cache`` default from ``true`` to ``false`` (astral-sh/setup-uv#967). Without
pruning, each saved cache holds every downloaded wheel: PR #859's caches measured 109-129 MB per key, against
0-2 MB for the pruned v7.6.0 caches. The repo-wide Actions cache limit is 10 GB, so unpruned caches from a handful
of concurrent PRs evict each other.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from tests.json_documents import (
    json_object,
    json_object_map,
    json_objects,
    json_text,
    yaml_mapping,
)

if TYPE_CHECKING:
    from tests.json_documents import JsonObject

WORKFLOWS_DIR = Path(__file__).resolve().parents[2] / '.github' / 'workflows'


def _caching_setup_uv_steps() -> list[tuple[str, JsonObject]]:
    found: list[tuple[str, JsonObject]] = []
    for workflow_path in sorted(WORKFLOWS_DIR.glob('*.yml')):
        workflow = yaml_mapping(yaml.safe_load(workflow_path.read_text(encoding='utf-8')))
        for job_id, job in json_object_map(workflow.get('jobs', {})).items():
            for index, step in enumerate(json_objects(job.get('steps', []))):
                uses = json_text(step.get('uses', ''))
                inputs = json_object(step.get('with') or {})
                if uses.startswith('astral-sh/setup-uv@') and inputs.get('enable-cache') is not False:
                    found.append((f'{workflow_path.name}:{job_id}:{index}', inputs))
    return found


CACHING_STEPS = _caching_setup_uv_steps()


@pytest.mark.small
class DescribeSetupUvCachePruning:
    def it_finds_caching_setup_uv_steps(self) -> None:
        assert len(CACHING_STEPS) > 0

    @pytest.mark.parametrize(('step_id', 'inputs'), CACHING_STEPS, ids=[step_id for step_id, _ in CACHING_STEPS])
    def it_prunes_the_uv_cache_before_saving_it(self, step_id: str, inputs: JsonObject) -> None:
        assert inputs.get('prune-cache') is True, f'{step_id} saves an unpruned uv cache'
