"""Tests for the presets the browser saves, opens, renames and deletes."""

import re
import threading
import time
from typing import TYPE_CHECKING, Any, Final

import pytest

from steam_manager.cloud.model import CloudCopy, Platform
from steam_manager.presets import ChartPreset, GridPreset, Ranking
from steam_manager.profiles import SETTINGS_FILE, keep_copy, read_settings, save_settings
from steam_manager.web import presets as web_presets
from tests.steam_manager.web.conftest import STEAMID, grid_config, sent

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    import httpx2
    from fastapi.testclient import TestClient

    from steam_manager.profiles import Settings
    from steam_manager.web.common import WebProfile

GRID: Final = f"/p/{STEAMID}/grid/v_games"
"""The games' grid."""
SHORT: Final[Mapping[str, Any]] = {
    "where": "appid > 0",
    "order": "name",
    "columns": ["name", "appid"],
}
"""A preset of the games' grid, as a page sends it."""
MARKUP: Final = "A&B + 100% <\"#\"> 'x'"
"""A name holding what an address or a page could misread."""


def post(client: TestClient, route: str, **body: object) -> httpx2.Response:
    """
    Send a preset's change, as the menu does.

    :param client: The client.
    :param route: ``save``, ``rename`` or ``delete``.
    :param body: The fields; ``kind`` and ``report`` default to the games' grid.
    :return: The answer.
    """
    return sent(client, f"presets/{route}", {"kind": "grid", "report": "v_games", **body})


def saved(profile: WebProfile, report: str = "v_games") -> Mapping[str, GridPreset]:
    """
    Read a grid's presets from the profile's settings.

    :param profile: The profile.
    :param report: The grid.
    :return: Its presets, by name.
    """
    return read_settings(profile.folder).grid_presets.get(report, {})


def settings_text(profile: WebProfile) -> str:
    """
    Read the profile's settings file as it is.

    :param profile: The profile.
    :return: Its text.
    """
    return (profile.folder / SETTINGS_FILE).read_text(encoding="utf-8")


def shown(config: Mapping[str, Any]) -> list[str]:
    """
    List the columns a grid page shows, in order.

    :param config: The page's configuration.
    :return: The shown columns' names.
    """
    return [column["name"] for column in config["columns"] if column["shown"]]


def test_a_saved_preset_opens_as_it_was_saved(client: TestClient, profile: WebProfile) -> None:
    """Saved, a preset opens with its filter, order and columns, and the page isn't changed."""
    answer = post(client, "save", name="Short", preset=SHORT)

    assert answer.json() == {"go": f"{GRID}?preset=Short"}
    assert saved(profile) == {
        "Short": GridPreset(where="appid > 0", order="name", columns=("name", "appid"))
    }
    page = client.get(GRID, params={"preset": "short"}).text
    config = grid_config(page)
    assert (config["where"], config["order"], config["preset"]) == ("appid > 0", "name", "Short")
    assert shown(config) == ["name", "appid"]
    assert "Preset: Short</summary>" in page


def test_a_grid_shows_a_presets_columns_in_any_case(client: TestClient) -> None:
    """A column is found in any case, as an export finds it: shown once, and not called gone."""
    preset = {**SHORT, "columns": ["APPID", "Name", "appid"]}
    post(client, "save", name="Capitals", preset=preset)

    page = client.get(GRID, params={"preset": "Capitals"}).text

    assert shown(grid_config(page)) == ["appid", "name"]
    assert "has no column" not in page
    assert "Preset: Capitals</summary>" in page


@pytest.mark.parametrize(
    "address",
    [{"where": "appid > 1"}, {"order": "appid"}, {"columns": ["appid"]}],
)
def test_the_address_wins_over_the_preset(
    client: TestClient, profile: WebProfile, address: Mapping[str, Any]
) -> None:
    """A filter, order or columns in the address win over the preset's; the page says so."""
    post(client, "save", name="Short", preset=SHORT)
    before = settings_text(profile)

    page = client.get(GRID, params={"preset": "Short", **address}).text

    config = grid_config(page)
    assert config["where"] == address.get("where", "appid > 0")
    assert config["order"] == address.get("order", "name")
    assert shown(config)[: len(address.get("columns", SHORT["columns"]))] == address.get(
        "columns", SHORT["columns"]
    )
    assert "Preset: Short (changed)</summary>" in page
    assert settings_text(profile) == before


