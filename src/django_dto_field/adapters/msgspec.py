"""Validate dictionaries and nested dataclasses with :mod:`msgspec`."""

from dataclasses import fields, is_dataclass
from typing import Any, Generic, TypeGuard, cast

import msgspec

from django_dto_field.adapters.base import DTO
from django_dto_field.exceptions.base import (
    DTOValidationError,
    SchemaError,
    SerializationError,
)


def _string_key(key: object) -> str:
    """Return the text that :func:`msgspec.to_builtins` gives to a mapping key."""
    converted = msgspec.to_builtins({key: None}, str_keys=True)
    return cast(str, next(iter(converted)))


def _mapping_path(path: str, key: object) -> str:
    """Append a mapping key to the dotted path used in collision messages."""
    return f"{path}[{key!r}]"


def _child_path(path: str, segment: str) -> str:
    """Append a dataclass member name to the dotted path."""
    return segment if not path else f"{path}.{segment}"


def _check_kind_keys(mapping: dict[Any, Any], path: str) -> None:
    """Reject mappings whose distinct keys share one string representation."""
    titles: dict[str, object] = {
        key: key for key in mapping if isinstance(key, str)
    }
    for key in mapping:
        if isinstance(key, str):
            continue
        text = _string_key(key)
        if text in titles:
            raise SerializationError(
                f"Key {key!r} in {path or 'the DTO'} collides with "
                f"{titles[text]!r} after conversion to a string key.",
            )
        titles[text] = key


def _check_nested_keys(value: object, path: str) -> None:
    """Walk dictionaries, sequences, and dataclasses looking for lost keys."""
    if isinstance(value, dict):
        _check_kind_keys(value, path)
        for key, child in value.items():
            _check_nested_keys(child, _mapping_path(path, key))
    elif isinstance(value, (list, tuple)):
        for index, child in enumerate(value):
            _check_nested_keys(child, f"{path}[{index}]")
    elif is_dataclass(value) and not isinstance(value, type):
        for field in fields(value):
            member = getattr(value, field.name)
            _check_nested_keys(member, _child_path(path, field.name))


class MsgspecAdapter(Generic[DTO]):
    """Adapt dictionaries and dataclasses using strict msgspec conversion.

    :param schema: :class:`dict` or an importable dataclass class.
    :raises ~django_dto_field.exceptions.base.SchemaError: If unsupported.

    Dataclass annotations are validated when loading mappings. Dumped values are
    JSON-compatible, including nested dataclasses and supported temporal values.
    """

    def __init__(self, schema: type[DTO]) -> None:
        supported_schema = isinstance(schema, type) and (
            schema is dict or is_dataclass(schema)
        )
        if not supported_schema:
            raise SchemaError("Schema must be dict or a dataclass class.")
        self.schema = schema

    def is_instance(self, instance: object) -> TypeGuard[DTO]:
        """Recognize an instance of the configured dict or dataclass schema."""
        return isinstance(instance, self.schema)

    def to_data(self, instance: DTO) -> dict[str, Any]:
        """Convert dataclass members to JSON-compatible values."""
        try:
            _check_nested_keys(instance, "")
            return cast(dict[str, Any], msgspec.to_builtins(instance, str_keys=True))
        except (TypeError, ValueError, RecursionError) as error:
            raise SerializationError(str(error)) from error

    def from_data(self, payload: dict[str, Any]) -> DTO:
        """Reconstruct nested dataclasses, strictly validating annotations."""
        try:
            return msgspec.convert(payload, type=self.schema, strict=True)
        except (TypeError, ValueError) as error:
            raise DTOValidationError(str(error)) from error
