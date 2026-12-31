"""Exercise fixture commands, historical models, and schema evolution."""

import json
from io import StringIO

import pytest
from django.core import serializers
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.core.serializers.base import DeserializationError
from django.db.migrations.state import ModelState, ProjectState
from django.db.migrations.writer import MigrationWriter

from dict_field.adapters import MappingAdapter, Message, MessageSchema
from dict_field.models import (
    Address,
    CustomModel,
    DataclassModel,
    DictModel,
    MappingModel,
    NullableModel,
    OptOutModel,
    Order,
    UserDTO,
)
from dict_field.schemas import NumericPreferences, Preferences, RequiredPreferences
from django_dto_field.exceptions.django import DTOFieldError

pytestmark = pytest.mark.django_db


def test_rich_fixture_restores_deleted_order(order):
    primary_key = order.pk
    expected = order.snapshot
    fixture = serializers.serialize("json", [order])
    order.delete()
    for restored in serializers.deserialize("json", fixture):
        restored.save()
    loaded = Order.objects.get(pk=primary_key)
    assert loaded.snapshot == loaded.binary == expected


@pytest.mark.parametrize("model", (DictModel, DataclassModel, MappingModel))
def test_dumpdata_loaddata_restores_deleted_rows(model, tmp_path):
    if model is DataclassModel:
        payload = UserDTO(1, Address("London"))
    elif model is MappingModel:
        payload = {"identifier": 7}
    else:
        payload = {"tags": ["Привет", None]}
    instance = model.objects.create(**dict.fromkeys(("binary", "json"), payload))
    primary_key = instance.pk
    output = StringIO()
    call_command("dumpdata", model._meta.label, stdout=output)
    fixture = tmp_path / "records.json"
    fixture.write_text(output.getvalue(), encoding="utf-8")
    instance.delete()
    call_command("loaddata", str(fixture), verbosity=0)
    restored = model.objects.get(pk=primary_key)
    assert restored.binary == restored.json == payload


@pytest.mark.parametrize(
    ("model", "payload", "dto"),
    (
        (
            DataclassModel,
            {"identifier": 1, "address": {"city": "London"}},
            UserDTO(1, Address("London")),
        ),
        (CustomModel, {"identifier": 7}, Message(7)),
        (NullableModel, None, None),
    ),
)
def test_json_fixture_serializes_mapping_without_reload(
    model, payload, dto, django_assert_num_queries
):
    instance = model(**dict.fromkeys(("binary", "json"), payload))

    def serialize_fields():
        with django_assert_num_queries(0):
            fixture = serializers.serialize("json", [instance])
        return fixture, json.loads(fixture)[0]["fields"]

    _, before_save = serialize_fields()
    assert before_save == dict.fromkeys(("binary", "json"), payload)
    instance.save()
    fixture, after_save = serialize_fields()
    assert after_save == before_save
    assert instance.binary is payload and instance.json is payload

    restored = next(serializers.deserialize("json", fixture)).object
    assert restored.binary == restored.json == dto
    instance.full_clean()
    _, after_clean = serialize_fields()
    assert after_clean == before_save
    instance.refresh_from_db()
    _, after_reload = serialize_fields()
    assert after_reload == before_save


@pytest.mark.parametrize("representation", (str, bytes, bytearray, memoryview))
@pytest.mark.parametrize(
    ("model", "payload", "dto"),
    (
        (DictModel, {"tags": ["Привет", None]}, {"tags": ["Привет", None]}),
        (
            DataclassModel,
            {"identifier": 1, "address": {"city": "London"}},
            UserDTO(1, Address("London")),
        ),
        (CustomModel, {"identifier": 7}, Message(7)),
    ),
)
def test_encoded_binary_fixture(
    model, payload, dto, representation, django_assert_num_queries
):
    text = json.dumps(payload, ensure_ascii=False)
    encoded = text if representation is str else representation(text.encode())
    instance = model(binary=encoded, json=payload)

    def check_fixture():
        original = instance.binary
        with django_assert_num_queries(0):
            fixture = serializers.serialize("json", [instance])
        assert instance.binary is original
        assert json.loads(fixture)[0]["fields"]["binary"] == payload
        return fixture

    check_fixture()
    instance.save()
    assert instance.binary is encoded
    fixture = check_fixture()
    restored = next(serializers.deserialize("json", fixture)).object
    assert restored.binary == dto
    instance.full_clean()
    check_fixture()
    instance.refresh_from_db()
    check_fixture()