def test_the_menu_lists_the_built_in_presets_then_the_users(
    client: TestClient,
) -> None:
    """The menu links each built-in preset, then each of the user's, and no preset."""
    post(client, "save", name="Short", preset=SHORT)

    page = client.get(GRID).text

    links = [
        f'href="{GRID}?preset={name}"'
        for name in ("Followed", "Ignored", "Owned", "Tracked", "Short")
    ]
    places = [page.index(link) for link in links]
    assert places == sorted(places)
    assert f'href="{GRID}"' in page
    assert "<summary>Preset</summary>" in page


def test_save_replaces_the_open_preset(client: TestClient, profile: WebProfile) -> None:
    """Save puts what the page shows in the open preset, asking nothing."""
    post(client, "save", name="Short", preset=SHORT)

    answer = post(client, "save", name="short", preset={"where": "appid > 1"}, replace=True)

    assert answer.json() == {"go": f"{GRID}?preset=Short"}
    assert saved(profile) == {"Short": GridPreset(where="appid > 1")}


def test_save_as_a_name_taken_asks_first(client: TestClient, profile: WebProfile) -> None:
    """Save as a name another preset has, in any case, asks before it replaces that one."""
    post(client, "save", name="Short", preset=SHORT)

    asked = post(client, "save", name=" SHORT ", preset={"where": "appid > 1"})

    assert asked.json() == {"question": "Replace the preset Short?"}
    assert saved(profile)["Short"].where == "appid > 0"
    answer = post(client, "save", name=" SHORT ", preset={"where": "appid > 1"}, apply=True)
    assert answer.json() == {"go": f"{GRID}?preset=SHORT"}
    assert saved(profile) == {"SHORT": GridPreset(where="appid > 1")}


def test_rename_moves_the_preset(client: TestClient, profile: WebProfile) -> None:
    """A preset renamed opens by its new name only; its own name in other capitals is allowed."""
    post(client, "save", name="Short", preset=SHORT)

    assert post(client, "rename", name="Short", new="Long").json() == {"go": f"{GRID}?preset=Long"}
    assert post(client, "rename", name="Long", new="LONG").json() == {"go": f"{GRID}?preset=LONG"}

    assert list(saved(profile)) == ["LONG"]
    assert client.get(GRID, params={"preset": "Short"}).status_code == 404


def test_delete_takes_the_preset_and_its_grid_away(
    client: TestClient, profile: WebProfile
) -> None:
    """A deleted preset leaves the file, and so does a grid left without one."""
    before = settings_text(profile)
    post(client, "save", name="Short", preset=SHORT)

    assert post(client, "delete", name="short", apply=True).json() == {"go": GRID}

    assert settings_text(profile) == before


def exporting(profile: WebProfile, copies: Mapping[str, str]) -> None:
    """
    Give the profile cloud copies.

    :param profile: The profile.
    :param copies: The preset each takes its apps and columns from, by the copy's name.
    """
    for name, preset in copies.items():
        copy = CloudCopy(platform=Platform.NOTION, target="0f" * 16, preset=preset)
        keep_copy(profile.folder, name, copy)


@pytest.mark.parametrize(
    ("copies", "then"),
    [
        ({}, ""),
        (
            {"Games": "Couch"},
            " The cloud copy Games exports it: give it another preset before its next export.",
        ),
        (
            {"Games": "couch ", "Phone": "Couch", "Wall": "COUCH"},
            (
                " The cloud copies Games, Phone and Wall export it: give them another preset "
                "before their next export."
            ),
        ),
    ],
    ids=["none", "one", "three"],
)
def test_delete_asks_first_naming_the_copies(
    client: TestClient, profile: WebProfile, copies: Mapping[str, str], then: str
) -> None:
    """A deletion says which cloud copies lose their preset, and waits for the user to agree."""
    post(client, "save", name="Couch", preset=SHORT)
    exporting(profile, {"Other": "Tracked", **copies})

    asked = post(client, "delete", name="couch").json()
    kept = list(saved(profile))
    answer = post(client, "delete", name="couch", apply=True).json()

    assert asked == {"question": f"Delete the preset Couch?{then}"}
    assert kept == ["Couch"]
    assert answer == {"go": GRID}
    assert saved(profile) == {}


