"""Prepare annotated mappings without coercing ordinary DTO values."""

import re
from collections.abc import Iterable, Sequence
from typing import Any

from msgspec import inspect

from django_dto_field.adapters.paths import Path, format_path
from django_dto_field.exceptions.base import DTOValidationError, SchemaError

_INTEGER = re.compile(r"0|-?[1-9][0-9]*")


def _children(schema: inspect.Type) -> Iterable[inspect.Type]:
    """Follow the same container types as payload preparation."""
    if isinstance(schema, inspect.DataclassType):
        yield from (field.type for field in schema.fields)
    if isinstance(schema, inspect.Metadata):
        yield schema.type
    if isinstance(schema, inspect.UnionType):
        yield from schema.types
    if isinstance(schema, inspect.CollectionType):
        yield schema.item_type
    if isinstance(schema, inspect.TupleType):
        yield from schema.item_types


def _has_mappings(schema: inspect.Type) -> bool:
    """Skip payload traversal for ordinary dataclasses, including recursive ones."""
    pending = [schema]
    visited: set[int] = set()
    while pending:
        current = pending.pop()
        if isinstance(current, inspect.DictType):
            return True
        if id(current) not in visited:
            visited.add(id(current))
            pending.extend(_children(current))
    return False


def _integer_key(key: object, path: Path) -> int:
    """Accept the exact spelling produced by dumping a Python integer."""
    if isinstance(key, str) and _INTEGER.fullmatch(key):
        return int(key)
    if isinstance(key, int) and not isinstance(key, bool):
        return key
    raise DTOValidationError(
        f"Expected a canonical integer key in {format_path(path)}: {key!r}."
    )


def _integer_keys(payload: dict[Any, Any], path: Path) -> dict[int, Any]:
    """Check mixed integer and string inputs before assigning each value."""
    restored: dict[int, Any] = {}
    for key, child in payload.items():
        number = _integer_key(key, path)
        if number in restored:
            raise DTOValidationError(
                f"Key {key!r} in {format_path(path)} collides with another integer key."
            )
        restored[number] = child
    return restored


def _mapping_keys(
    payload: dict[Any, Any], annotation: inspect.Type, path: Path
) -> dict[Any, Any]:
    """Resolve key annotations before allowing conversion of mapping values."""
    if isinstance(annotation, inspect.Metadata):
        annotation = annotation.type
    if isinstance(annotation, inspect.IntType):
        return _integer_keys(payload, path)
    if isinstance(annotation, (inspect.StrType, inspect.AnyType)):
        return payload
    raise SchemaError(
        f"Unsupported mapping key type in {format_path(path)}. Use str or int keys."
    )


class SchemaCheck:
    """Index dataclass members lazily within one resolved schema graph."""

    def __init__(self, schema: inspect.Type, *, reject_unknown: bool) -> None:
        self.schema = schema
        self._reject_unknown = reject_unknown
        self.required = reject_unknown or _has_mappings(schema)
        self._members: dict[int, dict[str, inspect.Type]] = {}

    def prepare(self, node: object, schema: inspect.Type, path: Path) -> object:
        """Restore integer keys only where requested by a mapping annotation."""
        if isinstance(schema, inspect.Metadata):
            schema = schema.type
        if isinstance(schema, inspect.UnionType):
            for option in schema.types:
                node = self.prepare(node, option, path)
        elif isinstance(node, dict):
            node = self._mapping(node, schema, path)
        elif isinstance(node, (list, tuple)):
            node = self._sequence(node, schema, path)
        return node

    def _mapping(
        self, payload: dict[str, Any], schema: inspect.Type, path: Path
    ) -> dict[Any, Any]:
        if isinstance(schema, inspect.DictType):
            mapping = _mapping_keys(payload, schema.key_type, path)
            return {
                key: self.prepare(child, schema.value_type, (*path, ("key", key)))
                for key, child in mapping.items()
            }
        if isinstance(schema, inspect.DataclassType):
            return self._dataclass(payload, schema, path)
        return payload

    def _dataclass(
        self, payload: dict[str, Any], schema: inspect.DataclassType, path: Path
    ) -> dict[str, Any]:
        # The root retains the unhashable schema nodes for this cache's lifetime.
        members = self._members.get(id(schema))
        if members is None:
            members = {field.encode_name: field.type for field in schema.fields}
            self._members[id(schema)] = members
        prepared = payload.copy()
        for key, child in payload.items():
            if self._reject_unknown and key not in members:
                location = format_path((*path, ("member", key)), "$")
                raise DTOValidationError(f"Unknown dataclass field: {location}")
            if key in members and isinstance(child, (dict, list, tuple)):
                prepared[key] = self.prepare(
                    child, members[key], (*path, ("member", key))
                )
        return prepared

    def _sequence(
        self, nodes: Sequence[object], schema: inspect.Type, path: Path
    ) -> Sequence[object]:
        if isinstance(schema, inspect.CollectionType):
            return [
                self.prepare(child, schema.item_type, (*path, ("key", index)))
                for index, child in enumerate(nodes)
            ]
        if isinstance(schema, inspect.TupleType):
            prepared = list(nodes)
            pairs = zip(nodes, schema.item_types, strict=False)
            for index, (child, annotation) in enumerate(pairs):
                prepared[index] = self.prepare(
                    child, annotation, (*path, ("key", index))
                )
            return prepared
        return nodes
