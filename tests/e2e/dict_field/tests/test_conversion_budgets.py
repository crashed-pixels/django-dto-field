"""Bound adapter validation work while preserving nested DTO validation."""

from unittest.mock import patch

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models.signals import pre_init

from dict_field.models import Address, DataclassModel, OptOutModel, UserDTO
from django_dto_field.exceptions.django import DTOFieldError

pytestmark = pytest.mark.django_db


def loaded_user(model):
    row = model.objects.create(
        json=UserDTO(1, Address("London")),
        binary=UserDTO(2, Address("Paris")),
    )
    return model.objects.get(pk=row.pk)


@pytest.mark.parametrize("field_name", ("json", "binary"))
@pytest.mark.parametrize(
    ("operation", "budget"), (("full_clean", 2), ("save", 1), ("get", 2))
)
def test_loaded_dataclass_conversion_budget(field_name, operation, budget):
    user = loaded_user(DataclassModel)
    adapter = DataclassModel._meta.get_field(field_name).converter._adapter
    if operation == "save":
        getattr(user, field_name).address.city = "Rome"

    with patch.object(adapter, "from_data", wraps=adapter.from_data) as from_data:
        if operation == "get":
            user = DataclassModel.objects.get(pk=user.pk)
        elif operation == "save":
            user.save()
        else:
            user.full_clean()

    assert 1 <= from_data.call_count <= budget
    expected = {
        "json": UserDTO(1, Address("London")),
        "binary": UserDTO(2, Address("Paris")),
    }
    if operation == "save":
        expected[field_name].address.city = "Rome"
    stored = DataclassModel.objects.get(pk=user.pk)
    assert user.json == stored.json == expected["json"]
    assert user.binary == stored.binary == expected["binary"]


@pytest.mark.parametrize("model", (DataclassModel, OptOutModel))
@pytest.mark.parametrize("field_name", ("json", "binary"))
@pytest.mark.parametrize("step", ("full_clean", "reassign"))
def test_nested_mutation_is_revalidated(model, field_name, step):
    user = loaded_user(model)
    if step == "full_clean":
        user.full_clean()
    else:
        setattr(user, field_name, UserDTO(3, Address("Rome")))
    dto = getattr(user, field_name)
    dto.address.city = None

    with pytest.raises(DTOFieldError), transaction.atomic():
        user.save()
    stored = model.objects.get(pk=user.pk)
    assert stored.json == UserDTO(1, Address("London"))
    assert stored.binary == UserDTO(2, Address("Paris"))

    if model is OptOutModel:
        setattr(user, field_name, dto)
        assert getattr(user, field_name) is dto
    else:
        with pytest.raises(DTOFieldError):
            setattr(user, field_name, dto)

    with pytest.raises(ValidationError) as error:
        user.full_clean()
    assert error.value.error_dict[field_name][0].code == "invalid_dto"


@pytest.mark.parametrize("field_name", ("json", "binary"))
def test_clean_reassignment_detects_mutation_by_validator(field_name, monkeypatch):
    user = loaded_user(DataclassModel)
    field = DataclassModel._meta.get_field(field_name)

    def mutate_user(storage_value):
        getattr(user, field_name).address.city = None

    monkeypatch.setattr(field, "validators", [mutate_user])
    with pytest.raises(ValidationError) as error:
        user.full_clean()
    assert error.value.error_dict[field_name][0].code == "invalid_dto"


@pytest.mark.parametrize("field_name", ("json", "binary"))
def test_hydration_detects_mutation_between_conversion_and_assignment(field_name):
    user = loaded_user(DataclassModel)
    field = DataclassModel._meta.get_field(field_name)
    position = DataclassModel._meta.concrete_fields.index(field)

    def mutate_dto(sender, args, **kwargs):
        args[position].address.city = None

    pre_init.connect(mutate_dto, sender=DataclassModel)
    try:
        with pytest.raises(DTOFieldError) as error:
            DataclassModel.objects.get(pk=user.pk)
        assert error.value.code == "invalid_dto"
    finally:
        pre_init.disconnect(mutate_dto, sender=DataclassModel)
