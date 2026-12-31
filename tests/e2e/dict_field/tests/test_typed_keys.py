"""Read the same rows with and without integer key annotations."""

from dataclasses import dataclass

import pytest
from django.db import transaction
from django.db.migrations.state import ModelState, ProjectState

from dict_field.models import DictModel
from django_dto_field.exceptions.django import DTOFieldError

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.parametrize("field_name", ("binary", "json")),
]


@dataclass
class Stats:
    groups: list[dict[int, str]]


@pytest.fixture
def typed_model(field_name):
    state = ProjectState()
    model = ModelState.from_model(DictModel)
    model.fields[field_name] = type(model.fields[field_name])(schema=Stats)
    state.add_model(model)
    return state.apps.get_model("dict_field", "DictModel")


@pytest.mark.parametrize(
    "payload",
    [
        Stats([{-1: "minus", 0: "zero"}]),
        {"groups": [{-1: "minus", 0: "zero"}]},
        {"groups": [{"-1": "minus", "0": "zero"}]},
    ],
)
def test_integer_keys_round_trip(typed_model, field_name, payload):
    record = typed_model.objects.create(**{field_name: payload})
    record.refresh_from_db()
    assert getattr(record, field_name) == Stats([{-1: "minus", 0: "zero"}])
    raw = DictModel.objects.get(pk=record.pk)
    assert getattr(raw, field_name) == {"groups": [{"-1": "minus", "0": "zero"}]}


@pytest.mark.parametrize("keys", [("0", "-0"), ("-0", "0"), (1, "1"), ("1", 1)])
@pytest.mark.parametrize("as_dto", [True, False])
def test_failed_update_preserves_row(typed_model, field_name, keys, as_dto):
    groups = [{keys[0]: "first", keys[1]: "second"}]
    payload = Stats(groups) if as_dto else {"groups": groups}
    original = {"groups": [{}]}
    record = DictModel.objects.create(**{field_name: original})
    with pytest.raises(DTOFieldError) as error, transaction.atomic():
        typed_model.objects.filter(pk=record.pk).update(**{field_name: payload})
    assert "groups[0]" in str(error.value)
    record.refresh_from_db()
    assert getattr(record, field_name) == original


@pytest.mark.parametrize("keys", [("0", "-0"), ("-0", "0")])
def test_ambiguous_persisted_keys(typed_model, field_name, keys):
    original = {"groups": [{keys[0]: "first", keys[1]: "second"}]}
    record = DictModel.objects.create(**{field_name: original})
    with pytest.raises(DTOFieldError) as error:
        typed_model.objects.get(pk=record.pk)
    assert "groups[0]" in str(error.value)
    record.refresh_from_db()
    assert getattr(record, field_name) == original
