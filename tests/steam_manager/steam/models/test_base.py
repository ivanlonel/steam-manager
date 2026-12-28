"""Tests for the payload model base and the report of fields nothing declares."""

import pytest
from pydantic import Field, RootModel, ValidationError

from steam_manager.steam.models.base import SteamModel, invalid_fields, unknown_fields


class Inner(SteamModel):
    """A nested part of a test payload."""

    price: int | None = None
    """A price in cents, which Steam sends as a string."""


class Outer(SteamModel):
    """A test payload with a list and a mapping of nested parts."""

    name: str | None = None
    """A name."""
    items: tuple[Inner, ...] = ()
    """Nested parts in a list."""
    by_id: dict[str, Inner] = Field(default_factory=dict)
    """Nested parts keyed by an id, as appdetails keys its answer by appid."""


class Keyed(RootModel[dict[str, Inner]]):
    """A test payload that is a mapping as a whole, as appdetails keys its answer by appid."""


def test_a_declared_payload_has_no_unknown_fields() -> None:
    """Every field of this payload is declared, so nothing is reported."""
    payload = {"name": "x", "items": [{"price": "5"}], "by_id": {"620": {"price": 1}}}

    assert unknown_fields(Outer.model_validate(payload)) == []


def test_an_unknown_field_is_reported_at_its_path() -> None:
    """A field nothing declares is reported once, at its path, with [] for list items."""
    payload = {
        "name": "x",
        "new": 1,
        "items": [{"price": "5", "extra": {"a": 1}}, {"extra": 2}],
        "by_id": {"620": {"odd": True}},
    }

    assert unknown_fields(Outer.model_validate(payload)) == [
        "by_id.*.odd",
        "items[].extra",
        "new",
    ]


def test_unknown_paths_in_a_root_model_have_no_root_prefix() -> None:
    """A root model's unknown fields are named from what it holds, not from pydantic's root."""
    assert unknown_fields(Keyed.model_validate({"620": {"odd": True}})) == ["*.odd"]


def test_an_unknown_field_with_an_empty_value_is_not_reported() -> None:
    """Steam sends empty placeholders; like the notebooks, the report skips them."""
    payload: dict[str, object] = {"name": "x", "a": None, "b": [], "c": {}}

    assert unknown_fields(Outer.model_validate(payload)) == []


def test_an_unknown_false_or_zero_is_reported() -> None:
    """False, 0 and "" carry information, so an undeclared one is reported."""
    payload = {"name": "x", "flag": False, "count": 0, "text": ""}

    assert unknown_fields(Outer.model_validate(payload)) == ["count", "flag", "text"]


def test_int64_strings_become_ints() -> None:
    """Steam sends int64 values such as prices as strings; the models read them as ints."""
    payload = Outer.model_validate({"name": "x", "items": [{"price": "1999"}]})

    assert payload.items[0].price == 1999


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        (
            '{"items": [{"price": "secret-1"}, 5]}',
            "items.0.price: int_parsing; items.1: model_type",
        ),
        ('{"name": "secret-2"', "answer: json_invalid"),
    ],
)
def test_invalid_fields_tells_the_place_and_the_type(payload: str, expected: str) -> None:
    """A refused answer is told by where it failed and how, never by a value it holds."""
    with pytest.raises(ValidationError) as refusal:
        Outer.model_validate_json(payload)

    assert invalid_fields(refusal.value) == expected
