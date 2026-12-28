"""Tests for the name an app shows."""

from typing import TYPE_CHECKING

from sqlalchemy import insert, select

from steam_manager.db.app_names import app_name
from steam_manager.db.schema.app_info import AppInfo
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.library import OwnedGame
from tests.steam_manager._database import first_opened

if TYPE_CHECKING:
    from pathlib import Path


def test_an_app_takes_the_first_name_known(tmp_path: Path) -> None:
    """The store's name comes first, then the library's, then app info's; an app can have none."""
    told = {"name": "Client", "missing_token": False, "contents": "{}"}
    with first_opened(tmp_path / "steam.sqlite") as engine, engine.begin() as connection:
        connection.execute(insert(App), [{"appid": appid, "name": None} for appid in (20, 30, 40)])
        connection.execute(insert(App).values(appid=10, name="Store"))
        for appid in (10, 20):
            connection.execute(insert(OwnedGame).values(appid=appid, library_name="Library"))
        connection.execute(insert(AppInfo), [{"appid": appid, **told} for appid in (10, 20, 30)])

        named = connection.execute(
            select(App.appid, app_name(App.name, App.appid)).order_by(App.appid)
        ).all()

    assert named == [(10, "Store"), (20, "Library"), (30, "Client"), (40, None)]
