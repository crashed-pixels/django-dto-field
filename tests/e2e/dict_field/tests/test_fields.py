import json

import django
import pytest
from django import forms
from django.apps import apps
from django.core import serializers
from django.core.exceptions import ValidationError
from django.db import connection, models
from django.db.migrations.loader import MigrationLoader

from dict_field.adapters import Message
from dict_field.models import (
    Address,
    CustomModel,
    DataclassModel,
    DictModel,
    NullableModel,
    OptOutModel,
    UserDTO,
)
from django_dto_field.forms.json import DTOFormField

pytestmark = pytest.mark.django_db
FIELD_NAMES = ("binary", "json")
DTO_CASES = (
    (DictModel, {"nested": [1, None, True, "Привет"]}),
    (DataclassModel, UserDTO(1, Address("London"))),
    (CustomModel, Message(1)),
)


def test_test_app_tables_follow_models_without_migrations():
    loader = MigrationLoader(connection)
    assert "dict_field" in loader.unmigrated_apps
    model_tables = {
        model._meta.db_table for model in apps.get_app_config("dict_field").get_models()
    }
    assert model_tables <= set(connection.introspection.table_names())


@pytest.mark.parametrize("model, payload", DTO_CASES)
def test_create_read_and_full_clean(model, payload):
    instance = model(**dict.fromkeys(FIELD_NAMES, payload))
    instance.full_clean()
    instance.save()
    instance.refresh_from_db()
    for field_name in FIELD_NAMES:
        assert getattr(instance, field_name) == payload
        assert (
            model.objects.values_list(field_name, flat=True).get(pk=instance.pk)
            == payload
        )
        assert (
            getattr(model.objects.defer(field_name).get(pk=instance.pk), field_name)
            == payload
        )


@pytest.mark.parametrize("model, payload", DTO_CASES)
@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_orm_filters_handle_dto_values(model, payload, field_name):
    instance = model.objects.create(**dict.fromkeys(FIELD_NAMES, payload))
    assert model.objects.filter(**{field_name: payload}).get() == instance
    membership = model.objects.filter(**{f"{field_name}__in": [payload]})
    if (
        field_name == "json"
        and connection.vendor == "mysql"
        and django.VERSION[:2] < (6, 1)
    ):
        pytest.xfail("Django <6.1 MySQL JSONField __in compares JSON against text")
    assert membership.get() == instance


def test_native_database_representations():
    instance = DictModel.objects.create(**dict.fromkeys(FIELD_NAMES, {"a": 1}))
    columns = ", ".join(connection.ops.quote_name(name) for name in FIELD_NAMES)
    table = connection.ops.quote_name(DictModel._meta.db_table)
    primary_key = connection.ops.quote_name("id")
    with connection.cursor() as cursor:
        cursor.execute(
            f"SELECT {columns} FROM {table} WHERE {primary_key} = %s",
            [instance.pk],
        )
        binary, json_value = cursor.fetchone()
    if hasattr(binary, "read"):
        binary = binary.read()
    if hasattr(json_value, "read"):
        json_value = json_value.read()
    assert bytes(binary) == b'{"a":1}'
    assert (json.loads(json_value) if isinstance(json_value, str) else json_value) == {
        "a": 1
    }


@pytest.mark.parametrize(
    "model, payload, changed",
    [
        (DictModel, {"a": 1}, {"a": 2}),
        (DataclassModel, UserDTO(1, Address("London")), UserDTO(2, Address("Paris"))),
        (CustomModel, Message(1), Message(2)),
    ],
)
def test_bulk_and_expression_writes(model, payload, changed):
    instances = model.objects.bulk_create(
        [model(pk=pk, **dict.fromkeys(FIELD_NAMES, payload)) for pk in (1, 2)]
    )
    for instance in instances:
        for field_name in FIELD_NAMES:
            setattr(instance, field_name, changed)
    model.objects.bulk_update(instances, FIELD_NAMES)
    for field_name in FIELD_NAMES:
        assert list(model.objects.values_list(field_name, flat=True)) == [
            changed,
            changed,
        ]
        model.objects.update(**{field_name: payload})
        model.objects.update(**{field_name: models.F(field_name)})
        assert list(model.objects.values_list(field_name, flat=True)) == [
            payload,
            payload,
        ]
        model.objects.update(
            **{
                field_name: models.Value(
                    changed, output_field=model._meta.get_field(field_name)
                )
            }
        )
        assert list(model.objects.values_list(field_name, flat=True)) == [
            changed,
            changed,
        ]