@pytest.mark.parametrize(
    "change",
    [
        {"report": "v_wishlist", "preset": SHORT},
        {"kind": "chart", "preset": {"kind": "bar"}},
    ],
    ids=["another grid's", "a chart's"],
)
def test_deleting_what_no_copy_exports_names_none(
    client: TestClient, profile: WebProfile, change: Mapping[str, object]
) -> None:
    """A copy exports a preset of the games' grid alone, whatever others share its name."""
    exporting(profile, {"Games": "Couch"})
    post(client, "save", name="Couch", **change)
    which = {name: value for name, value in change.items() if name != "preset"}

    asked = post(client, "delete", name="Couch", **which).json()

    assert asked == {"question": "Delete the preset Couch?"}


def test_renaming_a_preset_renames_it_in_the_cloud_copies(
    client: TestClient, profile: WebProfile
) -> None:
    """A copy follows its preset of the games' new name, and no other grid's or another's."""
    exporting(profile, {"Games": "short ", "Other": "Tracked"})
    for report in ("v_games", "v_wishlist"):
        post(client, "save", report=report, name="Short", preset=SHORT)

    post(client, "rename", report="v_wishlist", name="Short", new="Wished")
    kept = read_settings(profile.folder).cloud_copies
    assert [copy.preset for copy in kept.values()] == ["short ", "Tracked"]

    post(client, "rename", name="Short", new="Brief")
    kept = read_settings(profile.folder).cloud_copies
    assert [copy.preset for copy in kept.values()] == ["Brief", "Tracked"]

    post(client, "delete", name="Brief", apply=True)
    kept = read_settings(profile.folder).cloud_copies
    assert [copy.preset for copy in kept.values()] == ["Brief", "Tracked"]


def test_a_table_the_user_made_has_presets(client: TestClient, profile: WebProfile) -> None:
    """A table the user made keeps presets too, addressed whole."""
    with profile.writer.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE "my?games" (appid INTEGER, label TEXT)')
    grid = f"/p/{STEAMID}/grid/my%3Fgames"

    answer = post(client, "save", report="my?games", name="Mine", preset={"columns": ["label"]})

    assert answer.json() == {"go": f"{grid}?preset=Mine"}
    assert shown(grid_config(client.get(grid, params={"preset": "Mine"}).text)) == ["label"]
    assert saved(profile, "my?games") == {"Mine": GridPreset(columns=("label",))}


@pytest.mark.parametrize(
    ("route", "body", "message"),
    [
        ("save", {"name": "  ", "preset": SHORT}, "a preset needs a name"),
        (
            "save",
            {"name": "a\x1bb", "preset": SHORT},
            "a preset's name can't hold a control character, as 'a\\x1bb' does",
        ),
        (
            "save",
            {"name": "owned", "preset": SHORT},
            "Owned comes with steam-manager: save it under another name",
        ),
        (
            "rename",
            {"name": "Short", "new": "OWNED"},
            "Owned comes with steam-manager: save it under another name",
        ),
        (
            "rename",
            {"name": "Owned", "new": "Mine"},
            "Owned comes with steam-manager, so it stays as it is",
        ),
        ("delete", {"name": "owned"}, "Owned comes with steam-manager, so it stays as it is"),
        ("rename", {"name": "Short", "new": " long "}, "v_games has a preset 'Long' already"),
        (
            "save",
            {"name": "Mine", "preset": {"where": "1); DELETE FROM app; --"}},
            "the filter closes",
        ),
        (
            "save",
            {"name": "Mine", "preset": {"order": "name; DELETE FROM app"}},
            "the order holds",
        ),
        ("save", {"name": "Mine", "preset": {"by": "name"}}, "body.preset.by: Extra inputs"),
        (
            "save",
            {"kind": "ranking", "report": "v_wishlist", "name": "Mine", "preset": {"where": ""}},
            "body.preset.by: Field required; body.preset.where: Extra inputs",
        ),
        (
            "save",
            {"kind": "ranking", "report": "v_wishlist", "name": "Mine", "preset": {"by": "a; b"}},
            "the order holds",
        ),
        (
            "save",
            {"kind": "chart", "name": "Mine", "preset": {"kind": "bar", "where": "1)"}},
            "the filter closes",
        ),
    ],
)
def test_a_refused_change_keeps_the_file(  # pylint: disable=too-many-arguments,too-many-positional-arguments  # pytest passes them by name
    client: TestClient,
    profile: WebProfile,
    route: str,
    body: Mapping[str, object],
    message: str,
) -> None:
    """A name that can't be kept, a built-in one, one taken, or SQL refused, changes nothing."""
    post(client, "save", name="Short", preset=SHORT)
    post(client, "save", name="Long", preset=SHORT)
    before = settings_text(profile)

    answer = post(client, route, **body)

    assert answer.status_code == 400
    assert answer.json()["error"].startswith(message)
    assert settings_text(profile) == before


