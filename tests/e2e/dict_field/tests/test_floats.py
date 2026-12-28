"""Exercise finite and non-finite float values across both storage formats."""

import math

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction

from dict_field.models import DictModel, Measurement, Series, SeriesModel
from django_dto_field.exceptions.django import DTOFieldError

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.parametrize("field_name", ("binary", "json")),
    pytest.mark.parametrize("number", (math.nan, math.inf, -math.inf)),
]


def test_nested_dict_update_rejects_non_finite_float(field_name, number):
    original = {"readings": [{"value": -1.25}]}
    record = DictModel.objects.create(**{field_name: original})
    payload = {"readings": [{"value": number}]}

    with pytest.raises(DTOFieldError, match="finite"), transaction.atomic():
        DictModel.objects.filter(pk=record.pk).update(**{field_name: payload})

    record.refresh_from_db()
    assert getattr(record, field_name) == original


def test_mutated_dataclass_rejects_non_finite_float(field_name, number):
    record = SeriesModel.objects.create(
        binary=Series([Measurement(1.25)]), json=Series([Measurement(1.25)])
    )
    record.refresh_from_db()
    getattr(record, field_name).readings[0].value = number

    with pytest.raises(ValidationError, match="finite") as error:
        record.full_clean()
    assert field_name in error.value.message_dict
    with pytest.raises(DTOFieldError, match="finite"), transaction.atomic():
        record.save(update_fields=[field_name])

    record.refresh_from_db()
    assert getattr(record, field_name) == Series([Measurement(1.25)])


def test_dataclass_mapping_is_checked_on_assignment(field_name, number):
    record = SeriesModel()
    with pytest.raises(DTOFieldError, match="finite"):
        setattr(record, field_name, {"readings": [{"value": number}]})


def test_mutated_dict_is_checked_on_save(field_name, number):
    record = DictModel(**{field_name: {"readings": []}})
    getattr(record, field_name)["readings"].append((1.25, number))
    with pytest.raises(DTOFieldError, match="finite"), transaction.atomic():
        record.save()


def test_non_finite_key_is_rejected_on_assignment(field_name, number):
    record = DictModel()
    with pytest.raises(DTOFieldError, match="finite") as error:
        setattr(record, field_name, {number: 1})
    assert "the DTO" in error.value.message


def test_mutated_mapping_rejects_non_finite_key_on_save(field_name, number):
    original = {"rows": [{"name": "first"}]}
    record = DictModel.objects.create(**{field_name: original})
    record.refresh_from_db()
    getattr(record, field_name)["rows"][0][number] = 1

    with pytest.raises(DTOFieldError, match="finite") as error, transaction.atomic():
        record.save(update_fields=[field_name])
    assert "['rows'][0]" in error.value.message
    record.refresh_from_db()
    assert getattr(record, field_name) == original


def test_literal_update_rejects_non_finite_key(field_name, number):
    original = {"name": "original"}
    record = DictModel.objects.create(**{field_name: original})
    with pytest.raises(DTOFieldError, match="finite"), transaction.atomic():
        DictModel.objects.filter(pk=record.pk).update(**{field_name: {number: 1}})

    record.refresh_from_db()
    assert getattr(record, field_name) == original
