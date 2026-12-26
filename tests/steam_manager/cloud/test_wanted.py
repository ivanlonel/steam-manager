"""Tests for what a cloud copy should hold, read from the profile."""

from datetime import date
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import func, select, update

from steam_manager.browse.grid import DEFAULT_COLUMNS, ColumnKind, GridColumn, grid_columns
from steam_manager.browse.sql import QueryError
from steam_manager.cloud.model import CellKind, CloudError, Column, Names
from steam_manager.cloud.wanted import ALWAYS, cell_kind, read_wanted
from steam_manager.db.reports import reports
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.classification import AppCategory
from steam_manager.db.schema.lookups import Genre, StoreCategory
from steam_manager.organize import custom_lists, statuses
from steam_manager.presets import GridPreset
from steam_manager.profiles import open_profile
from tests.steam_manager._accounts import GABEN
from tests.steam_manager._database import portal_profile

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy import Engine

    from steam_manager.cloud.wanted import Wanted

GAMES: Final = reports(home_country="BR")["v_games"]
"""The report of the games."""
TODAY: Final = date(2026, 12, 19)
"""The day the tests track apps on."""
UNFETCHED: Final = 999_990
"""An app no sync has fetched."""
TRACKED: Final = GridPreset(where="tracking_status IS NOT NULL", order="appid DESC")
"""The apps with a status, the latest first, in the grid's default columns."""
ALWAYS_NAMES: Final = tuple(column.name for column in ALWAYS)
"""The columns every copy holds."""


@pytest.fixture(name="games")
def games_fixture(tmp_path: Path) -> Iterator[Engine]:
    """
    Open a profile with Portal 2's store item, tracking it and an app no sync has fetched.

    :param tmp_path: Where the profile goes.
    :yield: Its database.
    """
    with open_profile(portal_profile(tmp_path, GABEN)) as opened:
        statuses.give(opened.engine, "playing", [620], TODAY)
        statuses.give(opened.engine, "backlog", [UNFETCHED], TODAY)
        custom_lists.create(opened.engine, "Empty")
        custom_lists.create(opened.engine, "Co-op")
        custom_lists.add(opened.engine, "Co-op", [620])
        yield opened.engine


def wanted(engine: Engine, preset: GridPreset = TRACKED, *, most: int = 10) -> Wanted:
    """
    Read what a copy of a preset should hold.

    :param engine: The profile database.
    :param preset: The preset.
    :param most: The apps the platform holds.
    :return: What it should hold.
    """
    return read_wanted(engine, GAMES, preset, most=most)


def test_every_date_and_link_column_of_v_games_is_known(games: Engine) -> None:
    """A column's name tells a date or a link, so a new column that reads as one is looked at."""
    kinds = {
        column.name: cell_kind(column) for column in grid_columns(games, "v_games", report=GAMES)
    }

    assert {name for name, kind in kinds.items() if kind is CellKind.DATE} == {
        "achievements_cache_time",
        "first_deck_playtime",
        "first_linux_playtime",
        "first_mac_playtime",
        "first_playtime",
        "first_windows_playtime",
        "free_to_keep_ends",
        "free_weekend_end",
        "free_weekend_start",
        "histogram_end_date",
        "histogram_start_date",
        "itad_low_at",
        "last_deck_playtime",
        "last_linux_playtime",
        "last_mac_playtime",
        "last_playtime",
        "last_windows_playtime",
        "license_date",
        "linux_release_date",
        "mac_release_date",
        "offer_fetched_at",
        "offer_home_fetched_at",
        "original_release_date",
        "original_steam_release_date",
        "price_fetched_at",
        "public_branch_time_updated",
        "release_from_early_access_date",
        "steam_release_date",
        "tracking_status_changed",
        "wishlist_date_added",
    }
    assert {name for name, kind in kinds.items() if kind is CellKind.LINK} == {
        "ai_generation_service_url",
        "health_warning_url",
        "hltb_url",
        "itad_best_url",
        "metacritic_url",
        "metacritic_user_url",
        "online_manual_url",
        "opencritic_url",
        "privacy_policy_url",
        "stats_url",
        "steam_deck_blog_url",
        "website",
        "wsgf_url",
    }


@pytest.mark.parametrize(
    ("name", "kind", "cell"),
    [
        ("review_count", ColumnKind.NUMBER, CellKind.NUMBER),
        ("owned", ColumnKind.FLAG, CellKind.FLAG),
        ("tags", ColumnKind.LIST, CellKind.NAMES),
        ("img_icon_url", ColumnKind.TEXT, CellKind.TEXT),
        ("formatted_final_price", ColumnKind.TEXT, CellKind.TEXT),
        ("free_to_keep_ends", ColumnKind.NUMBER, CellKind.NUMBER),
    ],
)
def test_cell_kind_follows_the_column(name: str, kind: ColumnKind, cell: CellKind) -> None:
    """Numbers, flags and lists are their own kinds; only text can be a date or a link."""
    assert cell_kind(GridColumn(name, kind)) is cell


def test_a_copy_always_holds_its_own_columns(games: Engine) -> None:
    """The columns an import reads come first, whatever the preset shows, and each once."""
    preset = TRACKED.model_copy(update={"columns": ("price", "APPID", "price")})

    found = wanted(games, preset)

    assert found.columns == (*ALWAYS, Column("price", CellKind.NUMBER))
    assert [(column.name, str(column.kind)) for column in ALWAYS] == [
        ("name", "title"),
        ("appid", "number"),
        ("tracking_status", "choice"),
        ("tracking_status_changed", "date"),
        ("custom_lists", "names"),
        ("store_page", "link"),
    ]
    assert not found.missing


