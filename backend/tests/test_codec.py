import dataclasses
from typing import Any

import pytest
from engine.codec import CodecError, decode, encode, type_name


@dataclasses.dataclass(frozen=True)
class Address:
    city: str
    zip_code: str | None = None


@dataclasses.dataclass(frozen=True)
class Person:
    name: str
    age: int
    score: float
    tags: list[str]
    attributes: dict[str, int]
    address: Address
    active: bool = True


@dataclasses.dataclass(frozen=True)
class Decision:
    decision: str

    def __post_init__(self) -> None:
        if self.decision not in ("approve", "reject"):
            raise ValueError("decision must be approve or reject")


PERSON = Person(
    name="Ada",
    age=36,
    score=9,
    tags=["x"],
    attributes={"k": 1},
    address=Address("London", None),
)


def test_round_trip_preserves_nested_dataclasses_and_normalizes_numbers():
    data = encode(Person, PERSON)
    assert data == {
        "name": "Ada",
        "age": 36,
        "score": 9.0,
        "tags": ["x"],
        "attributes": {"k": 1},
        "address": {"city": "London", "zip_code": None},
        "active": True,
    }
    assert decode(Person, data) == Person(
        name="Ada",
        age=36,
        score=9.0,
        tags=["x"],
        attributes={"k": 1},
        address=Address("London", None),
    )


@pytest.mark.parametrize(
    "tp, bad",
    [
        (int, True),  # bool is not an int here
        (int, 1.5),
        (bool, 1),  # int is not a bool
        (str, 3),
        (list[str], "abc"),
        (dict[str, int], {"k": "v"}),
    ],
)
def test_wrong_types_are_rejected_not_coerced(tp, bad):
    with pytest.raises(CodecError):
        decode(tp, bad)
    with pytest.raises(CodecError):
        encode(tp, bad)


def test_unknown_and_missing_fields_are_rejected():
    with pytest.raises(CodecError, match="unknown fields"):
        decode(Address, {"city": "Paris", "zip_code": None, "extra": 1})
    with pytest.raises(CodecError, match="missing field 'city'"):
        decode(Address, {"zip_code": None})


def test_value_rules_in_post_init_are_enforced_on_decode():
    with pytest.raises(CodecError, match="approve or reject"):
        decode(Decision, {"decision": "maybe"})


def test_optional_and_any():
    assert decode(int | None, None) is None
    with pytest.raises(CodecError):
        decode(int | None, "1")
    assert decode(Any, {"anything": [1, 2]}) == {"anything": [1, 2]}
    with pytest.raises(CodecError):
        encode(Any, object())


def test_type_names_are_readable():
    assert type_name(list[str]) == "list[str]"
    assert type_name(int | None) == "int | None"
    assert type_name(Person) == "Person"
