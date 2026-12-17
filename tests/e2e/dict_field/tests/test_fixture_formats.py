"""Compare DTO and native Django fixture formats with isolated fields."""

import json

import pytest
from django.core import serializers

from dict_field.models import (
    Address,
    DataclassModel,
    NativeBinaryModel,
    NativeJSONModel,
    NullableModel,
    UserDTO,
)
from django_dto_field.exceptions.django import DTOFieldError

pytestmark = pytest.mark.django_db


def test_native_django_fields_round_trip_xml():
    cases = (
        (NativeJSONModel, {"identifier": 1, "address": {"city": "London"}}),
        (NativeBinaryModel, b"fixture bytes"),
    )
    for model, payload in cases:
        instance = model.objects.create(payload=payload)
        fixture = serializers.serialize("xml", [instance])
        restored = next(serializers.deserialize("xml", fixture)).object
        assert restored.payload == payload


def test_xml_limitations_for_each_non_null_dto_field():
    dto = UserDTO(1, Address("London"))
    instance = DataclassModel.objects.create(json=dto, binary=dto)
    instance.refresh_from_db()

    json_field_xml = serializers.serialize("xml", [instance], fields=["json"])
    with pytest.raises(DTOFieldError, match="DTO data must be a JSON object"):
        next(serializers.deserialize("xml", json_field_xml))

    with pytest.raises(TypeError, match="string or bytes-like object"):
        serializers.serialize("xml", [instance], fields=["binary"])


def test_json_fixture_round_trips_nested_dto_and_null_without_encoding_strings():
    nested = UserDTO(1, Address("London"))
    cases = (
        (DataclassModel, nested, {"identifier": 1, "address": {"city": "London"}}),
        (NullableModel, None, None),
    )
    for model, value, expected in cases:
        instance = model.objects.create(json=value, binary=value)
        instance.refresh_from_db()
        fixture = serializers.serialize("json", [instance])
        assert json.loads(fixture)[0]["fields"] == {
            "json": expected,
            "binary": expected,
        }
        restored = next(serializers.deserialize("json", fixture)).object
        assert restored.json == restored.binary == value
