"""Typed views of parsed YAML and JSON documents.

A parsed document is ``object`` to the checker. Each helper asserts the shape a test relies on and returns it typed,
so a document that stops having that shape fails the assert instead of passing silently.
"""

from __future__ import annotations

JsonObject = dict[str, object]


def json_object(value: object) -> JsonObject:
    """Return ``value`` once it is known to be a mapping with string keys."""
    assert isinstance(value, dict), f'expected a mapping, got {type(value).__name__}'
    non_string_keys = [key for key in value if not isinstance(key, str)]
    assert not non_string_keys, f'expected string keys, got {non_string_keys!r}'
    return {str(key): item for key, item in value.items()}


def json_objects(value: object) -> list[JsonObject]:
    """Return ``value`` once it is known to be a list of mappings."""
    assert isinstance(value, list), f'expected a list, got {type(value).__name__}'
    return [json_object(item) for item in value]


def json_list(value: object) -> list[object]:
    """Return ``value`` once it is known to be a list."""
    assert isinstance(value, list), f'expected a list, got {type(value).__name__}'
    return list(value)


def yaml_mapping(value: object) -> dict[object, object]:
    """Return ``value`` once it is known to be a mapping; YAML 1.1 reads an ``on`` key as ``True``."""
    assert isinstance(value, dict), f'expected a mapping, got {type(value).__name__}'
    return dict(value)


def json_object_map(value: object) -> dict[str, JsonObject]:
    """Return ``value`` once it is known to be a mapping whose values are mappings."""
    return {name: json_object(item) for name, item in json_object(value).items()}


def json_text(value: object) -> str:
    """Return ``value`` once it is known to be a string."""
    assert isinstance(value, str), f'expected a string, got {type(value).__name__}'
    return value
