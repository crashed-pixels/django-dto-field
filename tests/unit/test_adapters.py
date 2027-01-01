from dataclasses import dataclass
from enum import Enum
from typing import Annotated, Literal
from unittest.mock import patch

import msgspec
import pytest
from dict_field.adapters import MappingAdapter, Message, MessageAdapter, MessageSchema
from dict_field.models import Address
from django.core.exceptions import ValidationError
from django.db import connection
from django.db.migrations.writer import MigrationWriter

from django_dto_field.adapters.msgspec import MsgspecAdapter
from django_dto_field.adapters.strict import StrictMsgspecAdapter
from django_dto_field.conversion.converter import DTOConverter
from django_dto_field.exceptions.base import (
    DTOValidationError,
    SchemaError,
    SerializationError,
)
from django_dto_field.exceptions.django import DTOFieldError
from django_dto_field.fields.binary import DTOBinaryField
from django_dto_field.fields.json import DTOField


@dataclass
class Directory:
    entries: (
        dict[str, list[tuple[int, Annotated[Address, msgspec.Meta(title="Home")]]]]
        | None
    )


@dataclass
class Counters:
    by_name: dict[str, list[tuple[int, dict[int, str]]]] | None


@dataclass
class Tree:
    children: "list[Tree]"


def test_recursive_types_without_mappings():
    adapter = MsgspecAdapter(Tree)
    assert adapter.from_data({"children": [{"children": []}]}) == Tree([Tree([])])


def test_annotated_integer_mapping_inside_tuple():
    @dataclass
    class Table:
        rows: tuple[Annotated[dict[int, str], msgspec.Meta(title="Row")]]

    adapter = MsgspecAdapter(Table)
    assert adapter.from_data({"rows": [{"1": "x"}]}) == Table(({1: "x"},))


@pytest.mark.parametrize("adapter_class", [MsgspecAdapter, StrictMsgspecAdapter])
def test_integer_key_conversion_is_local_and_does_not_mutate_input(adapter_class):
    adapter = adapter_class(Counters)
    payload = {"by_name": {"01": [[1, {"-2": "cold"}]]}}
    expected = Counters({"01": [(1, {-2: "cold"})]})
    assert adapter.from_data(payload) == expected
    assert adapter.from_data(adapter.to_data(expected)) == expected
    assert payload == {"by_name": {"01": [[1, {"-2": "cold"}]]}}
    assert adapter.from_data({"by_name": None}) == Counters(None)
    with pytest.raises(DTOValidationError, match="Expected .*int"):
        adapter.from_data({"by_name": {"01": [["1", {"2": "warm"}]]}})
    with pytest.raises(DTOValidationError, match="Expected .*str"):
        adapter.from_data({"by_name": {"01": [[1, {"2": []}]]}})


@pytest.mark.parametrize("key", ["01", "-0", " 1", "+2", "bad", True, 1.0])
def test_integer_keys_require_canonical_decimal_spelling(key):
    with pytest.raises(DTOValidationError) as error:
        MsgspecAdapter(Counters).from_data({"by_name": {"a": [[0, {key: "x"}]]}})
    assert "by_name['a'][0][1]" in str(error.value)


def test_integer_key_collisions_are_checked_before_loading_values():
    payload = {"by_name": {"a": [[0, {"1": False, 1: "x"}]]}}
    with pytest.raises(DTOValidationError, match="collides"):
        MsgspecAdapter(Counters).from_data(payload)


def test_mapping_key_annotations_keep_msgspec_constraints():
    @dataclass
    class Nonnegative:
        counters: dict[Annotated[int, msgspec.Meta(title="Index", ge=0)], str]

    adapter = MsgspecAdapter(Nonnegative)
    assert adapter.from_data({"counters": {"0": "v"}}) == Nonnegative({0: "v"})
    with pytest.raises(DTOValidationError):
        adapter.from_data({"counters": {"-1": "v"}})


class Switch(Enum):
    ON = "on"


@dataclass
class Flags:
    literal: dict[Literal["on", "off"], bool]
    switches: dict[Switch, bool]
    mixed: dict[str | int, bool]


@pytest.mark.parametrize("field_class", [DTOField, DTOBinaryField])
@pytest.mark.parametrize("adapter_class", [MsgspecAdapter, StrictMsgspecAdapter])
def test_existing_mapping_keys_round_trip(field_class, adapter_class):
    field = field_class(schema=Flags, adapter=adapter_class)
    mixed = {"key": True, "1": False, "01": True}
    payload = {"literal": {"off": False}, "switches": {"on": True}, "mixed": mixed}
    expected = Flags({"off": False}, {Switch.ON: True}, mixed.copy())
    assert field.to_python(payload) == expected
    assert field.clean(payload, None) == expected
    stored = field.get_db_prep_save(payload, connection)
    assert field.from_db_value(stored, None, connection) == expected
    with pytest.raises(DTOFieldError):
        field.to_python({**payload, "literal": {"maybe": True}})
    with pytest.raises(DTOFieldError):
        field.to_python({**payload, "switches": {"maybe": True}})
    with pytest.raises(DTOFieldError, match="collides"):
        field.get_db_prep_save({**payload, "mixed": {1: True, "1": False}}, connection)