def test_nulls_defaults_and_mutation():
    nullable = NullableModel.objects.create()
    nullable.refresh_from_db()
    nullable.full_clean()
    for field_name in FIELD_NAMES:
        assert getattr(nullable, field_name) is None
        assert NullableModel.objects.filter(**{f"{field_name}__isnull": True}).exists()
    first, second = DictModel.objects.create(), DictModel.objects.create()
    first.binary["changed"] = True
    first.save(update_fields=["binary"])
    first.refresh_from_db()
    second.refresh_from_db()
    assert first.binary == {"changed": True}
    assert second.binary == second.json == first.json == {}


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_invalid_writes_raise_django_validation_error(field_name):
    instance = DataclassModel.objects.create(
        **dict.fromkeys(FIELD_NAMES, UserDTO(1, Address("London")))
    )
    with pytest.raises(ValidationError):
        setattr(instance, field_name, UserDTO("bad", Address("London")))
    assert getattr(instance, field_name) == UserDTO(1, Address("London"))
    with pytest.raises(ValidationError):
        DataclassModel.objects.filter(pk=instance.pk).update(
            **{field_name: {"identifier": "bad"}}
        )


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_constructor_rejects_invalid_dto(field_name):
    with pytest.raises(ValidationError):
        DataclassModel(**{field_name: {"identifier": "bad"}})


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_assignment_preserves_valid_dictionary(field_name):
    instance = DataclassModel()
    payload = {"identifier": 1, "address": {"city": "London"}}
    setattr(instance, field_name, payload)
    assert getattr(instance, field_name) is payload


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_assignment_accepts_null_and_expressions(field_name):
    instance = NullableModel()
    setattr(instance, field_name, None)
    assert getattr(instance, field_name) is None
    expression = models.F(field_name)
    setattr(instance, field_name, expression)
    assert getattr(instance, field_name) is expression


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_deferred_field_loads_with_assignment_validation(field_name):
    instance = DataclassModel.objects.create(
        **dict.fromkeys(FIELD_NAMES, UserDTO(1, Address("London")))
    )
    deferred = DataclassModel.objects.defer(field_name).get(pk=instance.pk)
    assert getattr(deferred, field_name) == UserDTO(1, Address("London"))


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_opt_out_defers_validation_until_save(field_name):
    instance = OptOutModel(**{field_name: UserDTO("bad", Address("London"))})
    assert getattr(instance, field_name) == UserDTO("bad", Address("London"))
    with pytest.raises(ValidationError):
        instance.save()


def test_json_key_lookups_return_native_values():
    instance = DictModel.objects.create(
        json={
            "number": 1,
            "name": "Ada",
            "nested": {"ok": True},
            "list": [1, 2],
            "null": None,
        }
    )
    assert DictModel.objects.filter(json__number=1).get() == instance
    assert DictModel.objects.filter(json__nested__ok=True).get() == instance
    string_lookup = DictModel.objects.filter(json__name="Ada")
    assert string_lookup.get() == instance
    assert (
        DictModel.objects.filter(
            json__number=1, json__name="Ada", json__nested__ok=True
        ).get()
        == instance
    )
    assert DictModel.objects.filter(json__number__in=[1, 2]).exists()
    assert DictModel.objects.filter(json__has_key="name").exists()
    for key, expected in instance.json.items():
        assert (
            DictModel.objects.values_list(f"json__{key}", flat=True).get() == expected
        )
    user = DataclassModel.objects.create(
        **dict.fromkeys(FIELD_NAMES, UserDTO(1, Address("London")))
    )
    city_lookup = DataclassModel.objects.filter(json__address__city="London")
    assert city_lookup.get() == user
    assert DataclassModel.objects.values_list("json__address", flat=True).get() == {
        "city": "London"
    }


def test_json_numeric_looking_string_survives_database_round_trip():
    instance = DictModel.objects.create(json={"nested": "0"})
    instance.refresh_from_db()
    assert instance.json == {"nested": "0"}


@pytest.mark.parametrize(
    "model, payload",
    [
        (DictModel, {"a": [1, None]}),
        (DataclassModel, UserDTO(1, Address("London"))),
        (NullableModel, None),
        (CustomModel, Message(1)),
    ],
)
def test_django_fixture_round_trip(model, payload):
    instance = model.objects.create(**dict.fromkeys(FIELD_NAMES, payload))
    fixture = serializers.serialize("json", [instance])
    restored = next(serializers.deserialize("json", fixture)).object
    for field_name in FIELD_NAMES:
        assert getattr(restored, field_name) == payload
    restored.save()


@pytest.mark.parametrize(
    "field_name, malformed",
    [("binary", b"not json"), ("json", '{"identifier":"bad"}')],
)
def test_corrupted_database_values_raise_validation_error(field_name, malformed):
    instance = DataclassModel.objects.create(
        **dict.fromkeys(FIELD_NAMES, UserDTO(1, Address("London")))
    )
    with connection.cursor() as cursor:
        column = connection.ops.quote_name(field_name)
        cursor.execute(
            f"UPDATE dict_field_dataclassmodel SET {column} = %s WHERE id = %s",
            [malformed, instance.pk],
        )
    with pytest.raises(ValidationError):
        instance.refresh_from_db()


