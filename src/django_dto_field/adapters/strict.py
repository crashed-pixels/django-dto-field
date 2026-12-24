"""Protect dataclass members during mixed-version deployments."""

from collections.abc import Sequence
from functools import cached_property
from typing import Any

from msgspec import inspect

from django_dto_field.adapters.base import DTO
from django_dto_field.adapters.msgspec import MsgspecAdapter
from django_dto_field.exceptions.base import DTOValidationError


def _check_members(
    payload: dict[str, Any], schema: inspect.DataclassType, path: str
) -> None:
    """Check supplied members, allowing omitted defaults."""
    members = {field.encode_name: field.type for field in schema.fields}
    for key, child in payload.items():
        location = f"{path}.{key}"
        if key not in members:
            raise DTOValidationError(f"Unknown dataclass field: {location}")
        _check_unknown_fields(child, members[key], location)


def _check_mapping(payload: dict[str, Any], schema: inspect.Type, path: str) -> None:
    """Only dataclasses restrict the set of keys in a mapping."""
    if isinstance(schema, inspect.DictType):
        for key, child in payload.items():
            _check_unknown_fields(child, schema.value_type, f"{path}[{key!r}]")
    elif isinstance(schema, inspect.DataclassType):
        _check_members(payload, schema, path)


def _check_sequence(nodes: Sequence[object], schema: inspect.Type, path: str) -> None:
    """Follow homogeneous collections and fixed-length tuple annotations."""
    if isinstance(schema, inspect.CollectionType):
        for index, child in enumerate(nodes):
            _check_unknown_fields(child, schema.item_type, f"{path}[{index}]")
    elif isinstance(schema, inspect.TupleType):
        pairs = zip(nodes, schema.item_types, strict=False)
        for index, (child, annotation) in enumerate(pairs):
            _check_unknown_fields(child, annotation, f"{path}[{index}]")


def _check_unknown_fields(node: object, schema: inspect.Type, path: str) -> None:
    """Follow msgspec's resolved annotations through nested containers."""
    if isinstance(schema, inspect.Metadata):
        schema = schema.type
    if isinstance(schema, inspect.UnionType):
        for option in schema.types:
            _check_unknown_fields(node, option, path)
    elif isinstance(node, dict):
        _check_mapping(node, schema, path)
    elif isinstance(node, (list, tuple)):
        _check_sequence(node, schema, path)


class StrictMsgspecAdapter(MsgspecAdapter[DTO]):
    """Reject unknown dataclass fields while leaving dictionary keys unrestricted.

    Select with ``adapter=StrictMsgspecAdapter`` on either DTO field.
    """

    def from_data(self, payload: dict[str, Any]) -> DTO:
        """Report the path of an unknown field before constructing the DTO."""
        _check_unknown_fields(payload, self._schema_info, "$")
        return super().from_data(payload)

    @cached_property
    def _schema_info(self) -> inspect.Type:
        """Resolve forward references on first use."""
        return inspect.type_info(self.schema)