@pytest.mark.parametrize("encoded", (b"invalid", b'{"identifier":"bad"}'))
def test_invalid_encoded_binary_fixture(encoded):
    instance = OptOutModel(binary=encoded)
    with pytest.raises(DTOFieldError) as error:
        serializers.serialize("json", [instance])
    assert error.value.code == "invalid_dto"
    assert instance.binary is encoded


def test_invalid_fixture_rolls_back_preceding_valid_record(tmp_path):
    payload = UserDTO(1, Address("London"))
    instances = [
        DataclassModel.objects.create(**dict.fromkeys(("binary", "json"), payload))
        for _ in range(2)
    ]
    records = json.loads(serializers.serialize("json", instances))
    records[1]["fields"]["json"]["identifier"] = "bad"
    DataclassModel.objects.all().delete()
    fixture = tmp_path / "invalid.json"
    fixture.write_text(json.dumps(records), encoding="utf-8")
    with pytest.raises(DeserializationError):
        call_command("loaddata", str(fixture), verbosity=0)
    assert not DataclassModel.objects.exists()


@pytest.mark.parametrize("model", (MappingModel, OptOutModel))
def test_migration_serialization_renders_historical_field_behavior(model):
    state = ProjectState()
    model_state = ModelState.from_model(model)
    for name in ("binary", "json"):
        source, imports = MigrationWriter.serialize(model_state.fields[name])
        namespace = {}
        exec("\n".join(sorted(imports)), namespace)
        model_state.fields[name] = eval(source, namespace)
    state.add_model(model_state)
    historical = state.apps.get_model("dict_field", model.__name__)
    assert historical.check() == []
    field = historical._meta.get_field("json")
    if model is MappingModel:
        assert field.schema is MessageSchema
        assert field.adapter is MappingAdapter
        instance = historical.objects.create(
            binary={"identifier": 1}, json={"identifier": 1}
        )
        with pytest.raises(ValidationError):
            instance.json = {"identifier": -1}
        instance.refresh_from_db()
        assert instance.json == {"identifier": 1}
    else:
        assert field.validate_on_assignment is False
        instance = historical(json={"identifier": "bad"})
        assert instance.json == {"identifier": "bad"}
        with pytest.raises(ValidationError):
            field.to_python(instance.json)


@pytest.mark.parametrize("field_name", ("binary", "json"))
def test_old_payload_loads_new_member_default(field_name):
    original = DictModel.objects.create(**{field_name: {"theme": "dark"}})
    state = ProjectState()
    model_state = ModelState.from_model(DictModel)
    field_class = type(model_state.fields[field_name])
    model_state.fields[field_name] = field_class(schema=Preferences, max_length=1000)
    state.add_model(model_state)
    historical = state.apps.get_model("dict_field", "DictModel")
    instance = historical.objects.get(pk=original.pk)
    assert getattr(instance, field_name) == Preferences("dark", notifications=True)
    getattr(instance, field_name).notifications = False
    instance.save(update_fields=[field_name])
    original.refresh_from_db()
    assert getattr(original, field_name) == {"theme": "dark", "notifications": False}


@pytest.mark.parametrize("schema", (RequiredPreferences, NumericPreferences))
@pytest.mark.parametrize("field_name", ("binary", "json"))
def test_incompatible_schema_change_rejects_existing_payload(schema, field_name):
    original = DictModel.objects.create(**{field_name: {"theme": "dark"}})
    state = ProjectState()
    model_state = ModelState.from_model(DictModel)
    field_class = type(model_state.fields[field_name])
    model_state.fields[field_name] = field_class(schema=schema, max_length=1000)
    state.add_model(model_state)
    historical = state.apps.get_model("dict_field", "DictModel")
    with pytest.raises(ValidationError):
        historical.objects.get(pk=original.pk)
    original.refresh_from_db()
    assert getattr(original, field_name) == {"theme": "dark"}
