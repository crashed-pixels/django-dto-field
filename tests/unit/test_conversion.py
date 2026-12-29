from dataclasses import dataclass
from datetime import date

import pytest

from django_dto_field.conversion.converter import DTOConverter
from django_dto_field.exceptions.base import DTOError, SchemaError, SerializationError
from django_dto_field.storage.binary import BinaryStorage
from django_dto_field.storage.json import JSONStorage


@dataclass
class Address:
    city: str


@dataclass
class Person:
    name: str
    address: Address
    birthday: date


def test_nested_dataclass_round_trip():
    converter = DTOConverter(Person)
    person = Person("Ada", Address("London"), date(1815, 12, 10))
    data = converter.to_data(person)
    assert data == {
        "name": "Ada",
        "address": {"city": "London"},
        "birthday": "1815-12-10",
    }
    assert converter.from_data(data) == person


def test_dict_round_trip():
    converter = DTOConverter(dict)
    data = {"unicode": "Привет", "nested": [1, None, False, {"a": 1.5}]}
    assert converter.from_data(converter.to_data(data)) == data


@pytest.mark.parametrize(
    "schema", [str, list, object, Person("a", Address("b"), date.today())]
)
def test_unsupported_schema(schema):
    with pytest.raises(SchemaError):
        DTOConverter(schema)


@pytest.mark.parametrize(
    "data",
    [[], "text", 1, {"name": "Ada"}, {"name": 123, "address": {}, "birthday": "bad"}],
)
def test_invalid_dataclass_data(data):
    with pytest.raises(DTOError):
        DTOConverter(Person).from_data(data)


@pytest.mark.parametrize("data", [object(), Person(1, Address("Paris"), date.today())])
def test_invalid_dataclass_instance(data):
    with pytest.raises(DTOError):
        DTOConverter(Person).to_data(data)


@dataclass
class OtherPerson:
    name: str


def test_mismatched_dataclass_instance_error_message():
    converter = DTOConverter(Person)
    other = OtherPerson(name="Ada")
    with pytest.raises(
        DTOError, match="Expected Person DTO, but OtherPerson is given."
    ):
        converter.from_data(other)


def test_unserializable_dict_has_library_exception():
    with pytest.raises(SerializationError) as error:
        DTOConverter(dict).to_data({"bad": object()})
    assert error.value.__cause__ is not None


@pytest.mark.parametrize(
    "storage, expected",
    [
        (BinaryStorage(), b'{"a":1}'),
        (JSONStorage(), {"a": 1}),
    ],
)
def test_storage_uses_native_field_values(storage, expected):
    assert storage.encode({"a": 1}) == expected
    assert storage.decode(expected) == {"a": 1}


@pytest.mark.parametrize(
    "raw", [b'{"a":1}', bytearray(b'{"a":1}'), memoryview(b'{"a":1}'), '{"a":1}']
)
def test_binary_driver_representations(raw):
    assert BinaryStorage().decode(raw) == {"a": 1}


@pytest.mark.parametrize("raw", [b"bad", b"\xff", object()])
def test_malformed_storage(raw):
    with pytest.raises(SerializationError):
        BinaryStorage().decode(raw)


def test_storage_encoding_errors_are_library_exceptions():
    with pytest.raises(SerializationError) as error:
        BinaryStorage().encode({"bad": object()})
    assert isinstance(error.value.__cause__, TypeError)


@pytest.mark.parametrize("number", [float("nan"), float("inf"), -float("inf")])
def test_nested_non_finite_float_after_scalar_items_is_rejected(number):
    payload = {"rows": [None, True, "ok", 42, (1.5, {"price": number})]}
    with pytest.raises(DTOError, match="finite"):
        DTOConverter(dict).from_data(payload)


def test_nonfinite_float_subclasses_are_rejected():
    class Price(float):
        pass

    with pytest.raises(DTOError, match="finite"):
        DTOConverter(dict).from_data({"prices": [Price("nan")]})


def test_scalar_subclasses_are_preserved_in_untyped_mappings():
    class Label(str):
        pass

    payload = {"labels": [Label("Ada")]}
    assert DTOConverter(dict).from_data(payload) == payload


def test_recursive_mapping_raises_library_error_during_float_validation():
    payload = {}
    payload["nested"] = payload
    with pytest.raises(DTOError, match="nesting"):
        DTOConverter(dict).from_data(payload)


def test_converter_load_accepts_deeply_nested_mappings():
    payload = {"leaf": 0}
    for _ in range(600):
        payload = {"nested": payload}

    result = DTOConverter(dict).from_data(payload)
    for _ in range(600):
        result = result["nested"]
    assert result == {"leaf": 0}


def test_deep_mapping_rejects_nonfinite_float():
    payload = {"leaf": float("inf")}
    for _ in range(600):
        payload = {"nested": payload}

    with pytest.raises(DTOError, match="finite"):
        DTOConverter(dict).from_data(payload)