@pytest.mark.parametrize(
    ("route", "body"),
    [
        ("save", {"name": "Gone", "preset": SHORT, "replace": True}),
        ("rename", {"name": "Gone", "new": "Back"}),
        ("delete", {"name": "Gone"}),
    ],
)
def test_a_preset_gone_is_named(
    client: TestClient, profile: WebProfile, route: str, body: Mapping[str, object]
) -> None:
    """A preset gone, as one deleted in another tab, answers 404; its page opens from the rest."""
    post(client, "save", name="Short", preset=SHORT)
    before = settings_text(profile)

    answer = post(client, route, **body)

    assert answer.status_code == 404
    assert answer.json() == {"detail": "v_games has no preset 'Gone'; it has: Short"}
    assert settings_text(profile) == before
    opened = client.get(GRID, params={"preset": "Gone", "where": "appid > 5"})
    config = grid_config(opened.text)
    assert (opened.status_code, config["preset"], config["where"]) == (404, None, "appid > 5")
    assert (
        "v_games has no preset &#39;Gone&#39;; it has: Followed, Ignored, Owned, Tracked, Short"
        in opened.text
    )
    assert 'name="preset"' not in opened.text


def test_a_filter_of_several_lines_is_the_same_whatever_ends_them(
    client: TestClient, profile: WebProfile
) -> None:
    """A filter sent with CR LF, as a text box sends it, is saved and compared with LF."""
    post(client, "save", name="Lines", preset={"where": "appid > 0\r\nAND appid < 1000"})

    assert saved(profile)["Lines"].where == "appid > 0\nAND appid < 1000"
    for where in ("appid > 0\nAND appid < 1000", "appid > 0\r\nAND appid < 1000"):
        page = client.get(GRID, params={"preset": "Lines", "where": where}).text
        assert "(changed)" not in page


def test_a_name_with_markup_goes_through_every_route(
    client: TestClient, profile: WebProfile
) -> None:
    """A name holding &, +, %, quotes, # and markup is encoded in addresses, escaped in pages."""
    encoded = "A%26B+%2B+100%25+%3C%22%23%22%3E+%27x%27"

    assert post(client, "save", name=MARKUP, preset=SHORT).json() == {
        "go": f"{GRID}?preset={encoded}"
    }
    page = client.get(f"{GRID}?preset={encoded}").text
    assert "Preset: A&amp;B + 100% &lt;&#34;#&#34;&gt; &#39;x&#39;</summary>" in page
    assert f'href="{GRID}?preset={encoded}"' in page
    assert grid_config(page)["preset"] == MARKUP
    renamed = post(client, "rename", name=MARKUP, new=f"{MARKUP}!").json()
    assert renamed == {"go": f"{GRID}?preset={encoded}%21"}
    assert post(client, "delete", name=f"{MARKUP}!", apply=True).json() == {"go": GRID}
    assert saved(profile) == {}


