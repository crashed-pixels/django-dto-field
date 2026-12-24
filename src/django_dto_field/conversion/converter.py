"""Coordinate DTO adapters independently of Django and database storage."""

from collections.abc import Iterable
from dataclasses import is_dataclass
from math import isfinite
from typing import Any, Generic, TypeGuard

from django_dto_field.adapters.base import DTO, DTOAdapter
from django_dto_field.adapters.msgspec import MsgspecAdapter
from django_dto_field.exceptions.base import DTOValidationError


def _validate_container(child: object) -> None:
    """Descend into values of mappings and sequences."""
    if isinstance(child, dict):
        _validate_floats(child.values())
    elif isinstance(child, (list, tuple)):
        _validate_floats(child)


def _require_finite(number: float) -> None:
    if not isfinite(number):
        raise DTOValidationError("Float values must be finite (no NaN or infinity).")


def _validate_floats(members: Iterable[object]) -> None:
    """Reject floats that JSON encoders may silently replace with ``null``."""
    for child in members:
        kind = type(child)
        if kind is int or kind is str or kind is bool or child is None:
            continue
        if isinstance(child, float):
            _require_finite(child)
        else:
            _validate_container(child)


class DTOConverter(Generic[DTO]):
    """Enforce common DTO invariants and delegate schema-specific behavior.

    :param schema: Schema class understood by the selected adapter.
    :param adapter: Adapter class; defaults to
        :class:`~django_dto_field.adapters.msgspec.MsgspecAdapter`.

    Dumped mappings are loaded through the adapter before storage to validate
    existing and mutated DTO instances. Database encoding is handled separately.
    """

    def __init__(
        self,
        schema: type[Any],
        *,
        adapter: type[DTOAdapter[DTO]] | None = None,
    ) -> None:
        self.schema = schema
        adapter_class = MsgspecAdapter if adapter is None else adapter
        self._adapter: DTOAdapter[DTO] = adapter_class(schema)

    def is_instance(self, instance: object) -> TypeGuard[DTO]:
        """Recognize a DTO independently of its schema class."""
        return self._adapter.is_instance(instance)

    def to_data(self, instance: object) -> dict[str, Any]:
        """Validate members as well as the outer DTO type before storage."""
        if not self.is_instance(instance):
            raise DTOValidationError(
                "Expected a DTO instance recognized by the adapter."
            )
        payload = self._adapter.to_data(instance)
        self.from_data(payload)
        return payload

    def from_data(self, payload: object) -> DTO:
        """Require an object-shaped payload and delegate schema validation."""
        if not isinstance(payload, dict):
            if is_dataclass(payload) and not isinstance(payload, type):
                expected = getattr(self.schema, "__name__", str(self.schema))
                given = type(payload).__name__
                raise DTOValidationError(
                    f"Expected {expected} DTO, but {given} is given.",
                )
            raise DTOValidationError("DTO data must be a JSON object.")
        try:
            _validate_floats(payload.values())
        except RecursionError as error:
            raise DTOValidationError("DTO nesting limit exceeded.") from error
        return self._adapter.from_data(payload)
