"""Validates the Stryker export against the official mutation-testing-report-schema.

The schema is vendored from
https://github.com/stryker-mutator/mutation-testing-elements (packages/report-schema) so the
test needs no network. It accepts report versions 1.x and 2.x, which covers the ``1.0`` the
exporter declares.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Any,
)

import jsonschema  # type: ignore[import-untyped]  # jsonschema ships no type information
import pytest

from pytest_gremlins.reporting.results import (
    GremlinResult,
    GremlinResultStatus,
)
from pytest_gremlins.reporting.score import MutationScore
from pytest_gremlins.reporting.stryker_export import StrykerExporter

if TYPE_CHECKING:
    from tests.reporting.factories import (
        MakeGremlinFactory,
        MakeResultFactory,
    )

SCHEMA = json.loads((Path(__file__).parent / 'data' / 'mutation-testing-report-schema.json').read_text())


def _export(
    *results: GremlinResult, exporter: StrykerExporter | None = None
) -> dict[str, Any]:  # any: JSON has no fixed shape
    exporter = exporter or StrykerExporter(source_reader=lambda _path: '')
    report_text = exporter.to_json(MutationScore.from_results(list(results)))
    report: dict[str, Any] = json.loads(report_text)  # any: JSON has no fixed shape
    return report


def _export_reading_disk(result: GremlinResult) -> dict[str, Any]:  # any: JSON has no fixed shape
    return _export(result, exporter=StrykerExporter())


@pytest.mark.small
class DescribeSchemaValidity:
    @pytest.mark.parametrize('status', list(GremlinResultStatus))
    def it_validates_a_report_for_every_status(
        self, make_result: MakeResultFactory, status: GremlinResultStatus
    ) -> None:
        report = _export(make_result(status))

        jsonschema.validate(report, SCHEMA)

    def it_validates_a_report_with_no_results(self) -> None:
        report = _export()

        jsonschema.validate(report, SCHEMA)

    def it_validates_when_the_node_has_no_end_position(self, make_gremlin: MakeGremlinFactory) -> None:
        gremlin = make_gremlin()
        gremlin.original_node.end_lineno = None
        gremlin.original_node.end_col_offset = None

        report = _export(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.SURVIVED))

        jsonschema.validate(report, SCHEMA)


@pytest.mark.medium
class DescribeFileSource:
    def it_uses_an_injected_source_reader(self, make_result: MakeResultFactory) -> None:
        exporter = StrykerExporter(source_reader=lambda path: f'# {path}')

        report = _export(make_result(), exporter=exporter)

        assert report['files']['test.py']['source'] == '# test.py'

    def it_includes_the_original_source_of_each_file(self, make_gremlin: MakeGremlinFactory, tmp_path: Path) -> None:
        source_file = tmp_path / 'module.py'
        source_file.write_text('x >= 0\n')
        gremlin = make_gremlin(file_path=str(source_file))

        report = _export_reading_disk(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED))

        assert report['files'][str(source_file)]['source'] == 'x >= 0\n'

    def it_exports_an_empty_source_when_the_file_cannot_be_read(
        self, make_gremlin: MakeGremlinFactory, tmp_path: Path
    ) -> None:
        gremlin = make_gremlin(file_path=str(tmp_path / 'missing.py'))

        report = _export_reading_disk(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED))

        assert report['files'][str(tmp_path / 'missing.py')]['source'] == ''

    @pytest.mark.parametrize(
        'content',
        [
            pytest.param(b'x = "\xff"\n', id='invalid-utf8-raises-unicode-decode-error'),
            pytest.param(b'\xef\xbb\xbf# coding: latin-1\nx = 1\n', id='bom-conflicting-coding-raises-syntax-error'),
        ],
    )
    def it_exports_an_empty_source_when_the_file_cannot_be_decoded(
        self, make_gremlin: MakeGremlinFactory, tmp_path: Path, content: bytes
    ) -> None:
        source_file = tmp_path / 'undecodable.py'
        source_file.write_bytes(content)
        gremlin = make_gremlin(file_path=str(source_file))

        report = _export_reading_disk(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED))

        assert report['files'][str(source_file)]['source'] == ''

    def it_decodes_source_as_utf8(self, make_gremlin: MakeGremlinFactory, tmp_path: Path) -> None:
        source_file = tmp_path / 'unicode.py'
        source_file.write_text("name = 'café'\n", encoding='utf-8')
        gremlin = make_gremlin(file_path=str(source_file))

        report = _export_reading_disk(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED))

        assert report['files'][str(source_file)]['source'] == "name = 'café'\n"


@pytest.mark.small
class DescribeOneBasedPositions:
    def it_converts_the_zero_based_ast_start_column_to_one_based(self, make_gremlin: MakeGremlinFactory) -> None:
        gremlin = make_gremlin(line_number=10, column_offset=0, end_line_number=10, end_column_offset=6)

        report = _export(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED))

        start = report['files']['test.py']['mutants'][0]['location']['start']
        assert start == {'line': 10, 'column': 1}

    def it_converts_the_ast_end_column_to_one_based(self, make_gremlin: MakeGremlinFactory) -> None:
        gremlin = make_gremlin(line_number=10, column_offset=4, end_line_number=10, end_column_offset=10)

        report = _export(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED))

        end = report['files']['test.py']['mutants'][0]['location']['end']
        assert end == {'line': 10, 'column': 11}

    @pytest.mark.parametrize(
        ('end_lineno', 'end_col_offset'),
        [
            pytest.param(None, None, id='no-end-line-or-column'),
            pytest.param(None, 8, id='no-end-line'),
            pytest.param(5, None, id='no-end-column'),
        ],
    )
    def it_falls_back_to_the_start_position_when_the_node_has_no_end(
        self, make_gremlin: MakeGremlinFactory, end_lineno: int | None, end_col_offset: int | None
    ) -> None:
        gremlin = make_gremlin(line_number=5, column_offset=2)
        gremlin.original_node.end_lineno = end_lineno
        gremlin.original_node.end_col_offset = end_col_offset

        report = _export(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED))

        location = report['files']['test.py']['mutants'][0]['location']
        assert location['end'] == location['start'] == {'line': 5, 'column': 3}


@pytest.mark.small
class DescribeCharacterColumns:
    """The AST counts columns in UTF-8 bytes; the schema counts characters."""

    SOURCE = "s = 'é'; x >= 0\n"

    def it_counts_start_and_end_columns_in_characters_after_multibyte_text(
        self, make_gremlin: MakeGremlinFactory
    ) -> None:
        gremlin = make_gremlin(line_number=1, column_offset=10, end_column_offset=16)
        exporter = StrykerExporter(source_reader=lambda _path: self.SOURCE)

        report = _export(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED), exporter=exporter)

        location = report['files']['test.py']['mutants'][0]['location']
        assert location == {'start': {'line': 1, 'column': 10}, 'end': {'line': 1, 'column': 16}}

    def it_counts_columns_in_characters_on_a_final_line_without_a_newline(
        self, make_gremlin: MakeGremlinFactory
    ) -> None:
        gremlin = make_gremlin(line_number=1, column_offset=10, end_column_offset=16)
        exporter = StrykerExporter(source_reader=lambda _path: self.SOURCE.rstrip('\n'))

        report = _export(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED), exporter=exporter)

        location = report['files']['test.py']['mutants'][0]['location']
        assert location == {'start': {'line': 1, 'column': 10}, 'end': {'line': 1, 'column': 16}}

    def it_keeps_the_ast_columns_when_the_source_line_is_unavailable(self, make_gremlin: MakeGremlinFactory) -> None:
        gremlin = make_gremlin(line_number=7, column_offset=10, end_column_offset=16)

        report = _export(GremlinResult(gremlin=gremlin, status=GremlinResultStatus.ZAPPED))

        location = report['files']['test.py']['mutants'][0]['location']
        assert location == {'start': {'line': 7, 'column': 11}, 'end': {'line': 7, 'column': 17}}