def test_what_a_preset_names_that_is_gone_is_said(client: TestClient, profile: WebProfile) -> None:
    """A column the grid no longer has is left out and named, as is one its filter names."""
    gone = GridPreset(where='"gone" > 0', columns=("name", "gone", "appid"))
    settings = read_settings(profile.folder)
    save_settings(
        profile.folder,
        settings.model_copy(
            update={"grid_presets": frozendict({"v_games": frozendict({"Old": gone})})}
        ),
    )

    page = client.get(GRID, params={"preset": "Old"}).text

    assert shown(grid_config(page)) == ["name", "appid"]
    assert "v_games has no column &#39;gone&#39;, which the preset shows." in page
    assert "The preset&#39;s filter or order: no such column: &#34;gone&#34;." in page


def test_two_saves_at_once_keep_both(
    client: TestClient, profile: WebProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two presets saved at the same time are both kept."""

    def slow(folder: Path) -> Settings:
        time.sleep(0.2)
        return read_settings(folder)

    monkeypatch.setattr(web_presets, "read_settings", slow)
    saves = [
        threading.Thread(
            target=post, args=(client, "save"), kwargs={"name": name, "preset": SHORT}
        )
        for name in ("One", "Two")
    ]
    for each in saves:
        each.start()
    for each in saves:
        each.join()

    assert sorted(saved(profile)) == ["One", "Two"]


def test_a_ranking_preset_is_kept_for_the_wishlist_alone(
    client: TestClient, profile: WebProfile
) -> None:
    """Only the wishlist is ranked: a ranking preset of another report, no page would show."""
    before = settings_text(profile)

    answer = post(client, "save", kind="ranking", name="By id", preset={"by": "appid"})

    assert (answer.status_code, answer.json()) == (
        400,
        {"error": "a ranking orders the wishlist: v_games keeps none"},
    )
    assert settings_text(profile) == before


def test_each_kind_keeps_its_own_presets(client: TestClient, profile: WebProfile) -> None:
    """A grid's, a chart's and a ranking preset of one name are three: one changed, two stay."""
    wishlist = {"report": "v_wishlist", "name": "Same"}
    for kind, preset in (
        ("grid", SHORT),
        ("chart", {"kind": "bar"}),
        ("ranking", {"by": "appid"}),
    ):
        assert post(client, "save", kind=kind, preset=preset, **wishlist).status_code == 200

    post(client, "save", preset={"where": "appid > 1"}, replace=True, **wishlist)
    post(client, "rename", new="Other", **wishlist)
    post(client, "delete", report="v_wishlist", name="Other", apply=True)

    settings = read_settings(profile.folder)
    assert settings.grid_presets == {}
    assert settings.chart_presets == {"v_wishlist": {"Same": ChartPreset(kind="bar")}}
    assert settings.ranking_presets == {"v_wishlist": {"Same": Ranking(by="appid")}}


def test_enter_in_the_name_box_saves_as(client: TestClient) -> None:
    """Save as is the menu's first button, the one Enter in the Name box submits, before Save."""
    post(client, "save", name="Short", preset=SHORT)

    page = client.get(GRID, params={"preset": "Short"}).text

    menu = page[page.index('<form id="presetting"') :]
    buttons = re.findall(r'<button type="submit" value="([\w-]+)"', menu[: menu.index("</form>")])
    assert buttons == ["save-as", "rename", "save", "delete"]


def test_a_hand_edited_filter_the_grid_refuses_opens_the_page(
    client: TestClient, profile: WebProfile
) -> None:
    """A preset whose filter the grid refuses, as only a hand-edited file holds, opens its page."""
    settings = read_settings(profile.folder)
    bad = GridPreset(where="appid > 0; DELETE FROM app")
    save_settings(
        profile.folder,
        settings.model_copy(
            update={"grid_presets": frozendict({"v_games": frozendict({"Bad": bad})})}
        ),
    )

    answer = client.get(GRID, params={"preset": "Bad"})

    assert answer.status_code == 200
    assert grid_config(answer.text)["where"] == bad.where
