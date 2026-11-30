"""Adversarial QA run 4 probes for #1089: the HistoryWriteError path (e1febe7)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
import pickle
import sys
from typing import (
    TYPE_CHECKING,
    Any,
)

import pytest

from pytest_gremlins.notices import TerminalNoticeHandler
from pytest_gremlins.reporting.history import (
    HistoryReadError,
    HistoryWriteError,
    append_history_entry,
    load_history,
)
from pytest_gremlins.reporting.html import HtmlReporter
from pytest_gremlins.reporting.results import GremlinResultStatus
from pytest_gremlins.reporting.score import MutationScore

if TYPE_CHECKING:
    from collections.abc import (
        Callable,
        Iterator,
    )

    from pytest_gremlins.reporting.results import GremlinResult

DIRECTORY_OPEN_ERROR = PermissionError if sys.platform == 'win32' else IsADirectoryError


def _entry(score: float) -> dict[str, Any]:
    return {'timestamp': '2020-01-01T00:00:00+00:00', 'score': score, 'by_file': {}, 'by_operator': {}}


@pytest.fixture
def terminal_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    handler = TerminalNoticeHandler(lines.append)
    package_logger = logging.getLogger('pytest_gremlins')
    package_logger.addHandler(handler)
    try:
        yield lines
    finally:
        package_logger.removeHandler(handler)


@pytest.mark.medium
class DescribeHistoryWriteErrorAdversarial:
    def it_caps_the_entries_at_the_history_limit_with_the_current_run_last(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text(json.dumps([_entry(float(i)) for i in range(30)]), encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with pytest.raises(HistoryWriteError) as excinfo:
            append_history_entry(tmp_path, score, history_path=history_path)

        scores = [entry['score'] for entry in excinfo.value.entries]
        assert scores == [float(i) for i in range(1, 30)] + [100.0]

    def it_holds_only_the_current_run_at_a_history_limit_of_one(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.SURVIVED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text(json.dumps([_entry(42.0)]), encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with pytest.raises(HistoryWriteError) as excinfo:
            append_history_entry(tmp_path, score, history_limit=1, history_path=history_path)

        assert [entry['score'] for entry in excinfo.value.entries] == [0.0]

    def it_holds_the_current_run_when_a_new_history_file_cannot_be_created(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with pytest.raises(HistoryWriteError) as excinfo:
            append_history_entry(tmp_path, score, history_path=history_path)

        assert [entry['score'] for entry in excinfo.value.entries] == [100.0]
        assert isinstance(excinfo.value.__cause__, PermissionError)

    def it_is_still_an_os_error_for_callers_that_catch_os_error(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with pytest.raises(OSError, match='Permission denied'):
            append_history_entry(tmp_path, score, history_path=history_path)

    def it_does_not_read_history_json_again_when_the_write_fails(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text(json.dumps([_entry(61.5)]), encoding='utf-8')
        failing_history_write(
            history_path, OSError(28, 'No space left on device', str(history_path)), leave_content='not json'
        )
        output_path = tmp_path / 'index.html'

        with caplog.at_level(logging.WARNING, logger='pytest_gremlins'):
            HtmlReporter().write_report(score, output_path)

        assert len(caplog.records) == 1
        assert caplog.records[0].getMessage().startswith('Failed to persist history')
        assert '61.5' in output_path.read_text(encoding='utf-8')

    def it_renders_the_capped_entries_without_the_dropped_oldest_run(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        prior = [_entry(11.11)] + [_entry(50.0) for _ in range(29)]
        history_path.write_text(json.dumps(prior), encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(score, output_path)

        assert '11.11' not in output_path.read_text(encoding='utf-8')

    def it_ends_the_terminal_notice_with_the_write_error(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        terminal_lines: list[str],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('[]', encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        HtmlReporter().write_report(score, tmp_path / 'index.html')

        assert len(terminal_lines) == 1
        assert terminal_lines[0].endswith(f'(PermissionError: [Errno 13] Permission denied: {str(history_path)!r})')

    def it_ends_the_terminal_notice_with_the_write_error_for_a_corrupt_unwritable_file(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        terminal_lines: list[str],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('not json', encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        HtmlReporter().write_report(score, tmp_path / 'index.html')

        assert len(terminal_lines) == 1
        assert '(PermissionError: ' in terminal_lines[0]

    def it_ends_the_terminal_notice_with_the_read_error_for_a_directory(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        terminal_lines: list[str],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        (tmp_path / 'history.json').mkdir()
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(score, output_path)

        assert len(terminal_lines) == 1
        assert f'({DIRECTORY_OPEN_ERROR.__name__}: ' in terminal_lines[0]
        assert output_path.exists()

    def it_writes_the_report_when_history_json_holds_a_json_object(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        terminal_lines: list[str],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        (tmp_path / 'history.json').write_text('{}', encoding='utf-8')
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(score, output_path)

        assert output_path.exists()
        assert len(terminal_lines) == 1

    def it_writes_the_report_when_history_json_holds_a_list_of_non_objects(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('[1]', encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(score, output_path)

        assert output_path.exists()

    def it_renders_the_trend_and_keeps_the_file_when_a_read_only_history_file_cannot_be_written(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        terminal_lines: list[str],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        original = json.dumps([_entry(61.5)])
        history_path.write_text(original, encoding='utf-8')
        history_path.chmod(0o444)
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(score, output_path)

        assert len(terminal_lines) == 1
        assert '(PermissionError: ' in terminal_lines[0]
        assert '61.5' in output_path.read_text(encoding='utf-8')
        assert history_path.read_text(encoding='utf-8') == original

    @pytest.mark.parametrize('prior', ['[{}]', '[{"score": null}]', '[{"score": "x", "timestamp": 5}]'])
    def it_writes_the_report_for_malformed_prior_entries_when_the_write_fails(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        prior: str,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text(prior, encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(score, output_path)

        assert output_path.exists()

    def it_keeps_the_errno_of_the_write_error(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with pytest.raises(HistoryWriteError) as excinfo:
            append_history_entry(tmp_path, score, history_path=history_path)

        assert excinfo.value.errno == 13

    def it_keeps_the_strerror_and_filename_of_the_write_error(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        with pytest.raises(HistoryWriteError) as excinfo:
            append_history_entry(tmp_path, score, history_path=history_path)

        assert (excinfo.value.strerror, excinfo.value.filename) == ('Permission denied', str(history_path))

    def it_survives_a_pickle_round_trip_with_its_entries(self) -> None:
        error = HistoryWriteError(13, 'Permission denied', 'history.json')
        error.entries = [_entry(61.5)]

        restored = pickle.loads(pickle.dumps(error))  # noqa: S301

        assert (restored.errno, restored.entries) == (13, [_entry(61.5)])

    def it_survives_a_pickle_round_trip_when_a_history_read_error_is_corrupt(self) -> None:
        restored = pickle.loads(pickle.dumps(HistoryReadError('boom', is_corrupt=True)))  # noqa: S301

        assert restored.is_corrupt is True

    def it_says_the_existing_history_is_corrupt_in_the_one_notice_when_it_cannot_be_replaced(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        terminal_lines: list[str],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('not json', encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        HtmlReporter().write_report(score, tmp_path / 'index.html')

        assert len(terminal_lines) == 1
        assert ', and the existing history is corrupt' in terminal_lines[0]
        assert terminal_lines[0].endswith(f'(PermissionError: [Errno 13] Permission denied: {str(history_path)!r})')

    def it_does_not_call_a_readable_history_corrupt_when_only_the_write_fails(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        failing_history_write: Callable[..., None],
        terminal_lines: list[str],
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        history_path.write_text('[]', encoding='utf-8')
        failing_history_write(history_path, PermissionError(13, 'Permission denied', str(history_path)))

        HtmlReporter().write_report(score, tmp_path / 'index.html')

        assert 'corrupt' not in terminal_lines[0]

    def it_loads_an_empty_history_when_checking_for_the_file_raises_a_permission_error(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        history_path = tmp_path / 'history.json'
        original_exists = Path.exists

        def _exists(self: Path, *args: Any, **kwargs: Any) -> bool:
            if self == history_path:
                raise PermissionError(13, 'Permission denied', str(history_path))
            return original_exists(self, *args, **kwargs)

        monkeypatch.setattr(Path, 'exists', _exists)

        assert load_history(history_path) == []

    def it_writes_the_report_when_checking_for_the_history_file_raises_a_permission_error(
        self,
        make_result: Callable[..., GremlinResult],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        score = MutationScore.from_results([make_result(GremlinResultStatus.ZAPPED)])
        history_path = tmp_path / 'history.json'
        original_exists = Path.exists

        def _exists(self: Path, *args: Any, **kwargs: Any) -> bool:
            if self == history_path:
                raise PermissionError(13, 'Permission denied', str(history_path))
            return original_exists(self, *args, **kwargs)

        monkeypatch.setattr(Path, 'exists', _exists)
        output_path = tmp_path / 'index.html'

        HtmlReporter().write_report(score, output_path)

        assert output_path.exists()
