import pytest
from django.core.exceptions import ValidationError

from dict_field.models import (
    Address,
    DictModel,
    NativeJSONModel,
    NullableModel,
    UserDTO,
)

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize(
    "model, field_name, payload, replacement",
    [
        (NativeJSONModel, "payload", {"x": 1}, {"x": 2}),
        (DictModel, "json", {"x": 1}, {"x": 2}),
        (DictModel, "binary", {"x": 1}, {"x": 2}),
        (NullableModel, "json", None, UserDTO(2, Address("London"))),
        (NullableModel, "binary", None, UserDTO(2, Address("London"))),
    ],
)
@pytest.mark.parametrize("loading", ["loaded", "only", "defer"])
def test_delete_restores_deferred_loading(
    model, field_name, payload, replacement, loading, django_assert_num_queries
):
    original = model.objects.create(**{field_name: payload})
    query = model.objects
    if loading == "only":
        query = query.only("pk")
    elif loading == "defer":
        query = query.defer(field_name)
    instance = query.get(pk=original.pk)
    with django_assert_num_queries(0):
        if loading != "loaded":
            assert field_name in instance.get_deferred_fields()
            with pytest.raises(AttributeError):
                delattr(instance, field_name)
        else:
            delattr(instance, field_name)
        assert field_name in instance.get_deferred_fields()
        with pytest.raises(AttributeError):
            delattr(instance, field_name)
        setattr(instance, field_name, replacement)
        assert getattr(instance, field_name) == replacement
        delattr(instance, field_name)
    with django_assert_num_queries(1):
        assert getattr(instance, field_name) == payload
    with django_assert_num_queries(0):
        assert getattr(instance, field_name) == payload
        assert field_name not in instance.get_deferred_fields()
    assert getattr(model.objects.get(pk=original.pk), field_name) == payload


@pytest.mark.parametrize("field_name", ["json", "binary"])
def test_reassignment_after_deletion_still_validates(field_name):
    instance = NullableModel.objects.create()
    delattr(instance, field_name)
    with pytest.raises(ValidationError):
        setattr(instance, field_name, {"identifier": "invalid"})
    assert field_name in instance.get_deferred_fields()
    assert getattr(instance, field_name) is None
