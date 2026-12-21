#!/usr/bin/env python3
"""Action snapshot check: compare the committed snapshot of the action's inputs with its latest release.

``tests/docs/action_inputs_snapshot.json`` records the input names and defaults of ``pytest-gremlins-action`` and
the release tag they came from. ``tests/docs/test_action_inputs_documented.py`` checks the docs against it. This
script asks GitHub for the action's latest release, reads ``action.yml`` at that tag, and compares its inputs with
the snapshot, so a new action release whose inputs changed prompts a docs update here. A newer tag with the same
inputs is a match.

Usage: ``check_action_snapshot.py SNAPSHOT``. Reads ``GITHUB_TOKEN`` (a read-only token is enough).

Exit codes: 0 when the inputs match, 1 when they differ (each difference is printed on stdout with a ``DIFF:``
prefix), 2 when the check could not run (no token, API errors, malformed answers, an unreadable snapshot; the reason
is printed on stderr). Exit 2 is never a difference.
"""

from __future__ import annotations

import argparse
import base64
import binascii
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import sys
from typing import (
    TYPE_CHECKING,
    TypeGuard,
)

from check_action_cookbook import (
    ParseError,
    parse_action,
)
from check_ci_passed import (
    CannotCheckError,
    github_fetcher,
)

if TYPE_CHECKING:
    from check_ci_passed import Fetch

VERSION_TAG = re.compile(r'v\d+(?:\.\d+){0,2}(?:-[0-9A-Za-z.]+)?')
WHITESPACE = re.compile(r'\s+')
DIFF_PREFIX = 'DIFF: '


@dataclass(frozen=True)
class Snapshot:
    """The committed record of the action's inputs (name to default) and the release tag they came from."""

    action: str
    tag: str
    inputs: dict[str, str]


def parse_snapshot(text: str) -> Snapshot:
    """Read the snapshot JSON, refusing anything but an action, a tag and a non-empty map of string defaults.

    Args:
        text: The snapshot file's contents.

    Returns:
        The parsed snapshot.

    Raises:
        CannotCheckError: If the text is not JSON, or lacks the action, the tag or a non-empty map of string defaults.
    """
    try:
        document = json.loads(text)
    except json.JSONDecodeError as error:
        raise CannotCheckError(f'the snapshot is not valid JSON: {error}') from error
    if not isinstance(document, dict):
        raise CannotCheckError('the snapshot is not a JSON object')
    action, tag, inputs = document.get('action'), document.get('tag'), document.get('inputs')
    if not isinstance(action, str) or not isinstance(tag, str):
        raise CannotCheckError('the snapshot needs an "action" and a "tag" string')
    if not _is_string_map(inputs) or not inputs:
        raise CannotCheckError('the snapshot "inputs" must map each input name to its default string')
    return Snapshot(action=action, tag=tag, inputs=dict(inputs))


def _is_string_map(value: object) -> TypeGuard[dict[str, str]]:
    return isinstance(value, dict) and all(isinstance(item, str) for pair in value.items() for item in pair)


@dataclass(frozen=True)
class ReleaseInputs:
    """The inputs (name to default) of action.yml at one release tag."""

    tag: str
    inputs: dict[str, str]


def latest_release_inputs(fetch: Fetch, repo: str) -> ReleaseInputs:
    """Return the inputs of ``action.yml`` at the tag of the repository's latest release.

    Args:
        fetch: Calls the GitHub REST API with a path and returns the decoded JSON answer.
        repo: The action's repository as ``owner/name``.

    Returns:
        The latest release tag and the inputs (name to default) of its ``action.yml``.

    Raises:
        CannotCheckError: If the release has no version tag or the ``action.yml`` contents cannot be decoded.
        ParseError: If the release's ``action.yml`` is not a valid action definition.
    """
    tag = _latest_release_tag(fetch, repo)
    action_yml = _decoded_contents(fetch(f'/repos/{repo}/contents/action.yml?ref={tag}'))
    return ReleaseInputs(tag=tag, inputs=parse_action(action_yml).inputs)