@pytest.mark.parametrize("adapter_class", [MsgspecAdapter, StrictMsgspecAdapter])
def test_shared_integer_mapping_inside_literal_keys(adapter_class):
    @dataclass
    class Groups:
        labels: dict[Literal["left", "right"], dict[int, str]]

    shared = {"1": "a"}
    payload = {"labels": {"left": shared, "right": shared}}
    assert adapter_class(Groups).from_data(payload) == Groups(
        {"left": {1: "a"}, "right": {1: "a"}}
    )
    assert shared == {"1": "a"}


@dataclass
class MappingTree:
    children: "dict[str, MappingTree]"


@dataclass
class IntegerTree:
    children: "dict[int, IntegerTree]"


@pytest.mark.parametrize("field_class", [DTOField, DTOBinaryField])
@pytest.mark.parametrize("adapter_class", [MsgspecAdapter, StrictMsgspecAdapter])
@pytest.mark.parametrize("schema, key", [(MappingTree, "a"), (IntegerTree, 1)])
def test_deep_recursive_mapping(field_class, adapter_class, schema, key):
    payload = {"children": {}}
    for _ in range(200):
        payload = {"children": {str(key): payload}}
    field = field_class(schema=schema, adapter=adapter_class)
    for tree in (field.to_python(payload), field.clean(payload, None)):
        for _ in range(200):
            tree = tree.children[key]
        assert tree.children == {}
    assert field.get_db_prep_save(payload, connection) is not None


@pytest.mark.parametrize("adapter_class", [MsgspecAdapter, StrictMsgspecAdapter])
def test_recursive_mapping_cycle_is_a_validation_error(adapter_class):
    payload = {"children": {}}
    payload["children"]["a"] = payload
    with pytest.raises(DTOValidationError):
        adapter_class(MappingTree).from_data(payload)


def test_strict_adapter_checks_dataclasses_inside_containers():
    adapter = StrictMsgspecAdapter(Directory)
    address = {"city": "London"}
    payload = {"entries": {"home": [[1, address]]}}
    assert adapter.from_data(payload) == Directory({"home": [(1, Address("London"))]})
    assert adapter.from_data({"entries": None}) == Directory(None)
    address["zip"] = 33
    with pytest.raises(DTOValidationError) as error:
        adapter.from_data(payload)
    assert "entries['home'][0][1].zip" in str(error.value)
    assert StrictMsgspecAdapter(dict).from_data(payload) == payload
    assert StrictMsgspecAdapter(dict).from_data({"tags": []}) == {"tags": []}


def test_strict_adapter_rechecks_mutated_members_after_schema_reuse():
    adapter = StrictMsgspecAdapter(Directory)
    address = {"city": "Paris"}
    payload = {"entries": {"office": [[1, address], [2, address]]}}
    adapter.from_data(payload)
    address["extra"] = None
    with pytest.raises(DTOValidationError) as error:
        adapter.from_data(payload)
    assert (
        str(error.value) == "Unknown dataclass field: $.entries['office'][0][1].extra"
    )


def test_explicit_adapter_decouples_schema_from_dto_type():
    converter = DTOConverter(MessageSchema, adapter=MessageAdapter)
    message = Message(7)
    assert converter.is_instance(message)
    assert not converter.is_instance(MessageSchema())
    assert not converter.is_instance({"identifier": 7})
    assert converter.to_data(message) == {"identifier": 7}
    assert converter.from_data({"identifier": 7}) == message


def test_adapters_are_selected_per_converter_without_registration():
    class StrictSchema(MessageSchema):
        minimum = 10

    normal = DTOConverter(MessageSchema, adapter=MessageAdapter)
    strict = DTOConverter(StrictSchema, adapter=MessageAdapter)
    assert normal.from_data({"identifier": 1}) == Message(1)
    with pytest.raises(DTOValidationError):
        strict.from_data({"identifier": 1})
    # Using an adapter must not change default schema selection anywhere else.
    with pytest.raises(SchemaError):
        DTOConverter(MessageSchema)


