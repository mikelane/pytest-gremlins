"""Tests for the speed scorer's reference and verdict-parity logic (#1109), on inline fixture reports."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
import sys

import pytest

_REPO = str(Path(__file__).parents[2])  # the folder that holds the benchmarks package
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from benchmarks import score_core  # noqa: E402
from benchmarks.score_core import (  # noqa: E402
    ReferenceRejectedError,
    ReferenceVerdicts,
    build_reference,
    check_parity,
    environment_drift,
    verdicts_from_report,
)
from benchmarks.score_files import ReferenceEnvironment  # noqa: E402

ROOT = Path('/project')


def _entry(
    path: str, line: int, status: str, description: str = '< to <=', operator: str = 'comparison'
) -> dict[str, object]:
    return {
        'file_path': f'{ROOT.as_posix()}/{path}',
        'line_number': line,
        'operator': operator,
        'description': description,
        'status': status,
        'gremlin_id': f'{path}_g{line}',
    }


@pytest.mark.small
class DescribeVerdictKeys:
    def it_names_a_gremlin_by_relative_path_line_operator_and_description(self) -> None:
        report = {'results': [_entry('src/a.py', 7, 'zapped')]}

        assert verdicts_from_report(report, ROOT) == {'src/a.py:7 comparison: < to <=': 'zapped'}

    def it_ignores_the_raw_gremlin_id(self) -> None:
        first = {'results': [_entry('src/a.py', 7, 'zapped')]}
        renumbered = {'results': [{**_entry('src/a.py', 7, 'zapped'), 'gremlin_id': 'other_g99'}]}

        assert verdicts_from_report(first, ROOT) == verdicts_from_report(renumbered, ROOT)


@pytest.mark.small
class DescribeBuildReference:
    def it_refuses_runs_that_found_no_gremlins(self) -> None:
        with pytest.raises(ReferenceRejectedError, match='found no gremlins'):
            build_reference([{}, {}, {}])

    def it_keeps_a_verdict_all_runs_agree_on(self) -> None:
        runs = [{'a': 'zapped', 'b': 'survived'}] * 3

        reference = build_reference(runs)

        assert reference.verdicts == {'a': 'zapped', 'b': 'survived'}
        assert reference.unstable == ()

    def it_marks_a_gremlin_whose_verdict_differs_across_runs_unstable(self) -> None:
        runs = [{'a': 'zapped', 'b': 'zapped'}, {'a': 'zapped', 'b': 'timeout'}, {'a': 'zapped', 'b': 'zapped'}]

        reference = build_reference(runs, max_unstable_fraction=0.5)

        assert reference.unstable == ('b',)
        assert reference.verdicts == {'a': 'zapped'}

    def it_marks_a_gremlin_missing_from_some_runs_unstable(self) -> None:
        runs = [{'a': 'zapped', 'b': 'zapped'}, {'a': 'zapped'}, {'a': 'zapped', 'b': 'zapped'}]

        reference = build_reference(runs, max_unstable_fraction=0.5)

        assert reference.unstable == ('b',)
        assert reference.verdicts == {'a': 'zapped'}

    def it_rejects_a_project_with_more_than_two_percent_unstable_gremlins(self) -> None:
        stable = {f'g{n}': 'zapped' for n in range(97)}
        runs = [
            {**stable, 'x1': 'zapped', 'x2': 'zapped', 'x3': 'zapped'},
            {**stable, 'x1': 'timeout', 'x2': 'timeout', 'x3': 'timeout'},
            {**stable, 'x1': 'zapped', 'x2': 'zapped', 'x3': 'zapped'},
        ]

        with pytest.raises(ReferenceRejectedError, match='3 of 100'):
            build_reference(runs)

    def it_accepts_exactly_two_percent_unstable_gremlins(self) -> None:
        stable = {f'g{n}': 'zapped' for n in range(98)}
        runs = [
            {**stable, 'x1': 'zapped', 'x2': 'zapped'},
            {**stable, 'x1': 'timeout', 'x2': 'timeout'},
            {**stable, 'x1': 'zapped', 'x2': 'zapped'},
        ]

        assert build_reference(runs).unstable == ('x1', 'x2')

    def it_needs_at_least_one_run(self) -> None:
        with pytest.raises(ValueError, match='at least one run'):
            build_reference([])


def _reference(verdicts: Mapping[str, str], unstable: tuple[str, ...] = ()) -> ReferenceVerdicts:
    return ReferenceVerdicts(verdicts=dict(verdicts), unstable=unstable)


@pytest.mark.small
class DescribeCheckParity:
    def it_fails_a_run_that_found_no_gremlins_even_against_an_empty_reference(self) -> None:
        result = check_parity(_reference({}), {})

        assert not result.passed
        assert result.problems() == ['empty: the run found no gremlins']

    def it_fails_a_run_that_found_no_gremlins_against_a_full_reference(self) -> None:
        result = check_parity(_reference({'a': 'zapped'}), {})

        assert 'empty: the run found no gremlins' in result.problems()

    def it_passes_when_every_verdict_matches(self) -> None:
        result = check_parity(_reference({'a': 'zapped', 'b': 'survived'}), {'a': 'zapped', 'b': 'survived'})

        assert result.passed
        assert result.problems() == []

    def it_names_a_gremlin_whose_verdict_flipped(self) -> None:
        result = check_parity(_reference({'a': 'zapped', 'b': 'survived'}), {'a': 'zapped', 'b': 'zapped'})

        assert not result.passed
        assert result.changed == ('b: survived -> zapped',)

    def it_lists_gremlins_the_run_dropped_as_missing(self) -> None:
        result = check_parity(_reference({'a': 'zapped', 'b': 'survived', 'c': 'zapped'}), {'a': 'zapped'})

        assert not result.passed
        assert result.missing == ('b', 'c')

    def it_lists_gremlins_the_reference_lacks_as_extra(self) -> None:
        result = check_parity(_reference({'a': 'zapped'}), {'a': 'zapped', 'z': 'zapped'})

        assert not result.passed
        assert result.extra == ('z',)

    def it_excludes_unstable_gremlins_from_every_comparison_but_reports_them(self) -> None:
        reference = _reference({'a': 'zapped'}, unstable=('u',))

        result = check_parity(reference, {'a': 'zapped', 'u': 'timeout'})

        assert result.passed
        assert result.unstable_excluded == ('u',)

    def it_reports_each_problem_on_its_own_line(self) -> None:
        result = check_parity(_reference({'a': 'zapped', 'b': 'zapped'}), {'a': 'survived', 'z': 'zapped'})

        assert result.problems() == [
            'changed: a: zapped -> survived',
            'missing: b',
            'extra: z',
        ]


@pytest.mark.medium
class DescribeLoadingTheVerdictKeyScript:
    def it_leaves_nothing_in_sys_modules_when_the_script_fails_to_load(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        broken = tmp_path / 'check_verdict_change.py'
        broken.write_text('raise RuntimeError("broken script")\n', encoding='utf-8')
        monkeypatch.setattr(score_core, '_VERDICT_CHANGE_SCRIPT', broken)
        monkeypatch.delitem(sys.modules, 'check_verdict_change', raising=False)

        with pytest.raises(RuntimeError, match='broken script'):
            score_core._load_verdict_change()

        assert 'check_verdict_change' not in sys.modules


@pytest.mark.small
class DescribeEnvironmentDrift:
    """When parity fails, what differs from the reference's environment tells a new release from a regression."""

    REFERENCE = ReferenceEnvironment('3.13.18', ('coverage==7.0', 'pytest==8.4.0'), backfilled=False)

    def it_reports_nothing_when_the_environment_is_the_one_the_reference_was_made_in(self) -> None:
        assert environment_drift(self.REFERENCE, '3.13.18', ('coverage==7.0', 'pytest==8.4.0')) == []

    def it_compares_an_entry_that_has_no_version_separator(self) -> None:
        assert environment_drift(self.REFERENCE, '3.13.18', ('coverage==7.0', 'pytest==8.4.0', 'bare')) == [
            'bare: absent in the reference, present now'
        ]

    def it_keeps_entries_without_a_package_name_apart(self) -> None:
        reference = ReferenceEnvironment('3.13.18', ('-e /a', '-e /b'), backfilled=False)

        assert environment_drift(reference, '3.13.18', ('-e /a', '-e /c')) == [
            '-e /b: present in the reference, absent now',
            '-e /c: absent in the reference, present now',
        ]

    def it_names_a_changed_python(self) -> None:
        drift = environment_drift(self.REFERENCE, '3.13.19', ('coverage==7.0', 'pytest==8.4.0'))

        assert drift == ['python: 3.13.18 in the reference, 3.13.19 now']

    def it_names_a_package_that_changed_version(self) -> None:
        drift = environment_drift(self.REFERENCE, '3.13.18', ('coverage==7.0', 'pytest==9.0.1'))

        assert drift == ['pytest: ==8.4.0 in the reference, ==9.0.1 now']

    def it_names_a_package_that_was_added_or_removed(self) -> None:
        drift = environment_drift(self.REFERENCE, '3.13.18', ('pytest==8.4.0', 'hypothesis==6.1'))

        assert drift == [
            'coverage: ==7.0 in the reference, absent now',
            'hypothesis: absent in the reference, ==6.1 now',
        ]

    def it_says_so_when_the_reference_records_no_environment(self) -> None:
        assert environment_drift(None, '3.13.18', ()) == [
            'the reference records no environment, so none can be compared'
        ]
