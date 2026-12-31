"""Integrate DTO conversion with Django field lifecycle hooks."""

from collections.abc import Sequence
from types import MethodType
from typing import TYPE_CHECKING, Any, ClassVar, Generic, cast

from django import forms
from django.db import models
from django.db.backends.base.base import BaseDatabaseWrapper
from django.db.models.query_utils import DeferredAttribute

from django_dto_field.adapters.base import DTO, DTOAdapter
from django_dto_field.conversion.converter import DTOConverter
from django_dto_field.exceptions.django import DTOFieldError, field_errors
from django_dto_field.forms.json import DTOFormField
from django_dto_field.storage.json import JSONStorage

if TYPE_CHECKING:
    Field = models.Field[Any, Any]
else:
    Field = models.Field


def _is_standard_hook(hook: object, implementation: object, field: Field) -> bool:
    """Check the actual bound hook, including its owning field instance."""
    return (
        isinstance(hook, MethodType)
        and hook.__self__ is field
        and hook.__func__ is implementation
    )


class DTODeferredAttribute(DeferredAttribute):
    """Validate assigned DTO values while retaining Django's deferred loading."""

    def __set__(self, instance: models.Model, value: Any) -> None:  # noqa: WPS110
        field = cast("DTOFieldMixin[Any]", self.field)
        if (
            field.validate_on_assignment
            and value is not None
            and not hasattr(value, "resolve_expression")
        ):
            field.to_python(value)
        instance.__dict__[field.attname] = value

    # Django requires the descriptor deletion hook to restore deferred loading.
    def __delete__(self, instance: models.Model) -> None:  # noqa: WPS603
        """Discard a loaded value so Django reloads it on next access."""
        try:
            instance.__dict__.pop(self.field.attname)
        except KeyError:
            raise AttributeError(self.field.attname) from None


