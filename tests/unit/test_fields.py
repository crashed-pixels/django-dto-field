from dataclasses import dataclass
from importlib import import_module

import pytest
from django.core.exceptions import ValidationError
from django.db import connection, models

from django_dto_field.exceptions.base import DTOError
from django_dto_field.exceptions.django import DTOFieldError, field_errors
from django_dto_field.fields.binary import DTOBinaryField
from django_dto_field.fields.json import DTOField


@dataclass
class User:
    identifier: int


FIELDS = [DTOBinaryField, DTOField]


def test_reusable_error_boundary_preserves_unrelated_exceptions():
    boundary = field_errors()
    with boundary:
        pass
    with pytest.raises(ValueError, match="other"), boundary:
        raise ValueError("other")


def test_json_field_uses_new_public_name_in_migrations():
    _, path, _, _ = DTOField(schema=User).deconstruct()
    assert path == "django_dto_field.fields.json.DTOField"


def test_character_field_module_is_no_longer_available():
    with pytest.raises(ModuleNotFoundError):
        import_module("django_dto_field.fields.char")


@pytest.mark.parametrize(
    "field_class, parent",
    [
        (DTOBinaryField, models.BinaryField),
        (DTOField, models.JSONField),
    ],
)
def test_native_field_inheritance(field_class, parent):
    field = field_class(max_length=100)
    assert isinstance(field, parent)
    assert field.get_internal_type() == parent.__name__


@pytest.mark.parametrize("field_class", FIELDS)
@pytest.mark.parametrize("schema", [dict, User])
def test_deconstruction_round_trip(field_class, schema):
    field = field_class(schema=schema, null=True, blank=True, max_length=200)
    name, path, args, kwargs = field.deconstruct()
    module, class_name = path.rsplit(".", 1)
    restored = getattr(import_module(module), class_name)(*args, **kwargs)
    assert type(restored) is field_class
    assert restored.schema is schema
    assert restored.null and restored.blank and restored.max_length == 200
    assert name is None


@pytest.mark.parametrize("field_class", FIELDS)
def test_assignment_validation_can_be_disabled_and_deconstructed(field_class):
    field = field_class(schema=User, validate_on_assignment=False)
    _, _, _, kwargs = field.deconstruct()
    assert kwargs["validate_on_assignment"] is False
    assert field_class(**kwargs).validate_on_assignment is False


@pytest.mark.parametrize("field_class", FIELDS)
def test_assignment_validation_is_enabled_by_default(field_class):
    field = field_class(schema=User)
    _, _, _, kwargs = field.deconstruct()
    assert field.validate_on_assignment is True
    assert "validate_on_assignment" not in kwargs


@pytest.mark.parametrize("field_class", FIELDS)
def test_null_and_default_schema(field_class):
    field = field_class(null=True, blank=True)
    assert field.schema is dict
    assert field.to_python(None) is None
    assert field.from_db_value(None, None, connection) is None
    assert field.get_db_prep_save(None, connection) is None
    assert field.clean(None, None) is None


@pytest.mark.parametrize("field_class", FIELDS)
def test_valid_dto_conversion_and_clean(field_class):
    field = field_class(schema=User, max_length=200)
    user = User(1)
    assert field.to_python(user) is user
    assert field.to_python({"identifier": 1}) == user
    assert field.clean(user, None) is user


@pytest.mark.parametrize("field_class", FIELDS)
@pytest.mark.parametrize("invalid", [User("wrong"), {}, object(), [], User])
def test_conversion_rejects_invalid_dto_members_and_shapes(field_class, invalid):
    field = field_class(schema=User)
    with pytest.raises(DTOFieldError) as error:
        field.to_python(invalid)
    assert isinstance(error.value, ValidationError)
    assert isinstance(error.value, DTOError)
    assert isinstance(error.value.__cause__, DTOError)


@pytest.mark.parametrize("field_class", FIELDS)
@pytest.mark.parametrize("value, code", [(None, "null"), ({}, "blank")])
def test_django_null_and_blank_validation(field_class, value, code):
    field = field_class(max_length=200)
    with pytest.raises(ValidationError) as error:
        field.clean(value, None)
    assert error.value.code == code


@pytest.mark.parametrize("encoded", [b'{"identifier":1}', '{"identifier":1}'])
def test_binary_encoded_values_are_decoded(encoded):
    field = DTOBinaryField(schema=User)
    assert field.to_python(encoded) == User(1)


@pytest.mark.parametrize("field_class", FIELDS)
def test_write_respects_overridden_to_python(field_class):
    class CustomField(field_class):
        def to_python(self, value):
            if value == User(-1):
                raise ValidationError("Negative identifier")
            return super().to_python(value)

    field = CustomField(schema=User, null=True)
    with pytest.raises(ValidationError, match="Negative identifier"):
        field.get_db_prep_save(User(-1), connection)
    assert field.get_db_prep_save(None, connection) is None
    assert field.get_db_prep_save(User(1), connection) is not None


def test_clean_preserves_custom_validation_hooks():
    class CustomField(DTOField):
        def validate(self, value, model_instance):
            super().validate(value, model_instance)
            value.identifier += 1

    validated = []
    field = CustomField(schema=User, validators=[validated.append])
    assert field.clean(User(1), None) == User(2)
    assert validated == [{"identifier": 2}]


