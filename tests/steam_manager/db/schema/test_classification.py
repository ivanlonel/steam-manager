"""Tests for the tables that classify apps, compared with the notebook's."""

from contextlib import closing
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import exc, insert, select

from steam_manager.db.schema import SteamBase
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.classification import AppCompatibilityTest
from tests.steam_manager.db.schema._notebook import build, describe, differences

if TYPE_CHECKING:
    from sqlalchemy import Engine

DEVICES = ("steam_deck", "steam_os", "steam_machine", "steam_frame")
"""The devices Steam reports compatibility results for."""

CLASSIFICATION_TABLES: Final = (
    "app_category",
    "app_tag",
    "app_genre",
    "app_language",
    "app_content_descriptor",
    "app_interactive_element",
    "app_rating_descriptor",
    "app_document",
    "app_manufacturer",
)
"""The classification tables the notebook has."""


@pytest.mark.parametrize("table", CLASSIFICATION_TABLES)
def test_a_classification_table_matches_the_notebook(table: str) -> None:
    """Each has the notebook's columns, its composite key and its references."""
    assert differences(table) == []


def test_compatibility_results_are_keyed_by_app_device_and_place() -> None:
    """With no notebook table to compare it with, its key, layout and parent are pinned here."""
    with closing(build(SteamBase.metadata)) as connection:
        lines = describe(connection, "app_compatibility_test")

    assert sorted(line for line in lines if " #" in line and " pk=0 " not in line) == [
        "app_compatibility_test.appid #0: INTEGER notnull=1 pk=1 default=None hidden=0",
        "app_compatibility_test.device #1: TEXT notnull=1 pk=2 default=None hidden=0",
        "app_compatibility_test.position #2: INTEGER notnull=1 pk=3 default=None hidden=0",
    ]
    assert "app_compatibility_test: strict=1 without_rowid=1" in lines
    assert [line for line in lines if " foreign key " in line] == [
        "app_compatibility_test foreign key (appid) -> app (appid)"
    ]


def test_compatibility_results_keep_their_device_and_order(steam_tables: Engine) -> None:
    """Each device's results are stored apart, in the order Steam lists them."""
    results = [
        {"appid": 620, "device": device, "position": position, "display_type": 4 - position}
        for device in DEVICES
        for position in (0, 1)
    ]
    with steam_tables.begin() as connection:
        connection.execute(insert(App), [{"appid": 620}])
        connection.execute(insert(AppCompatibilityTest), results)

        stored = connection.execute(
            select(
                AppCompatibilityTest.device,
                AppCompatibilityTest.position,
                AppCompatibilityTest.display_type,
            ).order_by(AppCompatibilityTest.device, AppCompatibilityTest.position)
        ).all()

    assert [tuple(row) for row in stored] == sorted(
        (result["device"], result["position"], result["display_type"]) for result in results
    )


def test_an_unknown_device_is_refused(steam_tables: Engine) -> None:
    """A device Steam adds later fails loudly, not stored under a name no view reads."""
    with steam_tables.begin() as connection:
        connection.execute(insert(App), [{"appid": 620}])

    with (
        pytest.raises(exc.IntegrityError, match="CHECK constraint failed"),
        steam_tables.begin() as connection,
    ):
        connection.execute(
            insert(AppCompatibilityTest), [{"appid": 620, "device": "steam_phone", "position": 0}]
        )
