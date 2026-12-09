"""Tests for what the tracking statuses and the custom lists share."""

from typing import TYPE_CHECKING

import pytest
from sqlalchemy import insert

from steam_manager.db.schema.apps import App
from steam_manager.organize.common import clean_name, unknown_apps

if TYPE_CHECKING:
    from sqlalchemy import Engine


def test_a_name_loses_its_surrounding_spaces() -> None:
    """A name is kept as typed, but for the spaces around it."""
    assert clean_name("  Co-op games ", "custom list") == "Co-op games"


def test_a_name_must_not_be_empty() -> None:
    """A name of spaces alone is no name, and the error says what needs one."""
    with pytest.raises(ValueError, match=r"^a custom list needs a name$"):
        clean_name("   ", "custom list")


def test_unknown_apps_are_those_no_sync_fetched(engine: Engine) -> None:
    """An app without a row in the database is unknown, each named once and in order."""
    with engine.begin() as connection:
        connection.execute(insert(App), [{"appid": 620, "name": "Portal 2"}])

    assert unknown_apps(engine, [999, 620, 440, 999]) == [440, 999]
