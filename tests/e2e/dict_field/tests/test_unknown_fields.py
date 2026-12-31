"""Read newer rows through an older, migration-serialized schema."""

import pytest
from django.db import transaction
from django.db.migrations.state import ModelState, ProjectState
from django.db.migrations.writer import MigrationWriter

from dict_field.models import DictModel, UserDTO
from django_dto_field.adapters.strict import StrictMsgspecAdapter
from django_dto_field.exceptions.django import DTOFieldError

pytestmark = pytest.mark.django_db


def older_model(field_name, adapter=None):
    state = ProjectState()
    model = ModelState.from_model(DictModel)
    field = type(model.fields[field_name])(schema=UserDTO, adapter=adapter)
    source, imports = MigrationWriter.serialize(field)
    namespace = {}
    exec("\n".join(sorted(imports)), namespace)
    model.fields[field_name] = eval(source, namespace)
    state.add_model(model)
    return state.apps.get_model("dict_field", "DictModel")


@pytest.mark.parametrize("field_name", ("binary", "json"))
def test_default_save_discards_unknown_dataclass_members(field_name):
    newer = {"identifier": 1, "address": {"city": "London", "zip": 33}, "v2": 2}
    row = DictModel.objects.create(**{field_name: newer})
    older_model(field_name).objects.get(pk=row.pk).save()
    row.refresh_from_db()
    assert getattr(row, field_name) == {"identifier": 1, "address": {"city": "London"}}


@pytest.mark.parametrize("field_name", ("binary", "json"))
@pytest.mark.parametrize(
    ("newer", "path"),
    [
        ({"identifier": 1, "address": {"city": "London"}, "v2": 2}, "v2"),
        ({"identifier": 1, "address": {"city": "London", "zip": 33}}, "address.zip"),
    ],
)
def test_strict_schema_rejects_newer_reads_and_writes(field_name, newer, path):
    older = older_model(field_name, StrictMsgspecAdapter)
    row = DictModel.objects.create(**{field_name: newer})
    with pytest.raises(DTOFieldError) as read_error:
        older.objects.get(pk=row.pk)
    assert path in str(read_error.value)
    row.refresh_from_db()
    assert getattr(row, field_name) == newer

    original = {"identifier": 2, "address": {"city": "Paris"}}
    valid = DictModel.objects.create(**{field_name: original})
    with pytest.raises(DTOFieldError) as write_error, transaction.atomic():
        older.objects.filter(pk=valid.pk).update(**{field_name: newer})
    assert path in str(write_error.value)
    valid.refresh_from_db()
    assert getattr(valid, field_name) == original
