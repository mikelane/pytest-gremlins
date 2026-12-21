#!/usr/bin/env python3
"""Action snapshot check: compare the committed snapshot of the action's inputs with its latest release."""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
import json
import re
from typing import TYPE_CHECKING, TypeGuard

from check_action_cookbook import parse_action
from check_ci_passed import CannotCheckError

if TYPE_CHECKING:
    from check_ci_passed import Fetch

VERSION_TAG = re.compile(r'v\d+(?:\.\d+){0,2}(?:-[0-9A-Za-z.]+)?')
WHITESPACE = re.compile(r'\s+')


@dataclass(frozen=True)
class Snapshot:
    """The committed record of the action's inputs (name to default) and the release tag they came from."""

    action: str
    tag: str
    inputs: dict[str, str]


def parse_snapshot(text: str) -> Snapshot:
    """Read the snapshot JSON, refusing anything but an action, a tag and a non-empty map of string defaults."""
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
    """Return the inputs of ``action.yml`` at the tag of the repository's latest release."""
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


def compare_inputs(snapshot: dict[str, str], release: dict[str, str]) -> list[str]:
    """Return one readable line per input difference; empty when they match."""
    return [
        *(f'input `{name}` is in the release but not in the snapshot' for name in sorted(release.keys() - snapshot)),
        *(f'input `{name}` is in the snapshot but not in the release' for name in sorted(snapshot.keys() - release)),
        *(
            f'input `{name}` default: the snapshot has {snapshot[name]!r}, the release has {release[name]!r}'
            for name in sorted(snapshot.keys() & release.keys())
            if snapshot[name] != release[name]
        ),
    ]
