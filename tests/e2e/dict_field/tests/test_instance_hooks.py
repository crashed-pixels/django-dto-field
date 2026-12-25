"""Check that instance-level field hooks protect stored DTO values."""

import pytest
from django.core.exceptions import ValidationError
from django.db import transaction

from dict_field.models import DictModel

pytestmark = [
    pytest.mark.django_db,
    pytest.mark.parametrize("field_name", ("binary", "json")),
]


@pytest.mark.parametrize("operation", ("save", "update"))
def test_instance_to_python_rejects_invalid_writes(field_name, operation, monkeypatch):
    record = DictModel.objects.create(**{field_name: {"count": 1}})
    field = DictModel._meta.get_field(field_name)
    original = field.to_python

    def to_python(value):
        if value == {"count": -1}:
            raise ValidationError("Negative count")
        return original(value)

    monkeypatch.setattr(field, "to_python", to_python)
    with pytest.raises(ValidationError, match="Negative count"), transaction.atomic():
        if operation == "save":
            # In-place mutation bypasses descriptor assignment.
            getattr(record, field_name)["count"] = -1
            record.save(update_fields=[field_name])
        else:
            DictModel.objects.filter(pk=record.pk).update(**{field_name: {"count": -1}})

    record.refresh_from_db()
    assert getattr(record, field_name) == {"count": 1}