def test_a_preset_without_columns_sends_the_grids_defaults(games: Engine) -> None:
    """A copy isn't given every column of the report, only those the grid would show."""
    found = wanted(games)

    assert [column.name for column in found.columns] == [
        *ALWAYS_NAMES,
        *(name for name in DEFAULT_COLUMNS["v_games"] if name not in ALWAYS_NAMES),
    ]


def test_a_column_the_report_lacks_is_missing(games: Engine) -> None:
    """A column a later release dropped is left out and told, once."""
    preset = TRACKED.model_copy(update={"columns": ("gone", "owned", "gone")})

    found = wanted(games, preset)

    assert [column.name for column in found.columns] == [*ALWAYS_NAMES, "owned"]
    assert found.missing == ["gone"]


def test_unused_statuses_and_empty_lists_are_wanted(games: Engine) -> None:
    """Every status, in the user's order, and every list, those no app has included."""
    statuses.move(games, "played", up=True)
    statuses.move(games, "played", up=True)

    assert wanted(games).names == Names(
        ("played", "backlog", "playing", "dropped", "on-hold"), ("Co-op", "Empty")
    )


def test_each_value_is_of_its_kind(games: Engine) -> None:
    """Numbers, flags, names, dates and links each come as the copy takes them."""
    with games.begin() as connection:
        for genreid, name in {1: "Action", 25: "Adventure"}.items():
            named = update(Genre).where(Genre.genreid == genreid).values(name=name)
            assert connection.execute(named).rowcount == 1
    columns = ("owned", "steam_release_date", "genres", "tags")

    row = wanted(games, TRACKED.model_copy(update={"columns": columns})).rows[620]

    assert row.values["name"] == "Portal 2"
    assert row.values["appid"] == 620
    assert row.values["tracking_status"] == "playing"
    assert row.values["tracking_status_changed"] == "2026-12-19"
    assert row.values["custom_lists"] == ("Co-op",)
    assert row.values["store_page"] == "https://store.steampowered.com/app/620/"
    assert row.values["owned"] is False
    assert row.values["steam_release_date"] == "2011-04-19"
    assert row.values["genres"] == ("Action", "Adventure")
    assert row.values["tags"] == ()


def test_a_tracked_app_no_sync_fetched_is_wanted(games: Engine) -> None:
    """An app the store hasn't described yet goes with what the user said of it."""
    row = wanted(games).rows[UNFETCHED]

    assert row.values["name"] is None
    assert (row.values["tracking_status"], row.values["custom_lists"]) == ("backlog", ())
    assert row.cover is None


def test_rows_follow_the_presets_order(games: Engine) -> None:
    """The rows are the filter's, in the preset's order."""
    ascending = TRACKED.model_copy(update={"order": "appid"})

    assert list(wanted(games).rows) == [UNFETCHED, 620]
    assert list(wanted(games, ascending).rows) == [620, UNFETCHED]
    assert not wanted(games, GridPreset(where="appid < 0")).rows


def test_the_cover_is_the_header_image(games: Engine) -> None:
    """The cover is the header on Steam's server, under the app whose images the store shows."""
    path = "https://shared.akamai.steamstatic.com/store_item_assets/steam/apps"
    file = "faffc0f560786e2f05104a8d2fac837c6969bf13/header.jpg"
    assert wanted(games).rows[620].cover == f"{path}/620/{file}"

    with games.begin() as connection:
        connection.execute(update(App).where(App.appid == 620).values(assets_appid=400))

    assert wanted(games).rows[620].cover == f"{path}/400/{file}"


def test_more_apps_than_the_platform_holds_are_refused(games: Engine) -> None:
    """The apps are counted before any is read, so a whole catalog is refused at once."""
    with pytest.raises(CloudError) as caught:
        wanted(games, most=1)

    assert str(caught.value) == "the preset keeps 2 apps, and a copy holds at most 1"


@pytest.mark.parametrize(
    ("preset", "message"),
    [
        (GridPreset(where="nope = 1"), "no such column: nope"),
        (GridPreset(where='"nope" = 1'), 'no such column: "nope"'),
        (GridPreset(where="appid = 620", order="nope"), "no such column: nope"),
    ],
)
def test_a_presets_sql_that_fails_says_why(
    games: Engine, preset: GridPreset, message: str
) -> None:
    """A filter naming a column that is gone is refused, rather than read as text."""
    with pytest.raises(QueryError, match=f"^{message}$"):
        wanted(games, preset)


def test_a_name_a_list_holds_blank_is_left_out(games: Engine) -> None:
    """A store category Steam lists for an app without naming it is no name a copy can hold."""
    first = select(func.min(AppCategory.categoryid)).where(AppCategory.appid == 620)
    with games.begin() as connection:
        named = update(StoreCategory).where(StoreCategory.categoryid == first.scalar_subquery())
        assert connection.execute(named.values(internal_name="SinglePlayer")).rowcount == 1

    copy = wanted(games, GridPreset(where="appid = 620", columns=("store_categories",)))

    assert copy.rows[620].values["store_categories"] == ("SinglePlayer",)