# Keep Django's field hooks together so their conversion order is visible.
class DTOFieldMixin(Field, Generic[DTO]):  # noqa: WPS214
    """Core logic for handling DTOs in Django fields.

    Combine this mixin with a native Django field to validate and convert DTOs.

    :param schema: Importable schema class; defaults to :class:`dict`.
    :param adapter: Importable class implementing
        :class:`~django_dto_field.adapters.base.DTOAdapter`.
    :param validate_on_assignment: Validate assigned DTO values; defaults to
        ``True``. Django field validators still require ``full_clean()``.
    :param args: Positional arguments forwarded to the native Django field.
    :param kwargs: Keyword arguments forwarded to the native Django field.

    Supported fields:

    * :class:`~django_dto_field.fields.binary.DTOBinaryField` for binary columns.
    * :class:`~django_dto_field.fields.json.DTOField` for native JSON columns.

    The schema and adapter classes are preserved in Django migrations.
    Without a schema, the field works with dictionaries. The default
    :class:`~django_dto_field.adapters.msgspec.MsgspecAdapter` supports
    dictionaries and dataclasses. A custom adapter may return a DTO whose
    class differs from the schema class.

    Assignment validates the schema by default and keeps the assigned value.
    Literal writes convert and validate the value, including any mutations
    made since assignment. Storage encodes the validated payload for the
    native field. Reloading from the database reconstructs the DTO.
    Calling ``full_clean()`` also runs Django field validators on the encoded
    storage value.

    Conversion and serialization errors are translated to
    :class:`~django_dto_field.exceptions.django.DTOFieldError` at the field
    boundary. See the project README for model and custom adapter examples.
    """

    empty_strings_allowed = False
    empty_values = models.Field.empty_values
    descriptor_class = DTODeferredAttribute
    storage: ClassVar[JSONStorage] = JSONStorage()

    def __init__(
        self,
        *args: Any,
        schema: type[Any] | None = None,
        adapter: type[DTOAdapter[DTO]] | None = None,
        validate_on_assignment: bool = True,
        **kwargs: Any,
    ) -> None:
        self.schema = dict if schema is None else schema
        self.adapter = adapter
        self.validate_on_assignment = validate_on_assignment
        with field_errors():
            self.converter: DTOConverter[DTO] = DTOConverter(
                self.schema, adapter=adapter
            )
        super().__init__(*args, **kwargs)

    def deconstruct(self) -> tuple[str, str, Sequence[Any], dict[str, Any]]:
        name, path, args, kwargs = super().deconstruct()
        if self.schema is not dict:
            kwargs["schema"] = self.schema
        if self.adapter is not None:
            kwargs["adapter"] = self.adapter
        if not self.validate_on_assignment:
            kwargs["validate_on_assignment"] = False
        return name, path, args, kwargs

    def to_python(self, value: Any) -> DTO | None:  # noqa: WPS110
        """Validate a DTO or reconstruct one from an accepted input.

        :param value: An existing DTO, mapping, encoded value, or ``None``.
        :raises ~django_dto_field.exceptions.django.DTOFieldError:
            If conversion or validation fails.
        """
        if value is None:
            return None
        with field_errors():
            if self.converter.is_instance(value):
                self.converter.to_data(value)
                return value
            return self._load_dto(value)

    def from_db_value(
        self,
        value: Any,  # noqa: WPS110
        expression: Any,
        connection: BaseDatabaseWrapper,
    ) -> DTO | None:
        return self.to_python(value)

    def get_prep_value(self, value: Any) -> Any:  # noqa: WPS110
        if hasattr(value, "resolve_expression"):
            return value
        return self._encode_for_storage(value)

    def clean(self, value: Any, model_instance: models.Model | None) -> DTO | None:  # noqa: WPS110
        """Convert the input and run Django field validation.

        Standard hooks share the validated payload. Overrides run through
        Django's normal hook sequence.

        :param value: The input to convert and validate.
        :param model_instance: Model instance passed to Django's field hooks.
        :raises ~django_dto_field.exceptions.django.DTOFieldError:
            If DTO conversion or encoding fails.
        """
        if (
            value is None
            or not _is_standard_hook(self.to_python, DTOFieldMixin.to_python, self)
            or not _is_standard_hook(self.validate, DTOFieldMixin.validate, self)
            or not _is_standard_hook(
                self.run_validators, DTOFieldMixin.run_validators, self
            )
        ):
            # Custom hooks can change the value between validation steps.
            return cast("DTO | None", super().clean(value, model_instance))

        with field_errors():
            converted, payload = self._convert_and_dump(value)
        self._validate_logical(converted, model_instance)
        with field_errors():
            prepared = self.storage.encode(payload)
        models.Field.run_validators(self, prepared)
        return converted

    def validate(self, value: Any, model_instance: models.Model | None) -> None:  # noqa: WPS110
        self._validate_logical(value, model_instance)
        self._encode_for_storage(value)

    def run_validators(self, value: Any) -> None:  # noqa: WPS110
        super().run_validators(self._encode_for_storage(value))

    def value_to_string(self, obj: models.Model) -> Any:  # noqa: WPS110
        """Serialize any accepted input without replacing the field value."""
        instance = self.value_from_object(obj)
        if instance is None:
            return None
        with field_errors():
            _, payload = self._convert_and_dump(instance)
            return payload

    def formfield(self, **kwargs: Any) -> forms.Field | None:
        return super().formfield(
            **{"form_class": DTOFormField, "converter": self.converter, **kwargs}
        )

    def _validate_logical(
        self,
        logical_value: Any,
        model_instance: models.Model | None,
    ) -> None:
        # Validate blank/null/choices on the logical value, not encoded '{}'.
        if logical_value is None and not self.null:
            raise DTOFieldError(self.error_messages["null"], code="null")
        if not self.blank and logical_value in self.empty_values:
            raise DTOFieldError(self.error_messages["blank"], code="blank")
        models.Field.validate(self, logical_value, model_instance)

    def _load_dto(self, raw: object) -> DTO:
        payload = raw if isinstance(raw, dict) else self.storage.decode(raw)
        return self.converter.from_data(payload)

    def _convert_and_dump(self, instance: object) -> tuple[DTO, dict[str, Any]]:
        converted = (
            instance
            if self.converter.is_instance(instance)
            else self._load_dto(instance)
        )
        # to_data validates the dump, including changes since assignment.
        return converted, self.converter.to_data(converted)

    def _encode_for_storage(self, instance: object) -> object:
        """Validate and encode input for the native Django field."""
        if not _is_standard_hook(self.to_python, DTOFieldMixin.to_python, self):
            converted = self.to_python(instance)
            if converted is None:
                return None
            with field_errors():
                return self.storage.encode(self.converter.to_data(converted))
        if instance is None:
            return None
        with field_errors():
            _, payload = self._convert_and_dump(instance)
            return self.storage.encode(payload)
