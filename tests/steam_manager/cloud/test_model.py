"""Tests for what the cloud copies share."""

import pytest
from pydantic import ValidationError

from steam_manager.cloud.model import CellKind, CloudCopy, Column, Held, Names, Platform


def test_a_copy_keeps_only_what_it_declares() -> None:
    """A copy names its platform, its place and its preset; anything else in it is refused."""
    copy = CloudCopy(platform=Platform.NOTION, target="0f" * 16, preset="Tracked")

    assert (copy.table, copy.columns) == ("", ())
    with pytest.raises(ValidationError, match="extra_forbidden"):
        CloudCopy.model_validate({**copy.model_dump(), "token": "secret-notion"})


def test_held_holds_by_name_alone_when_untyped() -> None:
    """A copy whose columns have no type holds a column by name; a typed one by its kind too."""
    price = Column("price", CellKind.NUMBER)
    none = Names((), ())

    assert Held({"price": None}, none, [], typed=False).holds(price)
    assert not Held({"price": None}, none, []).holds(price)
    assert Held({"price": CellKind.NUMBER}, none, []).holds(price)
    assert not Held({}, none, [], typed=False).holds(price)
