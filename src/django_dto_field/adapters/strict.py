"""Protect dataclass members during mixed-version deployments."""

from collections.abc import Sequence
from functools import cached_property
from typing import Any

from msgspec import inspect

from django_dto_field.adapters.base import DTO
from django_dto_field.adapters.msgspec import MsgspecAdapter
from django_dto_field.adapters.paths import Path, format_path
from django_dto_field.exceptions.base import DTOValidationError


class _SchemaCheck:
    """Index dataclass members lazily within one resolved schema graph."""

    def __init__(self, schema: inspect.Type) -> None:
        self.schema = schema
        self._members: dict[int, dict[str, inspect.Type]] = {}

    def check(self, node: object, schema: inspect.Type, path: Path) -> None:
        if isinstance(schema, inspect.Metadata):
            schema = schema.type
        if isinstance(schema, inspect.UnionType):
            for option in schema.types:
                self.check(node, option, path)
        elif isinstance(node, dict):
            self._mapping(node, schema, path)
        elif isinstance(node, (list, tuple)):
            self._sequence(node, schema, path)

    def _mapping(
        self, payload: dict[str, Any], schema: inspect.Type, path: Path
    ) -> None:
        if isinstance(schema, inspect.DictType):
            for key, child in payload.items():
                self.check(child, schema.value_type, (*path, ("key", key)))
        elif isinstance(schema, inspect.DataclassType):
            self._dataclass(payload, schema, path)

    def _dataclass(
        self, payload: dict[str, Any], schema: inspect.DataclassType, path: Path
    ) -> None:
        # The root retains the unhashable schema nodes for this cache's lifetime.
        members = self._members.get(id(schema))
        if members is None:
            members = {field.encode_name: field.type for field in schema.fields}
            self._members[id(schema)] = members
        for key, child in payload.items():
            if key not in members:
                location = format_path((*path, ("member", key)), "$")
                raise DTOValidationError(f"Unknown dataclass field: {location}")
            if isinstance(child, (dict, list, tuple)):
                self.check(child, members[key], (*path, ("member", key)))

    def _sequence(
        self, nodes: Sequence[object], schema: inspect.Type, path: Path
    ) -> None:
        if isinstance(schema, inspect.CollectionType):
            for index, child in enumerate(nodes):
                self.check(child, schema.item_type, (*path, ("key", index)))
        elif isinstance(schema, inspect.TupleType):
            pairs = zip(nodes, schema.item_types, strict=False)
            for index, (child, annotation) in enumerate(pairs):
                self.check(child, annotation, (*path, ("key", index)))


class StrictMsgspecAdapter(MsgspecAdapter[DTO]):
    """Reject unknown dataclass fields while leaving dictionary keys unrestricted.

    Select with ``adapter=StrictMsgspecAdapter`` on either DTO field.
    """

    def from_data(self, payload: dict[str, Any]) -> DTO:
        """Report the path of an unknown field before constructing the DTO."""
        self._checker.check(payload, self._checker.schema, ())
        return super().from_data(payload)

    @cached_property
    def _checker(self) -> _SchemaCheck:
        """Resolve forward references on first use."""
        return _SchemaCheck(inspect.type_info(self.schema))
