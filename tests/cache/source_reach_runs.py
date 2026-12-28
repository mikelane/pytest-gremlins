"""Run a pytester project with and without the cache and read back each gremlin's verdict (#1302)."""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable

NO_COVERAGE_DATA = 'Coverage collection returned no data'
GREMLIN_ARGS = ('--gremlins', '--gremlin-operators=comparison', '-p', 'no:cacheprovider', '--gremlin-report=json')


@dataclass(frozen=True)
class Run:
    """The verdicts one run reached, keyed ``<file name>:<line> <description>``, and its cache counts."""

    verdicts: dict[str, str]
    hits: int
    misses: int

    @property
    def survivors(self) -> list[str]:
        return sorted(gremlin for gremlin, status in self.verdicts.items() if status == 'survived')


def run(project: pytest.Pytester, *args: str, cache: bool = True, in_process: bool = False) -> Run:
    cache_args = ('--gremlin-cache',) if cache else ()
    with pytest.MonkeyPatch.context() as patch:
        # CI sets a relative COVERAGE_PROCESS_START; the child would start coverage on its own and leave the
        # pre-scan no data.
        patch.delenv('COVERAGE_PROCESS_START', raising=False)
        runner = project.runpytest_inprocess if in_process else project.runpytest_subprocess
        result = runner(*GREMLIN_ARGS, *cache_args, *args)
    output = result.stdout.str()
    # Without pre-scan data every gremlin runs every test, so a stale cache key would go unnoticed.
    assert NO_COVERAGE_DATA not in output + result.stderr.str(), output
    report_line = re.search(r'JSON report written to: (.+)', output)
    assert report_line is not None, output
    report = json.loads(Path(report_line.group(1).strip()).read_text(encoding='utf-8'))
    verdicts = {
        f'{Path(entry["file_path"]).name}:{entry["line_number"]} {entry["description"]}': entry['status']
        for entry in report['results']
    }
    counts = re.search(r'Cache: (\d+) hits, (\d+) misses', output)
    assert (counts is not None) is cache, output
    hits, misses = (int(counts.group(1)), int(counts.group(2))) if counts else (0, 0)
    return Run(verdicts=verdicts, hits=hits, misses=misses)


def write(project: pytest.Pytester, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = project.path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')


def refuse_to_list(monkeypatch: pytest.MonkeyPatch, directory: Path) -> None:
    """Make listing ``directory`` fail the way a missing read permission does; everything else still lists."""

    def _unless_refused(function: Callable[..., object]) -> Callable[..., object]:
        def _listing(path: int | str | os.PathLike[str] = '.') -> object:
            if not isinstance(path, int) and os.fspath(path) == str(directory):
                raise PermissionError(13, 'Permission denied', str(directory))
            return function(path)

        return _listing

    monkeypatch.setattr(os, 'scandir', _unless_refused(os.scandir))
    monkeypatch.setattr(os, 'listdir', _unless_refused(os.listdir))