def test_custom_adapter_dump_is_validated_even_for_mutated_instances():
    converter = DTOConverter(MessageSchema, adapter=MessageAdapter)
    message = Message(1)
    message.identifier = -1
    with pytest.raises(DTOValidationError) as error:
        converter.to_data(message)
    assert isinstance(error.value.__cause__, ValueError)


@pytest.fixture
def counting_adapter():
    dumps = []

    class CountingAdapter(MessageAdapter):
        def to_data(self, instance):
            dumps.append(instance.identifier)
            return super().to_data(instance)

    return CountingAdapter, dumps


@pytest.mark.parametrize("field_class", [DTOBinaryField, DTOField])
def test_save_dumps_once_and_revalidates_on_each_write(field_class, counting_adapter):
    adapter, dumps = counting_adapter
    field = field_class(schema=MessageSchema, adapter=adapter)
    message = Message(7)
    field.get_db_prep_save(message, connection)
    assert dumps == [7]

    message.identifier = -1
    with pytest.raises(DTOFieldError) as error:
        field.get_db_prep_save(message, connection)
    assert isinstance(error.value.__cause__, DTOValidationError)
    assert dumps == [7, -1]


@pytest.mark.parametrize(
    "field_class, expected",
    [(DTOField, {"identifier": 7}), (DTOBinaryField, b'{"identifier":7}')],
)
@pytest.mark.parametrize("as_mapping", [False, True])
def test_clean_shares_one_dump_with_validators(
    field_class, expected, as_mapping, counting_adapter
):
    adapter, dumps = counting_adapter
    validated = []
    field = field_class(
        schema=MessageSchema, adapter=adapter, validators=[validated.append]
    )
    message = Message(7)
    cleaned = field.clean({"identifier": 7} if as_mapping else message, None)
    assert cleaned == message
    assert validated == [expected]
    assert dumps == [7]

    cleaned.identifier = -1
    with pytest.raises(DTOFieldError):
        field.clean(cleaned, None)
    assert validated == [expected]


def test_converter_checks_common_shape_and_instance_requirements():
    converter = DTOConverter(MessageSchema, adapter=MessageAdapter)
    with pytest.raises(DTOValidationError):
        converter.from_data([1])
    with pytest.raises(DTOValidationError):
        converter.to_data(object())


@pytest.mark.parametrize("field_class", [DTOBinaryField, DTOField])
def test_custom_adapter_survives_migration_serialization(field_class):
    field = field_class(schema=MessageSchema, adapter=MessageAdapter, max_length=100)
    source, imports = MigrationWriter.serialize(field)
    namespace = {}
    exec("\n".join(sorted(imports)), namespace)
    restored = eval(source, namespace)
    assert restored.schema is MessageSchema
    assert restored.deconstruct()[3]["adapter"] is MessageAdapter
    assert restored.to_python({"identifier": 1}) == Message(1)
    message = Message(2)
    assert restored.to_python(message) is message


@pytest.mark.parametrize("field_class", [DTOBinaryField, DTOField])
def test_default_adapter_is_omitted_from_migrations(field_class):
    assert "adapter" not in field_class().deconstruct()[3]


@pytest.mark.parametrize("field_class", [DTOBinaryField, DTOField])
def test_custom_adapter_errors_use_the_django_boundary(field_class):
    field = field_class(schema=MessageSchema, adapter=MessageAdapter)
    with pytest.raises(DTOFieldError) as error:
        field.to_python({"identifier": -1})
    assert isinstance(error.value, ValidationError)
    assert isinstance(error.value.__cause__, DTOValidationError)
    with pytest.raises(DTOFieldError) as invalid_schema:
        field_class(schema=dict, adapter=MessageAdapter)
    assert isinstance(invalid_schema.value.__cause__, SchemaError)


def test_mapping_result_adapter_preserves_partial_json_lookup_operands():
    field = DTOField(schema=MessageSchema, adapter=MappingAdapter)
    assert field.to_python({"identifier": 1}) == {"identifier": 1}
    partial = {"another_key": "lookup operand"}
    assert field.get_prep_value(partial) is partial
    assert field.get_prep_value(7) == 7
    with pytest.raises(DTOFieldError):
        field.to_python(partial)


def test_builtin_adapter_can_be_selected_explicitly():
    field = DTOField(adapter=MsgspecAdapter)
    assert field.to_python({"a": 1}) == {"a": 1}
    assert field.deconstruct()[3]["adapter"] is MsgspecAdapter


@dataclass
class KeyBag:
    payload: dict


def test_plain_containers_skip_dataclass_cache_lookups():
    payload = {"rows": [{"items": (1, 2)}]}
    with patch(
        "django_dto_field.adapters.msgspec.id", create=True, wraps=id
    ) as identity:
        DTOConverter(dict).to_data(payload)
    identity.assert_not_called()


