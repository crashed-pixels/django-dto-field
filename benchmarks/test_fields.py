"""Compare Django field conversions and ORM work on equivalent payloads."""

import sqlite3
import tracemalloc
from dataclasses import asdict, dataclass

import msgspec
import pytest
from django.db import connection, models

from django_dto_field.adapters.strict import StrictMsgspecAdapter
from django_dto_field.fields.binary import DTOBinaryField
from django_dto_field.fields.json import DTOField


@dataclass
class Item:
    sku: str
    quantity: int
    price: int


@dataclass
class Order:
    customer: str
    items: list[Item]


def order(count):
    return Order("Ada", [Item(f"SKU-{i:04}", i % 5 + 1, 100 + i) for i in range(count)])


PAYLOADS = {"small": Item("SKU-0000", 1, 100), "medium": order(10), "large": order(200)}
FIELDS = {
    "json": models.JSONField,
    "json_dict": DTOField,
    "json_dataclass": DTOField,
    "binary": models.BinaryField,
    "binary_dict": DTOBinaryField,
    "binary_dataclass": DTOBinaryField,
    "json_strict_dataclass": DTOField,
}
ROWS = 1000


def make_model(kind, size):
    """Register single-column models before pytest-django creates the tables."""
    options = {}
    if kind.endswith("_dataclass"):
        options["schema"] = type(PAYLOADS[size])
    if kind == "json_strict_dataclass":
        options["adapter"] = StrictMsgspecAdapter
    return type(
        f"Benchmark_{kind}_{size}",
        (models.Model,),
        {
            "__module__": __name__,
            "Meta": type("Meta", (), {"app_label": "dict_field"}),
            "payload": FIELDS[kind](**options),
        },
    )


MODELS = {(kind, size): make_model(kind, size) for kind in FIELDS for size in PAYLOADS}


@pytest.fixture(params=PAYLOADS)
def size(request):
    return request.param


@pytest.fixture(params=FIELDS)
def kind(request):
    return request.param


@pytest.fixture
def case(db, kind, size, benchmark):
    assert connection.vendor == "sqlite"
    model = MODELS[kind, size]
    dto = PAYLOADS[size]
    mapping = asdict(dto)
    encoded = msgspec.json.encode(mapping)
    value = mapping
    if kind == "binary":
        value = encoded
    elif kind.endswith("_dataclass"):
        value = dto

    field = model._meta.get_field("payload")
    prepared = field.get_db_prep_save(value, connection)
    raw = bytes(prepared) if kind.startswith("binary") else prepared
    assert msgspec.json.decode(raw) == mapping
    assert model.objects.create(payload=value).payload == value
    assert model.objects.get().payload == value
    model.objects.all().delete()
    benchmark.extra_info.update(
        sqlite=sqlite3.sqlite_version,
        payload_bytes=len(raw),
        compact_bytes=len(encoded),
    )
    return model, value, field, raw


def test_construct(benchmark, case):
    model, value, _, _ = case
    benchmark.pedantic(model, kwargs={"payload": value}, rounds=51, iterations=100)


def test_full_clean(benchmark, case):
    model, value, _, _ = case
    benchmark.pedantic(
        model.full_clean,
        setup=lambda: ((model(payload=value),), {}),
        rounds=101,
        warmup_rounds=5,
    )


@pytest.mark.parametrize("operation", ["serialize", "deserialize"])
def test_conversion(benchmark, case, operation):
    benchmark.group = operation
    _, value, field, raw = case
    if operation == "serialize":
        target, args = field.get_db_prep_save, (value, connection)
    elif hasattr(field, "from_db_value"):
        target, args = field.from_db_value, (raw, None, connection)
    else:
        # SQLite returns bytes directly for a native BinaryField.
        target, args = field.to_python, (raw,)
    benchmark.pedantic(target, args=args, rounds=51, iterations=100, warmup_rounds=3)
    tracemalloc.start()
    try:
        target(*args)
        benchmark.extra_info["peak_bytes"] = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_save(benchmark, case):
    model, value, _, _ = case
    benchmark.pedantic(
        model.save,
        setup=lambda: ((model(payload=value),), {}),
        teardown=lambda obj: model.objects.all().delete(),
        rounds=51,
        warmup_rounds=3,
    )


def test_bulk_create(benchmark, case):
    model, value, _, _ = case
    benchmark.pedantic(
        model.objects.bulk_create,
        setup=lambda: (([model(payload=value) for _ in range(ROWS)],), {}),
        teardown=lambda batch: model.objects.all().delete(),
        rounds=9,
        warmup_rounds=1,
    )


def test_load(benchmark, case):
    model, value, _, _ = case
    model.objects.bulk_create([model(payload=value) for _ in range(ROWS)])
    rows = benchmark.pedantic(
        list,
        setup=lambda: ((model.objects.all(),), {}),
        rounds=9,
        warmup_rounds=1,
    )
    assert len(rows) == ROWS
    assert all(row.payload == value for row in rows)