def test_binary_malformed_json_is_rejected():
    field = DTOBinaryField(schema=User)
    with pytest.raises(ValidationError):
        field.to_python("not json")


@pytest.mark.parametrize("field_class", FIELDS)
def test_unsupported_schema_raises_django_error(field_class):
    with pytest.raises(DTOFieldError):
        field_class(schema=str)


def test_binary_expressions_are_not_serialized():
    expression = models.F("payload")
    assert DTOBinaryField().get_prep_value(expression) is expression


def test_binary_storage_encoding_errors_are_django_errors():
    with pytest.raises(DTOFieldError):
        DTOBinaryField().get_prep_value({"invalid_unicode": "\ud800"})


@pytest.mark.parametrize("field_class", FIELDS)
def test_null_value_to_string(field_class):
    field = field_class(null=True)
    field.set_attributes_from_name("payload")
    instance = models.Model.__new__(models.Model)
    instance.payload = None
    assert field.value_to_string(instance) is None


@dataclass
class OtherUser:
    identifier: int


def test_mismatched_dataclass_raises_descriptive_error():
    field = DTOField(schema=User)
    with pytest.raises(DTOFieldError) as exc_info:
        field.to_python(OtherUser(identifier=1))
    assert exc_info.value.messages == ["Expected User DTO, but OtherUser is given."]


@pytest.mark.parametrize("field_class", FIELDS)
@pytest.mark.parametrize("operation", ["clean", "write"])
def test_instance_to_python_override(field_class, operation, monkeypatch):
    field = field_class(schema=User)
    original = field.to_python

    def to_python(value):
        if value == User(-1):
            raise ValidationError("Negative identifier")
        return original(value)

    monkeypatch.setattr(field, "to_python", to_python)
    with pytest.raises(ValidationError, match="Negative identifier"):
        if operation == "clean":
            field.clean(User(-1), None)
        else:
            field.get_db_prep_save(User(-1), connection)


@pytest.mark.parametrize("field_class", FIELDS)
@pytest.mark.parametrize("hook", ["validate", "run_validators"])
def test_instance_clean_validation_override(field_class, hook, monkeypatch):
    field = field_class(schema=User)

    def reject(*args):
        raise ValidationError("Custom validation")

    monkeypatch.setattr(field, hook, reject)
    with pytest.raises(ValidationError, match="Custom validation"):
        field.clean(User(1), None)


@pytest.mark.parametrize("field_class", FIELDS)
def test_instance_validation_mutation_is_seen_by_validators(field_class, monkeypatch):
    validated = []
    field = field_class(schema=User, validators=[validated.append])
    original = field.validate

    def validate(value, model_instance):
        original(value, model_instance)
        value.identifier += 1

    monkeypatch.setattr(field, "validate", validate)
    assert field.clean(User(1), None) == User(2)
    assert validated == [field.storage.encode({"identifier": 2})]


@pytest.mark.parametrize("field_class", FIELDS)
def test_clean_respects_subclass_run_validators(field_class):
    class CustomField(field_class):
        def run_validators(self, value):
            raise ValidationError("Custom validation")

    with pytest.raises(ValidationError, match="Custom validation"):
        CustomField(schema=User).clean(User(1), None)


@pytest.mark.parametrize("field_class", FIELDS)
@pytest.mark.parametrize("operation", ["clean", "write"])
def test_hook_bound_to_another_instance_is_not_standard(
    field_class, operation, monkeypatch
):
    field = field_class(schema=User)
    other = field_class(schema=OtherUser)
    monkeypatch.setattr(field, "to_python", other.to_python)

    with pytest.raises(ValidationError):
        if operation == "clean":
            field.clean(User(1), None)
        else:
            field.get_db_prep_save(User(1), connection)


@pytest.mark.parametrize("field_class", FIELDS)
@pytest.mark.parametrize("operation", ["clean", "write"])
def test_default_hooks_share_one_dump(field_class, operation, monkeypatch):
    field = field_class(schema=User)
    dumps = []
    original = field.converter.to_data

    def to_data(value):
        dumps.append(value)
        return original(value)

    monkeypatch.setattr(field.converter, "to_data", to_data)
    user = User(1)
    if operation == "clean":
        assert field.clean(user, None) is user
    else:
        assert field.get_db_prep_save(user, connection) is not None
    assert dumps == [user]


@pytest.mark.parametrize("field_class", FIELDS)
@pytest.mark.parametrize("operation", ["to_python", "clean", "get_db_prep_save"])
def test_deeply_nested_mapping_field_operations(field_class, operation):
    payload = {"leaf": 0}
    for _ in range(600):
        payload = {"nested": payload}

    field = field_class()
    if operation == "get_db_prep_save":
        prepared = field.get_db_prep_save(payload, connection)
        result = field.from_db_value(prepared, None, connection)
    elif operation == "clean":
        result = field.clean(payload, None)
    else:
        result = field.to_python(payload)
    for _ in range(600):
        result = result["nested"]
    assert result == {"leaf": 0}
