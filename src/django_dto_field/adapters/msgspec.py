"""Validate dictionaries and nested dataclasses with :mod:`msgspec`."""

from collections.abc import Iterable
from dataclasses import fields, is_dataclass
from math import isfinite
from typing import Any, Generic, Literal, TypeGuard, cast

import msgspec

from django_dto_field.adapters.base import DTO
from django_dto_field.adapters.paths import Path, format_path
from django_dto_field.exceptions.base import (
    DTOValidationError,
    SchemaError,
    SerializationError,
)

_SCALAR_TYPES = (str, int, bool, float, type(None))
_MemberPairs = Iterable[tuple[object, object]]
_SegmentKind = Literal["key", "member"]
_KEY_SEGMENT: Literal["key"] = "key"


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
    return type(node) in _SCALAR_TYPES  # noqa: WPS516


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
    """Reuse field names only for the duration of one DTO dump."""

    def __init__(self) -> None:
        self._names: dict[int, tuple[str, ...]] = {}

    def check(self, node: object, path: Path = ()) -> None:
        # Recurse from this frame only, preserving one frame per container.
        pairs, segment = self._members(node, path)
        for key, child in pairs:
            if not _is_scalar(child):
                self.check(child, (*path, (segment, key)))

    def _members(self, node: object, path: Path) -> tuple[_MemberPairs, _SegmentKind]:
        if isinstance(node, dict):
            if _mapping_needs_nested_checks(node, path):
                return node.items(), _KEY_SEGMENT
        elif isinstance(node, (list, tuple)):
            return enumerate(node), _KEY_SEGMENT
        elif is_dataclass(node) and not isinstance(node, type):
            return self._dataclass(node), "member"
        return (), _KEY_SEGMENT

    def _dataclass(self, node: Any) -> Iterable[tuple[str, object]]:
        identity = id(type(node))
        names = self._names.get(identity)
        if names is None:
            names = tuple(field.name for field in fields(node))
            self._names[identity] = names
        for name in names:
            yield name, getattr(node, name)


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
        # Both traversal and serialization can fail on unsupported input.
        try:  # noqa: WPS229
            _KeyCollisionCheck().check(instance)
            return cast(dict[str, Any], msgspec.to_builtins(instance, str_keys=True))
        except (TypeError, ValueError, RecursionError) as error:
            raise SerializationError(str(error)) from error

    def from_data(self, payload: dict[str, Any]) -> DTO:
        """Reconstruct nested dataclasses, strictly validating annotations."""
        try:
            return msgspec.convert(payload, type=self.schema, strict=True)
        except (TypeError, ValueError) as error:
            raise DTOValidationError(str(error)) from error
