"""Adversarial QA probes for issue #1245: exporter file keys (SonarQube relative root, Stryker key collisions)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore
from pytest_gremlins.reporting.sonarqube_export import SonarQubeExporter
from pytest_gremlins.reporting.stryker_export import StrykerExporter

if TYPE_CHECKING:
    from pathlib import Path

    from tests.reporting.conftest import MakeResult


@pytest.mark.small
class DescribeSonarQubeExporterWithARelativeProjectRoot:
    def it_strips_a_relative_root_from_a_relative_file_path(self, make_result: MakeResult) -> None:
        results = [make_result(GremlinResultStatus.SURVIVED, file_path='src/pkg/auth.py')]

        data = json.loads(SonarQubeExporter(project_root='src').to_json(MutationScore.from_results(results)))

        assert data['issues'][0]['primaryLocation']['filePath'] == 'pkg/auth.py'


@pytest.mark.medium
class DescribeStrykerExporterKeyCollision:
    def it_keeps_every_mutant_when_two_spellings_of_one_file_map_to_the_same_key(
        self, make_result: MakeResult, tmp_path: Path
    ) -> None:
        real = tmp_path / 'real'
        (real / 'pkg').mkdir(parents=True)
        (real / 'pkg' / 'mod.py').write_text('x = 1\n')
        link = tmp_path / 'link'
        link.symlink_to(real)
        results = [
            make_result(GremlinResultStatus.SURVIVED, file_path=str(link / 'pkg' / 'mod.py')),
            make_result(GremlinResultStatus.ZAPPED, file_path=str(real / 'pkg' / 'mod.py')),
        ]

        report = json.loads(StrykerExporter(project_root=str(link)).to_json(MutationScore.from_results(results)))

        assert len(report['files']['pkg/mod.py']['mutants']) == 2
