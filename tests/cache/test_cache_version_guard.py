"""Changing package source forces a decision about the cache markers (#867).

``RECORDED_DIGESTS`` holds one sha256 per ``*.py`` file under ``src/pytest_gremlins/``, except the paths named
in ``EXCLUDED_FROM_GUARD``, one entry per line so git merges edits to different files cleanly.
A new file is guarded the moment it exists; nothing has to be added to a list. When a
digest no longer matches, the author decides whether the change can alter a verdict, or which gremlins exist,
for the same source and tests:

- ``CACHE_VERSION`` owns what gets mutated: ``operators/``, ``instrumentation/`` and anything else that changes
  which gremlins exist.
- ``RUNNER_FIDELITY_VERSION`` owns test execution and the mapping from test outcome to verdict: ``parallel/``,
  ``control_run.py`` and the code that shapes the gremlin subprocess command line.
- A change that cannot alter any verdict leaves both markers alone; re-record the digest.
- A file that can never influence a verdict goes into ``EXCLUDED_FROM_GUARD`` with a one-line reason, which review
  checks. When unsure, leave the file guarded.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
from typing import TYPE_CHECKING

import pytest

from pytest_gremlins.cache.incremental import RUNNER_FIDELITY_VERSION
from pytest_gremlins.cache.versions import CACHE_VERSION

if TYPE_CHECKING:
    from collections.abc import Mapping

ALLOWLIST_PRAGMA = '# pragma: allowlist secret'
NOQA_E501 = '# noqa: E501'
ENTRY_SEPARATOR = '    # --'
MAX_LINE_LENGTH = 120
GIT = shutil.which('git') or 'git'
PACKAGE_ROOT = Path(__file__).resolve().parents[2] / 'src' / 'pytest_gremlins'

# Keys are package-relative POSIX paths: a file, or a directory prefix ending in "/".
# Only renderers that run after every verdict is decided belong here. Nothing on the verdict path imports them:
# the parallel executors and plugin.py import only reporting/results.py (GremlinResultStatus), and
# reporting/score.py, reporting/types.py and reporting/__init__.py stay guarded. plugin.py stays guarded too: it
# still holds the bootstrap exit-code mapping, the cache-key test hashing and the attributability marker.
EXCLUDED_FROM_GUARD: dict[str, str] = {
    '__init__.py': 'Holds only __version__, which cz bump rewrites each release; decides no verdict.',
    'reporting/console.py': 'Formats finished results for the terminal; decides no verdict.',
    'reporting/diff.py': 'Renders the original-versus-mutated diff shown in reports; decides no verdict.',
    'reporting/history.py': 'Persists per-run scores for trend charts after the run; decides no verdict.',
    'reporting/html.py': 'Renders finished results as an HTML report; decides no verdict.',
    'reporting/json_reporter.py': 'Serialises finished results as a JSON report; decides no verdict.',
    'reporting/project_paths.py': 'Makes report file paths relative to the project root; decides no verdict.',
    'reporting/percent_format.py': 'Floors a displayed percentage for the reports; decides no verdict.',
    'reporting/sonarqube_export.py': 'Exports finished results in SonarQube format; decides no verdict.',
    'reporting/stryker_export.py': 'Exports finished results in Stryker format; decides no verdict.',
}

RECORDED_CACHE_VERSION = 1
RECORDED_RUNNER_FIDELITY_VERSION = 'rf23'
# One entry per guarded file, sorted, one per line, with a separator comment between entries: every entry sits
# between unchanged lines, so git merges re-records of different files, even neighbours, without a conflict.
RECORDED_DIGESTS: dict[str, str] = {
    '_api_plugin.py': '2c5d8c2ff48dbe5dd167b12d8a6ec17a50cc89fe86ad8cccb4cbdd0e627f1a17',  # pragma: allowlist secret
    # --
    '_typing_compat.py': '53d1485b95fb0307e8b4acaddab760c006afa9ce37a451a896308903a5e27618',  # pragma: allowlist secret
    # --
    'addopts.py': '05843979478c59fc70ab4ed4fbbe14567a8220feab7748d528d9ac2b623b1525',  # pragma: allowlist secret
    # --
    'api.py': '68cec39661bcb73eb03bb820e3a36b13a66c0bdecbf4bce8c3a46e98ee7e3b89',  # pragma: allowlist secret
    # --
    'argument_files.py': '1bd1374b822df8936a6967d37d38c95b04ba7b325d0cbceb677c4e32f6ecf2a6',  # pragma: allowlist secret
    # --
    'ast_copy.py': '6139e7f26a662c0f6448f749f4ebea66e48b63ea99ce47412339fff74947545f',  # pragma: allowlist secret
    # --
    'cache/__init__.py': '62df21d4f76d4423b6066843acd9402dc17a026cadba50937fa4efe3841ae428',  # pragma: allowlist secret
    # --
    'cache/hasher.py': '2e78ceccabcabf182c208f0ec6ba04b8db55518053083618ede01434c671e12c',  # pragma: allowlist secret
    # --
    'cache/incremental.py': 'babb21d50dcfa2d4aa3929acb75e5bf1bee6937f5d4480535caff5c34f299e8b',  # pragma: allowlist secret  # noqa: E501
    # --
    'cache/periodic_flush.py': '20f5edde8b7f32596c6940faa3ada471eaf5333de2aacb91b14aa9345bd98417',  # pragma: allowlist secret  # noqa: E501
    # --
    'cache/store.py': '48b7432718da1aed8374e54ce155ca4ac19d3233dec8cab7261cbbc3319821b2',  # pragma: allowlist secret
    # --
    'cache/types.py': '70fa5cfd500937873352ec4bf580974d22dce85a7e471ddf21fbfbb751913ce1',  # pragma: allowlist secret
    # --
    'cache/versions.py': '68b4977ada538f5796059bed5692055a3cfe6bf0875402eb62fba95315868af2',  # pragma: allowlist secret
    # --
    'config.py': 'df3488241f03f620593884198ab187e736ebb9b406ffefbc1dbfe60b7c76cde0',  # pragma: allowlist secret
    # --
    'control_run.py': '819ab57339f03a8cfdb67497510f97b02ca95fc82504d263c636ac25538ff00c',  # pragma: allowlist secret
    # --
    'coverage/__init__.py': 'aafaa74217e1e3936ede3a3506ba602f27eb43416b0b4b2ebbcadd1817d35854',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/collector.py': '75f0086e3b1721ccb25793192722a28c340eff07ccdbd0b3a1e10345edcdda8d',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/context_plugin.py': 'c90a4a707246f294bf45b6c82ace9605d1db8daceef5b94999fbd3a5b3022905',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/mapper.py': '57aa2eab82fe4b361033d9812754c0aa99f5214ceaba112810bc5f0ce0f63dc4',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/module_record.py': '96a6a3ae8c5480a6c31b7397d4dbf7e66bd60f9fa952719a7ba64ec354515fd9',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/nodeid_markers.py': '5e7ce08b10b29d8cf56667342381d30b113ddf76d316ea3c346f0141d0a7e78f',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/prescan_main.py': '89dc532381e54782b78627d5e84d180c46d4e756a1d59bdf1bfa235bb774dce4',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/prescan_shards.py': '454744289d6a728ed4cb5cc2dfde41683d54a5ea80aed0f754f32862ba984233',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/prioritized_selector.py': '60c4b6fd3e094aa0627428c75fb5693a9d7de28f1f1943baf12abe7b4bc5cdc2',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/selector.py': 'b35af2f065bb47abe40ba63c83d0dc95cacc12de744e261f65aba879f149707b',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/sharded_prescan.py': 'e68e5aeb6ad842626149c42e66466677d474ec3412f568c65c8a436480036ea5',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/subprocess_bootstrap.py': '770df8420f40e841bc6d69f50baf311300a2de9d99745bd209615173ce8f3421',  # pragma: allowlist secret  # noqa: E501
    # --
    'coverage/types.py': '6300b3a3c2f3a3ccd433e43fb172f367243f4f3eb10cd588306790ae415453ae',  # pragma: allowlist secret
    # --
    'gremlins_options.py': '4969c6800a869a19b6221885eaef4e74d869b92d033f8071f0159232ab6065b1',  # pragma: allowlist secret  # noqa: E501
    # --
    'instrumentation/__init__.py': '22aab29f2f7b08257f748738722eff5fede51bc1c5d90010a588fc38c92d42aa',  # pragma: allowlist secret  # noqa: E501
    # --
    'instrumentation/finder.py': '8227b3c2c1a9ae6a896ee9faf922341353ffd2f59d02b939dff1e8121aaf759b',  # pragma: allowlist secret  # noqa: E501
    # --
    'instrumentation/gremlin.py': '95da75360b79b469d690b05229a67803b85e6b844d750697550734fc6aff4620',  # pragma: allowlist secret  # noqa: E501
    # --
    'instrumentation/origin_finder.py': '8ae667c8657c3f57e1cd6b1cfac062775185fbbdde3fe011aee80b4ee79eb01d',  # pragma: allowlist secret  # noqa: E501
    # --
    'instrumentation/pragma.py': 'f74d1a8fe430837b97a1ded7ada3a93e724f2b0c7095a4bdc960016707ffc292',  # pragma: allowlist secret  # noqa: E501
    # --
    'instrumentation/spawn_hook.py': 'b53fa843ee4038726fbc5884a75f2f8c8d72d463d63785720a4ef9c4fae38b75',  # pragma: allowlist secret  # noqa: E501
    # --
    'instrumentation/switcher.py': '602bef0ec33b9e4f0edbb24db1497f2d9fbf57952662a5f11ec51dee262cff0e',  # pragma: allowlist secret  # noqa: E501
    # --
    'instrumentation/transformer.py': '408ecb0f9e0729a48fae9190741c42b42801fc3c360145b795ae8b63a68ac97f',  # pragma: allowlist secret  # noqa: E501
    # --
    'node_id_args.py': '998661feb3532ca34885f40c5a3473bba67a6a69169855e4296650efb23da3ca',  # pragma: allowlist secret
    # --
    'node_id_file.py': '0dc413771fb6c5cff0719deec2e44a7d61581867e567fa7a7dad1f8d6b8cafc6',  # pragma: allowlist secret
    # --
    'notices.py': '21703dd1df27910eb0cd129e198033653f9e048881b6e8ef52ed74e79f525dfa',  # pragma: allowlist secret
    # --
    'operators/__init__.py': 'cdc13305c2ba06333389ada833cc9cfe0aefaef14cec142f270a95e5f3aa3bb6',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/arithmetic.py': '1ef004e9376f66193a7f5f6cb36e8fe31a82b0a7045badea2bb5ebb968af01e8',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/boolean.py': 'd3fa21a0a9d302027e3579ee4304e2122803cb3c248bf61c816de79c5055dfbe',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/boundary.py': '129242e8477589d308263a17ec424095c44a3625c049dcc803e2831594bd1ddb',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/comparison.py': '74836039af65414b57ddfd693030b3b40c07ae1e675441e4e4fd4b32f923ddac',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/defaults.py': 'dfc08f6b046a24e7fd989ef7ad8de31e5b8e3a23645c730150fe57e03b7101d4',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/entry_points.py': 'a573e99cb07764a845d95341d53b67748e5113d0679b26c86821943347e4c4ed',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/protocol.py': '999044b8fd477412888e1febfbc756cc8928e8f1afd0fc4ec11cca4c28437be2',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/registry.py': '9377f25f5a6aa1bb9691d355e1e540b8449fc900717a453242aaf51932b9a320',  # pragma: allowlist secret  # noqa: E501
    # --
    'operators/return_value.py': '6404bf9df02862e912ccd08f6b1253b1d3c46984c061660ab81e97b6667d5b50',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/__init__.py': '0bd8134105aa04d035e29bafbd644dabeb87219268759b3b1ae27e66f164b288',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/aggregator.py': '487cc50007e711715c8656f430b7ff39f286a2201b189db35ec5f87164fe7207',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/batch_executor.py': 'e067fda56879df664420880a0d153a5f6cf3e9cdf33cd0d7c96444c2b2edba8c',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/exit_codes.py': '42e1c597aa99d5e3afaec76e02066a714ab1832bab9cf108357a58573c1ea105',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/first_failure.py': '7e55914f6a10b38580e20f39fed90e6e7e9b2194698b9ffcdea7bb3ae16cd40b',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/fork_server.py': 'f0ccdc9b7da0c56350b6bfbe095b74fae81c36353f6365232174fb5070acb7d4',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/lightweight.py': 'd4c76204ffa9f76219507c268b2adbefb069249327bd3307e53587d31ed1815a',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/persistent_pool.py': '594190f387f779ea58190762843d34f652dec24448b1b2fdb82e1805a5c909c6',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/pool.py': '83b92eabd33880b0dd48db9cf0e78541030ca73c6e0ec62c2924f94fe0a45d8f',  # pragma: allowlist secret
    # --
    'parallel/pool_config.py': '92d388fc68203d1e6a15ef69ab96ade058d9c3c9f3fb8a86f444f57c8e0fd74a',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/run_scoring.py': 'cefc389285a9ad33c4dfdd73ba8ffe649bfe1f0f8a2552d123ebe748c110c96b',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/run_temp.py': '164bb86a87f620064766e750dd84f6265b1bfc47403aea486fca020eb55dd30f',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/runner_eligibility.py': 'fc7e0151bb1be877e4234efcd32ec1e1a1322f2a3666f72f3d75caf4e1771423',  # pragma: allowlist secret  # noqa: E501
    # --
    'parallel/worker_kill.py': '2b2cd914a19b87efcd51d0529b6e5aed95185dc8e1d441b2887f059827081dc4',  # pragma: allowlist secret  # noqa: E501
    # --
    'plugin.py': '5a0cc1be5b19bd2299c31e7d9aa0ba0df1b83c5cf85fab8eda21919ee00116c8',  # pragma: allowlist secret
    # --
    'process_tree.py': '3c8f86a3b841d58ba8af0ab5cd12c8b2cdfaf23b6e0f45a0a4f3c8ea8b72ee27',  # pragma: allowlist secret
    # --
    'recording.py': 'f5a4bdcdc774d6225c8f400bc670fa856140e30ff8fc276fc413ad27e0b758b2',  # pragma: allowlist secret
    # --
    'reporting/__init__.py': '89554da09af979ba49dee1f14ae15bfc210a64f59b7de9f99e7fd1ab31480401',  # pragma: allowlist secret  # noqa: E501
    # --
    'reporting/results.py': '480ba3a3525a2bee11f736bf37b937e84192605e1d7e3bd1acedd13cb228a705',  # pragma: allowlist secret  # noqa: E501
    # --
    'reporting/score.py': '7efc02369ca48406bedb7a500a0b4650c847c9bbc3d26fa99e1b4acd39c25830',  # pragma: allowlist secret  # noqa: E501
    # --
    'reporting/types.py': '3ac89d99d3beb56274d94ad0fc1a9fb9981ddff087ebe5a0dd6b2923d5e8e395',  # pragma: allowlist secret  # noqa: E501
    # --
    'rerun_options.py': 'bd00eecb62b7770a97f879df408839df8825c3f6d9363a69538273771beefd5d',  # pragma: allowlist secret
    # --
    'rootdir_mismatch.py': 'da1d561f97b692fbc303589b14f7434584bebbbfdf3174b62d0998b1be2af6c4',  # pragma: allowlist secret  # noqa: E501
    # --
    'slow_tests.py': '5e40396cdf7e58066b2795ead82329a8e015266cb02933bbc9f461fceb139133',  # pragma: allowlist secret
    # --
    'verdicts.py': 'b0dcf660c5093e812ca34a78b3ec96d4d7515136578a91e80943794154edb551',  # pragma: allowlist secret
    # --
    'xdist_options.py': 'ffdc762891ef3bb903bf08352a4649289cd0fbe228a7eb9ddf3173151229171f',  # pragma: allowlist secret
}


def _is_excluded(relative_path: str) -> bool:
    return any(
        relative_path == excluded or (excluded.endswith('/') and relative_path.startswith(excluded))
        for excluded in EXCLUDED_FROM_GUARD
    )


def guarded_sources() -> list[Path]:
    """Return the package sources whose content the cache-version guard hashes, in digest order.

    That is every ``*.py`` file under the package except the paths in ``EXCLUDED_FROM_GUARD``, sorted by
    package-relative POSIX path. The release-time check (#877) and the CI verdict-diff job (#876) must call
    this function rather than keep their own list, so a file can never be guarded in one place and missed in
    another.
    """
    candidates = (
        (source, source.relative_to(PACKAGE_ROOT).as_posix())
        for source in PACKAGE_ROOT.rglob('*.py')
        if '__pycache__' not in source.parts
    )
    return [source for source, relative in sorted(candidates, key=lambda pair: pair[1]) if not _is_excluded(relative)]


def _normalized_sha256(source: Path) -> str:
    return hashlib.sha256(source.read_bytes().replace(b'\r\n', b'\n')).hexdigest()


def _guarded_digests() -> dict[str, str]:
    return {source.relative_to(PACKAGE_ROOT).as_posix(): _normalized_sha256(source) for source in guarded_sources()}


@dataclass(frozen=True)
class DigestDiff:
    """Guarded paths that differ between the recorded and the current digests, each tuple sorted."""

    added: tuple[str, ...]
    removed: tuple[str, ...]
    changed: tuple[str, ...]

    @property
    def is_empty(self) -> bool:
        return not (self.added or self.removed or self.changed)


def _compare_digests(recorded: Mapping[str, str], current: Mapping[str, str]) -> DigestDiff:
    return DigestDiff(
        added=tuple(sorted(current.keys() - recorded.keys())),
        removed=tuple(sorted(recorded.keys() - current.keys())),
        changed=tuple(sorted(path for path in current.keys() & recorded.keys() if current[path] != recorded[path])),
    )


def _format_entry(path: str, digest: str) -> str:
    line = f"    '{path}': '{digest}',  {ALLOWLIST_PRAGMA}"
    return f'{line}  {NOQA_E501}' if len(line) > MAX_LINE_LENGTH else line


def _format_entries(digests: Mapping[str, str]) -> str:
    entries = [_format_entry(path, digest) for path, digest in sorted(digests.items())]
    return ''.join(f'{line}\n' for line in _join_with_separator(entries, ENTRY_SEPARATOR))


def _join_with_separator(lines: list[str], separator: str) -> list[str]:
    separated = [line for entry in lines for line in (separator, entry)]
    return separated[1:]


def _mismatch_message(diff: DigestDiff) -> str:
    return '\n'.join(
        f'{label}: {", ".join(paths)}'
        for label, paths in (('added', diff.added), ('removed', diff.removed), ('changed', diff.changed))
        if paths
    )


def _copy_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    package_copy = tmp_path / 'pytest_gremlins'
    shutil.copytree(PACKAGE_ROOT, package_copy, ignore=shutil.ignore_patterns('__pycache__'))
    monkeypatch.setitem(globals(), 'PACKAGE_ROOT', package_copy)
    return package_copy


@pytest.mark.small
class DescribeDigestComparison:
    """Per-file digests let independent edits to different files merge into a passing guard."""

    def it_reports_nothing_when_recorded_and_current_match(self) -> None:
        assert _compare_digests({'a.py': 'h1'}, {'a.py': 'h1'}).is_empty is True

    @pytest.mark.parametrize(
        'diff',
        [
            DigestDiff(added=('a.py',), removed=(), changed=()),
            DigestDiff(added=(), removed=('a.py',), changed=()),
            DigestDiff(added=(), removed=(), changed=('a.py',)),
        ],
        ids=['added', 'removed', 'changed'],
    )
    def it_reports_a_difference_when_any_category_names_a_path(self, diff: DigestDiff) -> None:
        assert diff.is_empty is False

    def it_names_an_added_file(self) -> None:
        diff = _compare_digests({'a.py': 'h1'}, {'a.py': 'h1', 'b.py': 'h2'})

        assert (diff.added, diff.removed, diff.changed) == (('b.py',), (), ())

    def it_names_a_removed_file(self) -> None:
        diff = _compare_digests({'a.py': 'h1', 'b.py': 'h2'}, {'a.py': 'h1'})

        assert (diff.added, diff.removed, diff.changed) == ((), ('b.py',), ())

    def it_names_a_changed_file(self) -> None:
        diff = _compare_digests({'a.py': 'h1', 'b.py': 'h2'}, {'a.py': 'h1', 'b.py': 'h3'})

        assert (diff.added, diff.removed, diff.changed) == ((), (), ('b.py',))

    def it_fails_a_stale_record_naming_every_differing_path_in_the_message(self) -> None:
        message = _mismatch_message(_compare_digests({'a.py': 'h1', 'b.py': 'h2'}, {'a.py': 'h9', 'c.py': 'h3'}))

        assert message == 'added: c.py\nremoved: b.py\nchanged: a.py'

    def it_prints_replacement_entries_sorted_with_a_separator_line_between_them(self) -> None:
        printed = _format_entries({'b.py': 'h2', 'a.py': 'h1'})

        assert printed == (
            f"    'a.py': 'h1',  {ALLOWLIST_PRAGMA}\n{ENTRY_SEPARATOR}\n    'b.py': 'h2',  {ALLOWLIST_PRAGMA}\n"
        )

    def it_marks_every_printed_digest_line_with_the_allowlist_pragma(self) -> None:
        printed = _format_entries({'a.py': 'h1', 'b.py': 'h2', 'c.py': 'h3'})

        assert printed.count(ALLOWLIST_PRAGMA) == 3

    @pytest.mark.parametrize(
        ('line_length', 'expected'),
        [(MAX_LINE_LENGTH, False), (MAX_LINE_LENGTH + 1, True)],
        ids=['at-limit', 'over-limit'],
    )
    def it_adds_noqa_e501_only_when_the_entry_passes_the_line_limit(self, line_length: int, expected: bool) -> None:
        digest = 'a' * 64
        overhead = len(f"    '': '{digest}',  {ALLOWLIST_PRAGMA}")
        printed = _format_entries({'p' * (line_length - overhead): digest})

        assert printed.rstrip('\n').endswith(NOQA_E501) == expected


@pytest.mark.medium
class DescribeRecordMerge:
    """Two branches that re-record neighbouring files merge without a git conflict."""

    def it_merges_re_records_of_adjacent_entries_without_a_conflict(self, tmp_path: Path) -> None:
        base = {'cache/hasher.py': 'a' * 64, 'cache/incremental.py': 'b' * 64, 'cache/store.py': 'c' * 64}
        (tmp_path / 'base.py').write_text(_format_entries(base))
        (tmp_path / 'ours.py').write_text(_format_entries({**base, 'cache/hasher.py': 'd' * 64}))
        (tmp_path / 'theirs.py').write_text(_format_entries({**base, 'cache/incremental.py': 'e' * 64}))

        result = subprocess.run(
            [GIT, 'merge-file', '-p', 'ours.py', 'base.py', 'theirs.py'],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
        )

        merged = {**base, 'cache/hasher.py': 'd' * 64, 'cache/incremental.py': 'e' * 64}
        assert (result.returncode, result.stdout) == (0, _format_entries(merged))


@pytest.mark.medium
class DescribeCacheVersionGuard:
    """The recorded digests and the cache markers move together with the verdict-affecting source."""

    def it_matches_the_recorded_digests_of_guarded_source(self) -> None:
        current = _guarded_digests()
        diff = _compare_digests(RECORDED_DIGESTS, current)

        assert diff.is_empty, (
            'Guarded package source changed. Decide whether the change can alter a verdict, or which gremlins '
            'exist, for the same source and tests. If it changes what gets mutated, raise CACHE_VERSION in '
            'src/pytest_gremlins/cache/versions.py. If it changes test execution or the outcome-to-verdict '
            'mapping, raise RUNNER_FIDELITY_VERSION in src/pytest_gremlins/cache/incremental.py. If neither, '
            'only re-record. Then replace RECORDED_DIGESTS in this file with the entries below (and update '
            'RECORDED_CACHE_VERSION or RECORDED_RUNNER_FIDELITY_VERSION for the marker you raised). If the file '
            'can never influence a verdict, add it to EXCLUDED_FROM_GUARD with a reason instead.\n'
            f'{_mismatch_message(diff)}\n'
            f'RECORDED_DIGESTS: dict[str, str] = {{\n{_format_entries(current)}}}'
        )

    def it_records_the_block_in_exactly_the_layout_it_prints(self) -> None:
        source = Path(__file__).read_text(encoding='utf-8')

        assert f'RECORDED_DIGESTS: dict[str, str] = {{\n{_format_entries(RECORDED_DIGESTS)}}}\n' in source

    def it_records_the_current_cache_version(self) -> None:
        assert RECORDED_CACHE_VERSION == CACHE_VERSION, (
            f'CACHE_VERSION is {CACHE_VERSION} but the guard recorded {RECORDED_CACHE_VERSION}. '
            'Update RECORDED_CACHE_VERSION and RECORDED_DIGESTS together.'
        )

    def it_records_the_current_runner_fidelity_version(self) -> None:
        assert RECORDED_RUNNER_FIDELITY_VERSION == RUNNER_FIDELITY_VERSION, (
            f'RUNNER_FIDELITY_VERSION is {RUNNER_FIDELITY_VERSION!r} but the guard recorded '
            f'{RECORDED_RUNNER_FIDELITY_VERSION!r}. '
            'Update RECORDED_RUNNER_FIDELITY_VERSION and RECORDED_DIGESTS together.'
        )

    @pytest.mark.parametrize(
        'guarded_file', ['node_id_args.py', 'rerun_options.py', 'config.py', 'gremlins_options.py', 'verdicts.py']
    )
    def it_changes_the_digest_when_a_guarded_file_changes(
        self, guarded_file: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        package_copy = _copy_package(tmp_path, monkeypatch)
        before = _guarded_digests()

        target = package_copy / guarded_file
        target.write_text(target.read_text() + '\n_CHANGED = True\n')

        assert _guarded_digests() != before

    @pytest.mark.parametrize('new_file', ['brand_new_module.py', 'newpackage/deep/module.py'])
    def it_guards_a_new_source_file_without_any_list_edit(
        self, new_file: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        package_copy = _copy_package(tmp_path, monkeypatch)
        before = _guarded_digests()

        (package_copy / new_file).parent.mkdir(parents=True, exist_ok=True)
        (package_copy / new_file).write_text('VALUE = 1\n')

        assert _guarded_digests() != before

    @pytest.mark.parametrize('excluded_file', sorted(EXCLUDED_FROM_GUARD))
    def it_ignores_edits_to_an_excluded_file(
        self, excluded_file: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        package_copy = _copy_package(tmp_path, monkeypatch)
        before = _guarded_digests()

        target = package_copy / excluded_file
        target.write_text(target.read_text() + '\n_CHANGED = True\n')

        assert _guarded_digests() == before

    def it_keeps_the_digest_when_a_release_bump_rewrites_only_the_package_version(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        package_copy = _copy_package(tmp_path, monkeypatch)
        before = _guarded_digests()

        init_file = package_copy / '__init__.py'
        init_file.write_text(re.sub(r"__version__ = '[^']*'", "__version__ = '999.0.0'", init_file.read_text()))

        assert _guarded_digests() == before

    @pytest.mark.parametrize('excluded_path', sorted(EXCLUDED_FROM_GUARD))
    def it_names_only_existing_paths_in_the_exclusion_list(self, excluded_path: str) -> None:
        assert (PACKAGE_ROOT / excluded_path).exists(), (
            f'EXCLUDED_FROM_GUARD names {excluded_path!r}, which does not exist. Remove the stale exclusion.'
        )

    @pytest.mark.parametrize('excluded_path', sorted(EXCLUDED_FROM_GUARD))
    def it_gives_every_exclusion_a_reason(self, excluded_path: str) -> None:
        assert EXCLUDED_FROM_GUARD[excluded_path].strip(), f'{excluded_path!r} is excluded without a reason.'

    def it_excludes_nothing_that_the_verdict_path_imports(self) -> None:
        guarded = {source.relative_to(PACKAGE_ROOT).as_posix() for source in guarded_sources()}

        assert {'config.py', 'gremlins_options.py', 'plugin.py', 'verdicts.py', 'reporting/results.py'} <= guarded

    def it_catches_an_edit_to_the_collection_kill_confirmation(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        package_copy = _copy_package(tmp_path, monkeypatch)
        before = _guarded_digests()

        verdicts_source = package_copy / 'verdicts.py'
        original = 'if not is_collection_kill(result):'
        assert original in verdicts_source.read_text()
        verdicts_source.write_text(verdicts_source.read_text().replace(original, 'if True:'))

        assert _guarded_digests() != before

    def it_keeps_the_collection_kill_confirmation_out_of_plugin_py(self) -> None:
        plugin_source = (PACKAGE_ROOT / 'plugin.py').read_text(encoding='utf-8')

        assert 'def _confirm_collection_kill' not in plugin_source
