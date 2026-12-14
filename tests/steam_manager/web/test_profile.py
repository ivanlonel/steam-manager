"""Tests for the Profile page: a profile's folder, settings, sign-in and keys."""

from datetime import timedelta
from typing import TYPE_CHECKING, Any, Final

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.schema import CreateView

from steam_manager.answers import Kind
from steam_manager.db.engine import BUSY
from steam_manager.db.reports import reports
from steam_manager.profiles import (
    DATABASE_FILE,
    SETTINGS_FILE,
    Settings,
    read_settings,
    save_settings,
)
from steam_manager.web.app import make_web_app
from tests.steam_manager._locks import write_locked
from tests.steam_manager.web.conftest import (
    LOCAL,
    STEAMID,
    waiting_writer,
    web_context,
    web_profile,
)

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from steam_manager.web.common import WebProfile

SAVED: Final = "Saved the settings."
"""What a settings save says."""
FORM: Final = {"home_country": "BR", "fallback_countries": "US", "language": "english"}
"""The settings form as the page sends the profile's own settings, its boxes unticked."""


def save(client: TestClient, fields: Mapping[str, object]) -> tuple[int, dict[str, Any]]:
    """
    Send the settings form, as the Profile page does.

    :param client: The client.
    :param fields: The form's fields.
    :return: The answer's status and body.
    """
    answer = client.post(f"/p/{STEAMID}/settings", json=fields, headers={"Origin": LOCAL})
    return answer.status_code, answer.json()


def view_sql(profile: WebProfile, name: str) -> str:
    """
    Read the SQL a view of the profile's database was written with.

    :param profile: The profile.
    :param name: The view.
    :return: Its SQL.
    """
    with profile.reader.connect() as connection:
        found = text("SELECT sql FROM sqlite_schema WHERE type = 'view' AND name = :name")
        return str(connection.execute(found, {"name": name}).scalar_one())


def test_profile_page_shows_settings_and_status(client: TestClient, profile: WebProfile) -> None:
    """The page shows the folder, whether it is signed in and asks IGDB and IsThereAnyDeal."""
    page = client.get(f"/p/{STEAMID}/profile").text

    assert str(profile.folder) in page
    for line in ("Signed in: no", "IGDB: off", "IsThereAnyDeal: off"):
        assert f"<li>{line}</li>" in page
    assert 'name="home_country" value="BR"' in page
    assert 'name="fallback_countries" value="US"' in page
    assert '<option value="english" selected>' in page
    assert 'name="max_age:store_item" value="" placeholder="P1D"' in page
    assert 'name="max_age:listing" value="" placeholder="P7D"' in page


def test_settings_save_normalizes_and_keeps_columns(
    client: TestClient, profile: WebProfile
) -> None:
    """The settings are saved as profile add writes them; the columns chosen stay."""
    columns: frozendict[str, tuple[str, ...]] = frozendict({"v_games": ("appid", "name")})
    before = read_settings(profile.folder)
    save_settings(
        profile.folder, before.model_copy(update={"columns": columns, "augmented_steam": True})
    )
    fields = {
        "home_country": " gb ",
        "fallback_countries": "us, de",
        "language": "german",
        "itad": "on",
        "max_age:store_item": "PT12H",
    }

    assert save(client, fields) == (200, {"message": SAVED})

    assert read_settings(profile.folder) == Settings(
        steamid=STEAMID,
        home_country="GB",
        fallback_countries=("US", "DE"),
        language="german",
        itad=True,
        max_ages=frozendict({Kind.STORE_ITEM: timedelta(hours=12)}),
        columns=columns,
    )
    assert 'name="home_country" value="GB"' in client.get(f"/p/{STEAMID}/profile").text


def test_an_empty_max_age_takes_the_default(client: TestClient, profile: WebProfile) -> None:
    """A maximum age left empty is the default again: the kind leaves the settings."""
    own = frozendict({Kind.STORE_ITEM: timedelta(hours=12)})
    save_settings(
        profile.folder, read_settings(profile.folder).model_copy(update={"max_ages": own})
    )

    assert save(client, FORM | {"max_age:store_item": " "}) == (200, {"message": SAVED})

    assert read_settings(profile.folder).max_ages == {}


@pytest.mark.parametrize(
    ("field", "value", "named"),
    [
        ("home_country", "B", "home_country: "),
        ("language", "klingon", "language: "),
        ("max_age:store_item", "soon", "max_ages.store_item: "),
    ],
)
def test_invalid_settings_name_the_field_and_save_nothing(
    client: TestClient, profile: WebProfile, field: str, value: str, named: str
) -> None:
    """A setting that isn't valid is named, and the file stays as it was."""
    before = (profile.folder / SETTINGS_FILE).read_bytes()

    status, answer = save(client, FORM | {field: value})

    assert status == 400
    assert answer["error"].startswith(named)
    assert (profile.folder / SETTINGS_FILE).read_bytes() == before


def test_a_new_home_country_rewrites_the_views(client: TestClient, profile: WebProfile) -> None:
    """The views and the grids show the new home country's prices once it is saved."""
    assert client.get(f"/p/{STEAMID}/rows/v_games").json()["data"][0]["price"] == 33.99

    assert save(client, FORM | {"home_country": "GB"}) == (200, {"message": SAVED})

    built = CreateView(reports(home_country="GB")["v_games"], "v_games")
    assert view_sql(profile, "v_games") == str(built.compile(dialect=profile.reader.dialect))
    assert client.get(f"/p/{STEAMID}/rows/v_games").json()["data"][0]["price"] is None
    assert "<span>(GB)</span>" in client.get(f"/p/{STEAMID}/grid/v_games").text


def test_a_new_home_country_while_locked_saves_nothing(tmp_path: Path) -> None:
    """While another program holds the write lock, a new home country is refused, unsaved."""
    profile = web_profile(tmp_path)
    path = profile.folder / DATABASE_FILE
    busy = waiting_writer(profile)
    before = ((profile.folder / SETTINGS_FILE).read_bytes(), view_sql(profile, "v_games"))
    app = make_web_app([busy], web_context(tmp_path))
    try:
        with TestClient(app, base_url=LOCAL) as client, write_locked(path):
            assert save(client, FORM | {"home_country": "GB"}) == (409, {"error": BUSY})

        after = ((profile.folder / SETTINGS_FILE).read_bytes(), view_sql(profile, "v_games"))
        assert after == before
    finally:
        busy.close()
        profile.writer.dispose()


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("settings", ["secret-1"]),
        ("settings", {"home_country": ["secret-1"]}),
        ("organize", {"action": "clear-status", "appids": "secret-1"}),
    ],
)
def test_a_body_the_server_cant_read_answers_400_without_its_input(
    client: TestClient, path: str, body: object
) -> None:
    """A body of the wrong shape is refused with each field's problem, never what was sent."""
    answer = client.post(f"/p/{STEAMID}/{path}", json=body, headers={"Origin": LOCAL})

    assert answer.status_code == 400
    assert answer.json()["error"].startswith("body")
    assert "secret-1" not in answer.text
