"""Prepare annotated mappings without coercing ordinary DTO values."""

import re
from collections.abc import Iterable, Iterator, Sequence
from itertools import repeat
from typing import Any, NamedTuple

from msgspec import inspect

from django_dto_field.adapters.paths import Path, format_path
from django_dto_field.exceptions.base import DTOValidationError

_INTEGER = re.compile(r"0|-?[1-9][0-9]*")


def _unwrap(schema: inspect.Type) -> inspect.Type:
    """Expose the underlying type while leaving validation to msgspec."""
    return schema.type if isinstance(schema, inspect.Metadata) else schema


def _children(schema: inspect.Type) -> Iterable[inspect.Type]:
    """Follow the same container types as payload preparation."""
    if isinstance(schema, inspect.DataclassType):
        yield from (field.type for field in schema.fields)
    if isinstance(schema, inspect.DictType):
        yield schema.value_type
    if isinstance(schema, inspect.UnionType):
        yield from schema.types
    if isinstance(schema, inspect.CollectionType):
        yield schema.item_type
    if isinstance(schema, inspect.TupleType):
        yield from schema.item_types


def _has_integer_keys(schema: inspect.Type) -> bool:
    """Check the schema graph once, including recursive dataclasses."""
    pending = [schema]
    visited: set[int] = set()
    while pending:
        current = _unwrap(pending.pop())
        if isinstance(current, inspect.DictType) and isinstance(
            _unwrap(current.key_type), inspect.IntType
        ):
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


class _Visit(NamedTuple):
    """Locate a child in its parent's private copy of the input."""

    parent: dict[Any, Any] | list[Any]
    key: Any
    schema: inspect.Type
    path: Path

    def sequence(
        self, nodes: Sequence[object], schema: inspect.Type
    ) -> Iterator["_Visit"]:
        """Visit known items and leave length validation to msgspec."""
        annotations: Iterable[inspect.Type]
        if isinstance(schema, inspect.CollectionType):
            annotations = repeat(schema.item_type, len(nodes))
        elif isinstance(schema, inspect.TupleType):
            annotations = schema.item_types[: len(nodes)]
        else:
            return
        prepared = list(nodes)
        self.parent[self.key] = prepared
        for index, annotation in enumerate(annotations):
            yield _Visit(prepared, index, annotation, (*self.path, ("key", index)))


class SchemaCheck:
    """Index dataclass members lazily within one resolved schema graph."""

    def __init__(self, schema: inspect.Type, *, reject_unknown: bool) -> None:
        self.schema = schema
        self._reject_unknown = reject_unknown
        self.required = reject_unknown or _has_integer_keys(schema)
        self._members: dict[int, dict[str, inspect.Type]] = {}

    def prepare(self, payload: object) -> object:
        """Walk depth first without consuming a Python call frame per level."""
        root = [payload]
        active: set[int] = set()
        pending = [self._visit(_Visit(root, 0, self.schema, ()), active)]
        while pending:
            child = next(pending[-1], None)
            if child is None:
                pending.pop()
            else:
                pending.append(self._visit(child, active))
        return root[0]

    def _visit(self, visit: _Visit, active: set[int]) -> Iterator[_Visit]:
        node = visit.parent[visit.key]
        if not isinstance(node, (dict, list, tuple)):
            return
        schema = _unwrap(visit.schema)
        if isinstance(schema, inspect.UnionType):
            for option in schema.types:
                yield _Visit(visit.parent, visit.key, option, visit.path)
            return

        # Only the current path is active. Siblings may share a container.
        if id(node) in active:
            raise DTOValidationError("Circular reference in DTO data.")
        active.add(id(node))
        if isinstance(node, dict):
            yield from self._mapping(node, schema, visit)
        else:
            yield from visit.sequence(node, schema)
        active.remove(id(node))

    def _mapping(
        self, payload: dict[Any, Any], schema: inspect.Type, visit: _Visit
    ) -> Iterator[_Visit]:
        if isinstance(schema, inspect.DictType):
            if isinstance(_unwrap(schema.key_type), inspect.IntType):
                mapping = _integer_keys(payload, visit.path)
            else:
                mapping = payload.copy()
            visit.parent[visit.key] = mapping
            for key in mapping:
                yield _Visit(
                    mapping, key, schema.value_type, (*visit.path, ("key", key))
                )
        elif isinstance(schema, inspect.DataclassType):
            prepared = payload.copy()
            visit.parent[visit.key] = prepared
            yield from self._dataclass(prepared, schema, visit.path)

    def _dataclass(
        self, payload: dict[str, Any], schema: inspect.DataclassType, path: Path
    ) -> Iterator[_Visit]:
        # The root retains the unhashable schema nodes for this cache's lifetime.
        members = self._members.get(id(schema))
        if members is None:
            members = {field.encode_name: field.type for field in schema.fields}
            self._members[id(schema)] = members
        for key, child in payload.items():
            if self._reject_unknown and key not in members:
                location = format_path((*path, ("member", key)), "$")
                raise DTOValidationError(f"Unknown dataclass field: {location}")
            if key in members and isinstance(child, (dict, list, tuple)):
                annotation = members[key]
                yield _Visit(payload, key, annotation, (*path, ("member", key)))
