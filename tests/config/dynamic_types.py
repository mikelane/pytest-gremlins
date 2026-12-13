"""Names for values whose shape only the file they came from knows: parsed YAML or JSON, and loaded script modules."""

from __future__ import annotations

from typing import Any

JsonObject = dict[str, Any]  # any: parsed YAML and JSON documents have no schema the checker can see
Dynamic = Any  # any: values read from parsed documents or from scripts loaded by path carry no static type


def json_object(value: object) -> JsonObject:
    """Return ``value`` once it is known to be a mapping, so the rest of the test can index it."""
    assert isinstance(value, dict), f'expected a mapping, got {type(value).__name__}'
    return value


def json_objects(value: object) -> list[JsonObject]:
    """Return ``value`` once it is known to be a list of mappings."""
    assert isinstance(value, list), f'expected a list, got {type(value).__name__}'
    return [json_object(item) for item in value]
