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

_SCALAR_TYPES = (str, int, bool, float, type(None))


def _string_key(key: object) -> str:
    """Return the text that :func:`msgspec.to_builtins` gives to a mapping key."""
    converted = msgspec.to_builtins({key: None}, str_keys=True)
    return cast(str, next(iter(converted)))


def _check_kind_keys(mapping: dict[Any, Any], path: str) -> None:  # noqa: WPS210
    """Reject mappings whose distinct keys share one string representation."""
    titles: dict[str, object] = {key: key for key in mapping if isinstance(key, str)}
    for key in mapping:
        if isinstance(key, str):
            continue
        text = _string_key(key)
        if text in titles:
            existing = titles[text]  # noqa: WPS529
            location = path or "the DTO"
            message = (
                f"Key {key!r} in {location} collides with {existing!r} after "
                "string conversion."
            )
            raise SerializationError(message)
        titles[text] = key


def _is_scalar(node: object) -> bool:
    """Skip only built-in leaves; subclasses can carry dataclass fields."""
    return type(node) in _SCALAR_TYPES  # noqa: WPS516


def _check_mapping(node: dict[Any, Any], path: str) -> None:
    """Only non-string keys can introduce collisions during conversion."""
    for key in node:
        if not isinstance(key, str):
            _check_kind_keys(node, path)
            break
    for key, child in node.items():
        if not _is_scalar(child):
            _check_nested_keys(child, f"{path}[{key!r}]")


def _check_nested_keys(node: object, path: str) -> None:
    """Walk dictionaries, sequences, and dataclasses looking for lost keys."""
    if isinstance(node, dict):
        _check_mapping(node, path)
        return
    if isinstance(node, (list, tuple)):
        for index, child in enumerate(node):
            if not _is_scalar(child):
                _check_nested_keys(child, f"{path}[{index}]")
        return
    if is_dataclass(node) and not isinstance(node, type):
        _check_dataclass(node, path)


def _check_dataclass(node: Any, path: str) -> None:
    """Check nested keys in dataclass members."""
    for field in fields(node):
        member = getattr(node, field.name)
        if not _is_scalar(member):
            segment = f"{path}.{field.name}" if path else field.name
            _check_nested_keys(member, segment)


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
        try:  # noqa: WPS229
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
