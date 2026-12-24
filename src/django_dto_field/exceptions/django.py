"""Translate internal failures at the Django boundary, retaining their causes."""

from contextlib import ContextDecorator
from types import TracebackType

from django.core.exceptions import ValidationError

from django_dto_field.exceptions.base import DTOError


class DTOFieldError(ValidationError, DTOError):
    """Expose library failures as Django validation errors.

    Inherits both :class:`django.core.exceptions.ValidationError` and
    :class:`~django_dto_field.exceptions.base.DTOError`. Internal failures are
    translated by :func:`field_errors` with their original ``__cause__`` retained.
    """


class _FieldErrors(ContextDecorator):
    """Translate DTO errors without storing state between uses."""

    def __enter__(self) -> None:
        """Enter the stateless translation boundary."""

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if isinstance(exc, DTOError):
            raise DTOFieldError(str(exc), code="invalid_dto") from exc


_FIELD_ERRORS = _FieldErrors()


def field_errors() -> _FieldErrors:
    """Translate library failures while preserving their original cause."""
    return _FIELD_ERRORS