def test_repeated_dataclasses_share_field_inspection_within_one_dump():
    from dataclasses import fields, is_dataclass

    converter = DTOConverter(dict)
    rows = [KeyBag({"name": "Ada"}), KeyBag({"name": "Max"})]
    with (
        patch("django_dto_field.adapters.msgspec.fields", wraps=fields) as inspect,
        patch(
            "django_dto_field.adapters.msgspec.is_dataclass", wraps=is_dataclass
        ) as classify,
    ):
        data = converter.to_data({"rows": rows})
        assert data["rows"][1] == {"payload": {"name": "Max"}}
        assert inspect.call_count == classify.call_count == 1
        rows[1].payload = {1: True, "1": False}
        with pytest.raises(SerializationError) as error:
            converter.to_data({"rows": rows})
        assert inspect.call_count == classify.call_count == 2
    assert "['rows'][1].payload" in str(error.value)


def test_mixed_rows_check_subclass_members_with_unhashable_metaclass():
    class UnhashableMeta(type):
        __hash__ = None

    @dataclass
    class ExtendedBag(KeyBag, metaclass=UnhashableMeta):
        extra: dict

    rows = [KeyBag({}), ExtendedBag({}, {}), 1, ExtendedBag({}, {1: True, "1": False})]
    with pytest.raises(SerializationError) as error:
        DTOConverter(dict).to_data({"rows": rows})
    assert "['rows'][3].extra" in str(error.value)


def test_parent_collision_precedes_nested_collision():
    payload = {"nested": {2: "a", "2": "b"}, 1: True, "1": False}
    with pytest.raises(SerializationError, match="in the DTO collides"):
        DTOConverter(dict).to_data(payload)


@pytest.mark.parametrize(
    ("payload",),
    [({1: "first", "1": "second"},), ({"1": "second", 1: "first"},)],
)
def test_dict_key_collisions_are_rejected_before_conversion(payload):
    converter = DTOConverter(dict)
    with pytest.raises(SerializationError) as error:
        converter.to_data(payload)
    assert "collides with" in str(error.value)


def test_nested_key_collision_names_the_affected_mapping():
    converter = DTOConverter(dict)
    with pytest.raises(SerializationError) as error:
        converter.to_data({"rows": ({1: "a", "1": "b"},)})
    assert "['rows'][0]" in str(error.value)


def test_valid_values_do_not_require_formatting_key_paths():
    class Label(str):
        def __repr__(self):
            raise AssertionError("Unexpected path formatting for a valid value")

    payload = {Label("name"): "Ada", Label("rows"): [{"count": 1}]}
    assert DTOConverter(dict).to_data(payload) == {
        "name": "Ada",
        "rows": [{"count": 1}],
    }


def test_collision_after_scalar_items_keeps_the_full_path():
    converter = DTOConverter(dict)
    payload = {"rows": [None, True, 1.5, {"nested": {1: "a", "1": "b"}}]}
    with pytest.raises(SerializationError) as error:
        converter.to_data(payload)
    assert "['rows'][3]['nested']" in str(error.value)


def test_dataclass_key_collision_names_the_member():
    converter = DTOConverter(KeyBag)
    with pytest.raises(SerializationError) as error:
        converter.to_data(KeyBag(payload={1: "first", "1": "second"}))
    assert "payload" in str(error.value)


@pytest.mark.parametrize("field_class", [DTOBinaryField, DTOField])
def test_non_finite_key_names_the_dataclass_member(field_class):
    field = field_class(schema=KeyBag)
    with pytest.raises(DTOFieldError, match="finite") as error:
        field.to_python(KeyBag({"rows": [{float("nan"): 1}]}))
    assert "payload['rows'][0]" in error.value.message
    assert isinstance(error.value.__cause__, SerializationError)


def test_finite_float_keys_and_literal_strings_remain_valid():
    payload = {1.25: 1, "inf": 2, "-inf": 3, "nan": 4}
    assert DTOConverter(dict).to_data(payload) == {
        "1.25": 1,
        "inf": 2,
        "-inf": 3,
        "nan": 4,
    }


def test_unambiguous_keys_keep_their_converted_values():
    converter = DTOConverter(dict)
    assert converter.to_data({1: "first", 2: "second"}) == {"1": "first", "2": "second"}
    assert converter.to_data({"5432": "port"}) == {"5432": "port"}


def test_field_reports_key_collisions_as_a_django_error():
    field = DTOField()
    with pytest.raises(DTOFieldError) as error:
        field.to_python({"nested": {1: "first", "1": "second"}})
    assert isinstance(error.value.__cause__, SerializationError)
