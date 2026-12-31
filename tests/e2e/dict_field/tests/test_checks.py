"""Check migration references without constructing DTOs or invoking defaults."""

import pytest
from django.db import models
from django.db.migrations.writer import MigrationWriter
from django.test.utils import isolate_apps

from dict_field.adapters import MessageAdapter, MessageSchema
from dict_field.models import DictModel
from django_dto_field.fields.binary import DTOBinaryField
from django_dto_field.fields.json import DTOField


class Nested:
    class Schema(MessageSchema):
        def __init__(self):
            raise AssertionError("Checks must not construct a DTO")

    class Adapter(MessageAdapter):
        pass


@pytest.mark.parametrize("field_type", [DTOField, DTOBinaryField])
@isolate_apps("dict_field")
def test_model_checks_report_local_classes_alongside_native_errors(field_type):
    class LocalSchema(MessageSchema):
        pass

    class LocalAdapter(MessageAdapter):
        pass

    class Invalid(models.Model):
        payload_ = field_type(schema=LocalSchema, adapter=LocalAdapter)

        class Meta:
            app_label = "dict_field"

    field = Invalid._meta.get_field("payload_")
    errors = {error.id: error for error in Invalid.check() if error.obj is field}
    assert "fields.E001" in errors
    for code, option in (
        ("django_dto_field.E001", "schema"),
        ("django_dto_field.E002", "adapter"),
    ):
        assert option in errors[code].msg
        assert "importable module" in errors[code].hint


def test_checks_accept_default_dictionary_fields():
    assert DictModel.check() == []


@pytest.mark.parametrize("field_type", [DTOField, DTOBinaryField])
def test_checks_accept_nested_classes_and_migration_round_trips(field_type):
    field = field_type(schema=Nested.Schema, adapter=Nested.Adapter)
    assert field.check() == []
    source, imports = MigrationWriter.serialize(field)
    namespace = {}
    exec("\n".join(sorted(imports)), namespace)
    restored = eval(source, namespace)
    assert restored.schema is Nested.Schema
    assert restored.adapter is Nested.Adapter
    assert restored.check() == []


@pytest.mark.parametrize("module", ["__main__", "missing_dto_module"])
def test_checks_reject_unavailable_adapter_module(monkeypatch, module):
    monkeypatch.setattr(Nested.Adapter, "__module__", module)
    field = DTOBinaryField(schema=Nested.Schema, adapter=Nested.Adapter)
    assert [error.id for error in field.check()] == ["django_dto_field.E002"]


def test_checks_reject_rebound_class_without_calling_default(monkeypatch):
    def unexpected_default():
        raise AssertionError("The default must not be evaluated")

    field = DTOField(
        schema=Nested.Schema, adapter=Nested.Adapter, default=unexpected_default
    )
    monkeypatch.setattr(Nested, "Schema", MessageSchema)
    assert [error.id for error in field.check()] == ["django_dto_field.E001"]
