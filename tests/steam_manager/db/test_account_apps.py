"""Tests for the account apps' queries."""

from typing import TYPE_CHECKING

from steam_manager.db.account_apps import ACCOUNT_APPS, ACCOUNT_SELECTS
from tests.steam_manager._database import first_opened

if TYPE_CHECKING:
    from pathlib import Path


def test_account_apps_come_from_every_list_each_once(tmp_path: Path) -> None:
    """An app on two lists counts once, one no sync has fetched too, and no other app does."""
    with first_opened(tmp_path / "steam.sqlite") as engine, engine.begin() as connection:
        for statement in (
            "INSERT INTO app (appid) VALUES (10), (20), (30), (40), (50)",
            "INSERT INTO wishlist_item (appid, position) VALUES (10, 1)",
            "INSERT INTO followed_app (appid) VALUES (10), (20)",
            "INSERT INTO owned_game (appid) VALUES (30)",
            "INSERT INTO ignored_app (appid) VALUES (40)",
            "INSERT INTO tracked_app VALUES (60, 'backlog', '2026-12-17')",
            "INSERT INTO custom_list VALUES ('Later')",
            "INSERT INTO custom_list_app (custom_list, appid) VALUES ('Later', 70)",
        ):
            connection.exec_driver_sql(statement)

        each = [sorted(connection.scalars(query)) for query in ACCOUNT_SELECTS]
        together = sorted(connection.scalars(ACCOUNT_APPS))

    assert each == [[10], [10, 20], [30], [40], [60], [70]]
    assert together == [10, 20, 30, 40, 60, 70]
