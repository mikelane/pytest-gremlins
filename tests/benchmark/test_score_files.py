"""Tests for the scorer's typed file parsers (#1109): well-formed files parse, malformed ones name the bad field."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

_REPO = str(Path(__file__).parents[2])
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)

from benchmarks.score_files import (  # noqa: E402
    ReferenceEnvironment,
    ScorerError,
    parse_corpus,
    parse_reference,
    parse_score_file,
)

EDIT = {'file': 'a.py', 'old': 'x', 'new': 'y', 'description': 'fixture edit'}
PROJECT = {
    'url': 'u',
    'tag': 'v1',
    'commit': 'c',
    'gremlin_targets': 'src',
    'timeout_seconds': 5,
    'edit': EDIT,
}
RUN = {'seconds': 1.5, 'gremlins_tested': 2, 'cache_hits': 0, 'load_avg': 0.5, 'verdicts': {'a': 'zapped'}}
SCORE = {
    'schema': 3,
    'ref': 'main',
    'ref_sha': 'f' * 40,
    'node': 'box',
    'system': 'mac',
    'python': '3.13.0',
    'started_at': 'now',
    'repeats': 1,
    'gremlins_args': ['--gremlin-cache'],
    'corpus': {'proj': {'url': 'u', 'tag': 'v1', 'commit': 'c', 'edit': EDIT, 'packages': ['pytest==8.0.0']}},
    'projects': {'proj': {'scenarios': {'cold': {'runs': [RUN]}, 'edit_loop': {'runs': [RUN]}}}},
}


@pytest.mark.small
class DescribeParseCorpus:
    def it_reads_a_project_with_defaults_for_the_optional_fields(self) -> None:
        project = parse_corpus({'projects': {'proj': PROJECT}}, 'corpus')['proj']

        assert (project.tag, project.requirements, project.pytest_args, project.env, project.holdout) == (
            'v1',
            (),
            (),
            {},
            False,
        )
        assert project.edit.file == 'a.py'

    def it_reads_the_env_table(self) -> None:
        project = parse_corpus({'projects': {'proj': {**PROJECT, 'env': {'PYTEST_ADDOPTS': '--x'}}}}, 'corpus')['proj']

        assert project.env == {'PYTEST_ADDOPTS': '--x'}

    def it_reads_the_optional_fields_when_they_are_present(self) -> None:
        full = {**PROJECT, 'requirements': ['pytest'], 'pytest_args': ['-x'], 'holdout': True}

        project = parse_corpus({'projects': {'proj': full}}, 'corpus')['proj']

        assert (project.requirements, project.pytest_args, project.holdout) == (('pytest',), ('-x',), True)

    def it_names_the_missing_field(self) -> None:
        broken = {key: value for key, value in PROJECT.items() if key != 'commit'}

        with pytest.raises(ScorerError, match=r"corpus\.projects\.proj: missing field 'commit'"):
            parse_corpus({'projects': {'proj': broken}}, 'corpus')

    def it_names_a_field_of_the_wrong_type(self) -> None:
        with pytest.raises(ScorerError, match=r'timeout_seconds: expected an integer, got str'):
            parse_corpus({'projects': {'proj': {**PROJECT, 'timeout_seconds': 'soon'}}}, 'corpus')

    def it_rejects_a_boolean_where_an_integer_is_expected(self) -> None:
        with pytest.raises(ScorerError, match='got a boolean'):
            parse_corpus({'projects': {'proj': {**PROJECT, 'timeout_seconds': True}}}, 'corpus')


@pytest.mark.small
class DescribeParseScoreFile:
    def it_reads_a_score_file(self) -> None:
        score = parse_score_file(SCORE, 'a.json')

        assert score.node == 'box'
        assert score.corpus['proj'].edit.old == 'x'
        assert score.corpus['proj'].packages == ('pytest==8.0.0',)
        assert score.projects['proj']['cold'][0].verdicts == {'a': 'zapped'}

    def it_names_a_missing_field(self) -> None:
        broken = {key: value for key, value in SCORE.items() if key != 'node'}

        with pytest.raises(ScorerError, match=r"a\.json: missing field 'node'"):
            parse_score_file(broken, 'a.json')

    def it_rejects_another_schema_and_says_to_run_again(self) -> None:
        with pytest.raises(ScorerError, match='run the scorer again'):
            parse_score_file({**SCORE, 'schema': 2}, 'a.json')

    def it_rejects_a_scenario_without_runs(self) -> None:
        empty = {'proj': {'scenarios': {'cold': {'runs': []}, 'edit_loop': {'runs': [RUN]}}}}

        with pytest.raises(ScorerError, match=r'cold\.runs: no runs'):
            parse_score_file({**SCORE, 'projects': empty}, 'a.json')

    def it_names_a_verdict_that_is_not_a_string(self) -> None:
        bad = {**RUN, 'verdicts': {'a': 1}}
        projects = {'proj': {'scenarios': {'cold': {'runs': [bad]}, 'edit_loop': {'runs': [RUN]}}}}

        with pytest.raises(ScorerError, match=r'verdicts\.a: expected a string'):
            parse_score_file({**SCORE, 'projects': projects}, 'a.json')

    def it_rejects_a_document_that_is_not_an_object(self) -> None:
        with pytest.raises(ScorerError, match='expected an object, got list'):
            parse_score_file([], 'a.json')

    @pytest.mark.parametrize('field', ['gremlins_tested', 'cache_hits'])
    def it_rejects_a_negative_count(self, field: str) -> None:
        bad = {**RUN, field: -1}
        projects = {'proj': {'scenarios': {'cold': {'runs': [bad]}, 'edit_loop': {'runs': [RUN]}}}}

        with pytest.raises(ScorerError, match=rf'runs\[0\]\.{field}: expected a count of 0 or more, got -1'):
            parse_score_file({**SCORE, 'projects': projects}, 'a.json')

    @pytest.mark.parametrize('seconds', [0, 0.0, -5.0, float('nan'), float('inf'), float('-inf')])
    def it_rejects_seconds_that_are_not_a_positive_finite_time(self, seconds: float) -> None:
        bad = {**RUN, 'seconds': seconds}
        projects = {'proj': {'scenarios': {'cold': {'runs': [bad]}, 'edit_loop': {'runs': [RUN]}}}}

        with pytest.raises(ScorerError, match=r'runs\[0\]\.seconds: expected a positive, finite number of seconds'):
            parse_score_file({**SCORE, 'projects': projects}, 'a.json')


@pytest.mark.small
class DescribeParseReference:
    def it_reads_both_scenarios(self) -> None:
        scenario = {'verdicts': {'a': 'zapped'}, 'unstable': ['b']}
        document = {
            'schema': 1,
            'project': 'proj',
            'tag': 'v1',
            'edit': EDIT,
            'scenarios': {'cold': scenario, 'edit_loop': scenario},
        }

        reference = parse_reference(document, 'proj.json')

        assert reference.scenarios['cold'].unstable == ('b',)
        assert reference.tag == 'v1'

    def it_refuses_a_reference_with_no_gremlins_in_a_scenario(self) -> None:
        empty = {'verdicts': {}, 'unstable': []}
        full = {'verdicts': {'a': 'zapped'}, 'unstable': []}
        document = {
            'schema': 1,
            'project': 'proj',
            'tag': 'v1',
            'edit': EDIT,
            'scenarios': {'cold': full, 'edit_loop': empty},
        }

        with pytest.raises(ScorerError, match=r'edit_loop\.verdicts: the reference has no gremlins'):
            parse_reference(document, 'proj.json')

    @pytest.mark.parametrize('schema', [2, 0, '1'])
    def it_refuses_a_reference_with_another_schema(self, schema: object) -> None:
        scenario = {'verdicts': {'a': 'zapped'}, 'unstable': []}
        document = {
            'schema': schema,
            'project': 'proj',
            'tag': 'v1',
            'edit': EDIT,
            'scenarios': {'cold': scenario, 'edit_loop': scenario},
        }

        with pytest.raises(ScorerError, match=r'proj\.json'):
            parse_reference(document, 'proj.json')

    def it_refuses_a_reference_with_no_schema(self) -> None:
        scenario = {'verdicts': {'a': 'zapped'}, 'unstable': []}
        scenarios = {'cold': scenario, 'edit_loop': scenario}
        document = {'project': 'proj', 'tag': 'v1', 'edit': EDIT, 'scenarios': scenarios}

        with pytest.raises(ScorerError, match="missing field 'schema'"):
            parse_reference(document, 'proj.json')

    def it_names_the_missing_scenario(self) -> None:
        document = {'schema': 1, 'project': 'proj', 'tag': 'v1', 'edit': EDIT, 'scenarios': {}}

        with pytest.raises(ScorerError, match="missing field 'cold'"):
            parse_reference(document, 'proj.json')


FULL_SCENARIO = {'verdicts': {'a': 'zapped'}, 'unstable': []}


@pytest.mark.small
class DescribeParseReferenceEnvironment:
    def _document(self, **extra: object) -> dict[str, object]:
        scenarios = {'cold': FULL_SCENARIO, 'edit_loop': FULL_SCENARIO}
        return {'schema': 1, 'project': 'proj', 'tag': 'v1', 'edit': EDIT, 'scenarios': scenarios, **extra}

    def it_reads_the_environment_a_reference_recorded(self) -> None:
        environment = {'python': '3.13.18', 'packages': ['pytest==8.4.0'], 'backfilled': True}

        reference = parse_reference(self._document(environment=environment), 'proj.json')

        assert reference.environment == ReferenceEnvironment('3.13.18', ('pytest==8.4.0',), backfilled=True)

    def it_reads_a_reference_that_records_no_environment(self) -> None:
        assert parse_reference(self._document(), 'proj.json').environment is None

    def it_treats_an_environment_as_made_with_the_reference_unless_it_says_backfilled(self) -> None:
        environment = {'python': '3.13.18', 'packages': []}

        reference = parse_reference(self._document(environment=environment), 'proj.json')

        assert reference.environment == ReferenceEnvironment('3.13.18', (), backfilled=False)

    @pytest.mark.parametrize(
        ('environment', 'problem'),
        [
            ({'python': '3.13.18', 'packages': 'pytest'}, r'proj\.json\.environment\.packages: expected a list'),
            ({'packages': []}, r"proj\.json\.environment: missing field 'python'"),
            ({'python': '3.13.18'}, r"proj\.json\.environment: missing field 'packages'"),
            (
                {'python': '3.13.18', 'packages': [], 'backfilled': 'yes'},
                r'proj\.json\.environment\.backfilled: expected a boolean',
            ),
            (None, r'proj\.json\.environment: expected'),
        ],
    )
    def it_names_the_bad_field_of_a_malformed_environment(self, environment: object, problem: str) -> None:
        with pytest.raises(ScorerError, match=problem):
            parse_reference(self._document(environment=environment), 'proj.json')
