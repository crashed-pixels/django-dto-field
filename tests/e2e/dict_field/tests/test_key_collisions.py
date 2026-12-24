"""Exercise mappings whose keys collide after string conversion."""

import pytest
from dict_field.models import DictModel
from django.db import transaction

from django_dto_field.exceptions.django import DTOFieldError

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.parametrize("field_name", ("binary", "json")),
]

ORIGINAL = {"rows": [{"title": "original"}]}
COLLIDING = {"rows": [{1: "first", "1": "second"}]}


def test_dict_assignment_and_save_reject_colliding_keys(field_name):
    record = DictModel.objects.create(**{field_name: ORIGINAL})

    with pytest.raises(DTOFieldError), transaction.atomic():
        setattr(record, field_name, COLLIDING)
        record.save(update_fields=[field_name])

    record.refresh_from_db()
    assert getattr(record, field_name) == ORIGINAL


def test_dict_update_rejects_colliding_keys(field_name):
    record = DictModel.objects.create(**{field_name: ORIGINAL})

    with pytest.raises(DTOFieldError), transaction.atomic():
        DictModel.objects.filter(pk=record.pk).update(**{field_name: COLLIDING})

    record.refresh_from_db()
    assert getattr(record, field_name) == ORIGINAL
