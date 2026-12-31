"""Validate dictionaries and nested dataclasses with :mod:`msgspec`."""

from collections.abc import Iterable
from dataclasses import fields, is_dataclass
from functools import cached_property
from math import isfinite
from typing import Any, Generic, TypeGuard, cast

import msgspec

from django_dto_field.adapters.base import DTO
from django_dto_field.adapters.paths import Path, format_path
from django_dto_field.adapters.schema import SchemaCheck
from django_dto_field.exceptions.base import (
    DTOValidationError,
    SchemaError,
    SerializationError,
)

_OTHER_SCALAR_TYPES = (bool, float, type(None))


def _string_key(key: object, path: Path) -> str:
    """Reject non-finite floats before msgspec turns a mapping key into text."""
    if isinstance(key, float) and not isfinite(key):
        location = format_path(path) or "the DTO"
        raise SerializationError(f"Float keys in {location} must be finite.")
    converted = msgspec.to_builtins({key: None}, str_keys=True)
    return cast(str, next(iter(converted)))


# Keep the original key, normalized key, and location explicit for diagnostics.
def _reject_normalized_key_collisions(  # noqa: WPS210
    mapping: dict[Any, Any], path: Path
) -> None:
    """Reject mappings whose distinct keys share one string representation."""
    original_keys: dict[str, object] = {
        key: key for key in mapping if isinstance(key, str)
    }
    for key in mapping:
        if isinstance(key, str):
            continue
        normalized_key = _string_key(key, path)
        if normalized_key in original_keys:
            # The original key is needed for the error, including its type.
            original_key = original_keys[normalized_key]  # noqa: WPS529
            location = format_path(path) or "the DTO"
            message = (
                f"Key {key!r} in {location} collides with {original_key!r} after "
                "string conversion."
            )
            raise SerializationError(message)
        original_keys[normalized_key] = key


def _is_scalar(node: object) -> bool:
    """Recognize built-in scalar leaves."""
    # Exact types preserve traversal for subclasses that can be dataclasses.
    kind = type(node)
    return kind is str or kind is int or kind in _OTHER_SCALAR_TYPES


def _mapping_needs_nested_checks(node: dict[Any, Any], path: Path) -> bool:
    """Check parent keys first and skip a second pass over flat JSON objects."""
    nested = False
    for key, child in node.items():
        if not isinstance(key, str):
            _reject_normalized_key_collisions(node, path)
            return True
        if not _is_scalar(child):
            nested = True
    return nested


class _KeyCollisionCheck:
    """Recognize previously inspected dataclasses for one DTO dump."""

    def __init__(self) -> None:
        self._names: dict[int, tuple[str, ...]] = {}

    def check(self, node: object, path: Path = ()) -> None:
        identity = id(type(node))
        names = self._names.get(identity)
        if names is not None:
            self._dataclass(node, names, path)
            return
        if isinstance(node, dict):
            if _mapping_needs_nested_checks(node, path):
                self._children(node.items(), path)
        elif isinstance(node, (list, tuple)):
            self._children(enumerate(node), path)
        elif is_dataclass(node) and not isinstance(node, type):
            names = tuple(field.name for field in fields(node))
            self._names[identity] = names
            self._dataclass(node, names, path)

    def _children(self, pairs: Iterable[tuple[object, object]], path: Path) -> None:
        for key, child in pairs:
            if not _is_scalar(child):
                self.check(child, (*path, ("key", key)))

    def _dataclass(self, node: object, names: tuple[str, ...], path: Path) -> None:
        for name in names:
            member = getattr(node, name)
            if not _is_scalar(member):
                self.check(member, (*path, ("member", name)))


class MsgspecAdapter(Generic[DTO]):
    """Adapt dictionaries and dataclasses using strict msgspec conversion.

    :param schema: :class:`dict` or an importable dataclass class.
    :raises ~django_dto_field.exceptions.base.SchemaError: If unsupported.

    Dataclass annotations are validated when loading mappings. Dumped values are
    JSON-compatible, including nested dataclasses and supported temporal values.
    Only mappings annotated with integer keys restore canonical decimal strings
    as integers. Other key annotations use strict :mod:`msgspec` conversion.
    """

    _reject_unknown = False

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
        # Both traversal and serialization can fail on unsupported input.
        try:  # noqa: WPS229
            _KeyCollisionCheck().check(instance)
            return cast(dict[str, Any], msgspec.to_builtins(instance, str_keys=True))
        except (TypeError, ValueError, RecursionError) as error:
            raise SerializationError(str(error)) from error

    def from_data(self, payload: dict[str, Any]) -> DTO:
        """Reconstruct nested dataclasses, strictly validating annotations."""
        try:
            return msgspec.convert(
                self._prepare(payload), type=self.schema, strict=True
            )
        except RecursionError as error:
            raise DTOValidationError("DTO nesting limit exceeded.") from error
        except (TypeError, ValueError, msgspec.ValidationError) as error:
            raise DTOValidationError(str(error)) from error

    def _prepare(self, payload: dict[str, Any]) -> object:
        if self.schema is dict or not self._checker.required:
            return payload
        return self._checker.prepare(payload)

    @cached_property
    def _checker(self) -> SchemaCheck:
        """Resolve forward references on first use."""
        return SchemaCheck(
            msgspec.inspect.type_info(self.schema), reject_unknown=self._reject_unknown
        )