def test_model_form_converts_json_to_nested_dataclass():
    form_class = forms.modelform_factory(DataclassModel, fields=["json"])
    payload = '{"identifier":1,"address":{"city":"London"}}'
    form = form_class(data={"json": payload})
    assert form.is_valid(), form.errors
    instance = form.save(commit=False)
    instance.binary = instance.json
    instance.save()
    instance.refresh_from_db()
    assert instance.json == UserDTO(1, Address("London"))
    assert instance.binary == instance.json
    initial = form_class(instance=instance)
    assert json.loads(initial["json"].value()) == json.loads(payload)
    assert not form_class(instance=instance, data={"json": payload}).has_changed()


@pytest.mark.parametrize("payload", ["not json", '{"identifier":"bad"}'])
def test_invalid_model_form_reports_errors(payload):
    form_class = forms.modelform_factory(DataclassModel, fields=["json"])
    form = form_class(data={"json": payload})
    assert not form.is_valid()
    assert set(form.errors) == {"json"}


def test_nullable_form_accepts_null():
    field = DTOFormField(
        converter=NullableModel._meta.get_field("json").converter, required=False
    )
    assert field.clean(None) is None


def test_json_null_expression_retains_native_json_semantics():
    field = NullableModel._meta.get_field("json")
    json_null = NullableModel.objects.create(
        json=models.Value(None, output_field=field)
    )
    sql_null = NullableModel.objects.create(json=None)
    json_null.refresh_from_db()
    sql_null.refresh_from_db()
    assert json_null.json is None
    assert sql_null.json is None

    exact_null = models.JSONNull() if hasattr(models, "JSONNull") else None
    assert NullableModel.objects.get(json=exact_null) == json_null
    assert NullableModel.objects.get(json__isnull=True) == sql_null
    assert NullableModel.objects.get(json__isnull=False) == json_null


def test_dataclass_json_expression_annotation():
    DictModel.objects.create()
    schema_field = DataclassModel._meta.get_field("json")
    user = UserDTO(2, Address("Paris"))
    assert (
        DictModel.objects.annotate(dto=models.Value(user, output_field=schema_field))
        .values_list("dto", flat=True)
        .get()
        == user
    )


def test_custom_adapter_model_forms_and_json_key_lookups():
    instance = CustomModel.objects.create(**dict.fromkeys(FIELD_NAMES, Message(7)))
    assert CustomModel.objects.filter(json__identifier=7).get() == instance
    assert CustomModel.objects.values_list("json__identifier", flat=True).get() == 7
    form_class = forms.modelform_factory(CustomModel, fields=["json"])
    initial = form_class(instance=instance)
    assert json.loads(initial["json"].value()) == {"identifier": 7}
    payload = {"json": '{"identifier":7}'}
    unchanged = form_class(instance=instance, data=payload)
    assert not unchanged.has_changed()
    assert unchanged.is_valid(), unchanged.errors
    changed = form_class(
        instance=instance, data=dict.fromkeys(payload, '{"identifier":8}')
    )
    assert changed.has_changed()
    assert changed.is_valid(), changed.errors
    changed.save()
    instance.refresh_from_db()
    assert instance.json == Message(8)


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_custom_adapter_rejects_invalid_orm_writes(field_name):
    instance = CustomModel.objects.create(**dict.fromkeys(FIELD_NAMES, Message(7)))
    with pytest.raises(ValidationError):
        CustomModel.objects.filter(pk=instance.pk).update(**{field_name: Message(-1)})


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_delete_loaded_attribute_restores_deferred_loading(
    field_name, django_assert_num_queries
):
    obj = DictModel.objects.create(**{field_name: {"x": 1}})
    with django_assert_num_queries(0):
        delattr(obj, field_name)
    assert field_name not in obj.__dict__

    with django_assert_num_queries(1):
        assert getattr(obj, field_name) == {"x": 1}
    with django_assert_num_queries(0):
        assert getattr(obj, field_name) == {"x": 1}

    with django_assert_num_queries(0):
        delattr(obj, field_name)
    with pytest.raises(AttributeError):
        delattr(obj, field_name)

    setattr(obj, field_name, {"x": 2})
    with django_assert_num_queries(0):
        assert getattr(obj, field_name) == {"x": 2}
    delattr(obj, field_name)
    with django_assert_num_queries(1):
        assert getattr(obj, field_name) == {"x": 1}


@pytest.mark.parametrize("field_name", FIELD_NAMES)
def test_delete_nullable_and_deferred_attributes(field_name, django_assert_num_queries):
    nullable = NullableModel.objects.create(**{field_name: None})
    with django_assert_num_queries(0):
        delattr(nullable, field_name)
    with django_assert_num_queries(1):
        assert getattr(nullable, field_name) is None

    deferred = DictModel.objects.defer(field_name).get(
        pk=DictModel.objects.create(**{field_name: {"d": 1}}).pk
    )
    with pytest.raises(AttributeError):
        delattr(deferred, field_name)
    assert getattr(deferred, field_name) == {"d": 1}

    only_pk = DictModel.objects.only("pk").get(pk=deferred.pk)
    with pytest.raises(AttributeError):
        delattr(only_pk, field_name)
    assert getattr(only_pk, field_name) == {"d": 1}
