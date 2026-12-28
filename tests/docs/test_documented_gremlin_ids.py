"""Drift check: a documented report entry's gremlin id carries the hash of the file path beside it (#1244)."""

from __future__ import annotations

from pathlib import Path
import re

import pytest

from pytest_gremlins.instrumentation.transformer import gremlin_file_prefix

DOCS_DIR = Path(__file__).resolve().parents[2] / 'docs'
REPORT_ENTRY = re.compile(r'"gremlin_id": "(?P<prefix>[^"]+)_g\d{3}",\s*"file_path": "(?P<path>[^"]+)"')
PAGES_WITH_REPORT_ENTRIES = ('guide/reports.md', 'api/reporting.md')


def _report_entries() -> list[tuple[str, str, str]]:
    return [
        (page.relative_to(DOCS_DIR).as_posix(), match['prefix'], match['path'])
        for page in sorted(DOCS_DIR.rglob('*.md'))
        for match in REPORT_ENTRY.finditer(page.read_text(encoding='utf-8'))
    ]


@pytest.mark.medium
class DescribeDocumentedReportEntries:
    def it_finds_report_entries_on_the_pages_that_show_them(self) -> None:
        pages = {page for page, _, _ in _report_entries()}

        assert pages >= set(PAGES_WITH_REPORT_ENTRIES)

    def it_hashes_the_file_path_shown_beside_each_gremlin_id(self) -> None:
        mismatches = [
            (page, prefix, path, gremlin_file_prefix(path))
            for page, prefix, path in _report_entries()
            if prefix != gremlin_file_prefix(path)
        ]

        assert mismatches == []