def _latest_release_tag(fetch: Fetch, repo: str) -> str:
    release = fetch(f'/repos/{repo}/releases/latest')
    tag = release.get('tag_name') if isinstance(release, dict) else None
    if not isinstance(tag, str):
        raise CannotCheckError(f'the latest release of {repo} has no tag_name: {release!r:.200}')
    if not VERSION_TAG.fullmatch(tag):
        raise CannotCheckError(f'the latest release tag of {repo}, {tag!r}, is not a version tag')
    return tag


def _decoded_contents(contents: object) -> str:
    if not isinstance(contents, dict) or contents.get('encoding') != 'base64':
        raise CannotCheckError(f'the action.yml contents are not base64 encoded: {contents!r:.200}')
    encoded = contents.get('content')
    if not isinstance(encoded, str):
        raise CannotCheckError('the action.yml contents have no content field')
    try:
        return base64.b64decode(WHITESPACE.sub('', encoded), validate=True).decode('utf-8')
    except (binascii.Error, UnicodeDecodeError) as error:
        raise CannotCheckError(f'the action.yml contents cannot be decoded: {error}') from error


def compare_inputs(snapshot_inputs: dict[str, str], release_inputs: dict[str, str]) -> list[str]:
    """Return one readable line per input difference; empty when they match.

    Args:
        snapshot_inputs: The snapshot's inputs, name to default.
        release_inputs: The latest release's inputs, name to default.

    Returns:
        Added inputs, then removed inputs, then changed defaults, each group sorted by name.
    """
    added = release_inputs.keys() - snapshot_inputs
    removed = snapshot_inputs.keys() - release_inputs
    changed = snapshot_inputs.keys() & release_inputs.keys()
    return [
        *(f'input `{name}` is in the release but not in the snapshot' for name in sorted(added)),
        *(f'input `{name}` is in the snapshot but not in the release' for name in sorted(removed)),
        *(
            f'input `{name}` default: the snapshot has {snapshot_inputs[name]!r}, '
            f'the release has {release_inputs[name]!r}'
            for name in sorted(changed)
            if snapshot_inputs[name] != release_inputs[name]
        ),
    ]


def _github_token() -> str:
    token = os.environ.get('GITHUB_TOKEN', '')
    if not token:
        raise CannotCheckError('GITHUB_TOKEN is not set')
    return token


def _read_snapshot(path: Path) -> Snapshot:
    try:
        return parse_snapshot(path.read_text(encoding='utf-8'))
    except (OSError, UnicodeDecodeError) as error:
        raise CannotCheckError(f'cannot read the snapshot {path}: {error}') from error


def _report_differences(snapshot: Snapshot, release: ReleaseInputs, differences: list[str]) -> None:
    print(
        f'The inputs of {snapshot.action} at its latest release ({release.tag}) differ from the snapshot '
        f'({snapshot.tag}). Update the docs that use the action, then the snapshot:'
    )
    for line in differences:
        print(f'{DIFF_PREFIX}{line}')


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the process exit code.

    Args:
        argv: The command-line arguments; ``None`` reads ``sys.argv``.

    Returns:
        0 when the inputs match, 1 when they differ, 2 when the check could not run.
    """
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('snapshot', type=Path, help='path to the committed snapshot JSON')
    args = parser.parse_args(argv)
    try:
        snapshot = _read_snapshot(args.snapshot)
        release = latest_release_inputs(github_fetcher(_github_token()), snapshot.action)
    except (CannotCheckError, ParseError) as error:
        print(f'could not check the action snapshot: {error}', file=sys.stderr)
        return 2
    except Exception as error:  # exit 2 must never be confused with a difference (exit 1)
        print(f'could not check the action snapshot: unexpected {type(error).__name__}: {error}', file=sys.stderr)
        return 2
    differences = compare_inputs(snapshot.inputs, release.inputs)
    if differences:
        _report_differences(snapshot, release, differences)
        return 1
    print(f'The snapshot ({snapshot.tag}) matches the inputs of the latest release ({release.tag}).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
