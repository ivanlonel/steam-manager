"""Tests for the games report, compared with the notebook's view."""

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import insert, text, update

from steam_manager.db.engine import open_database
from steam_manager.db.reports import create_views, reports
from steam_manager.db.schema import SteamBase
from steam_manager.db.schema.account import IgnoredApp, WishlistItem
from steam_manager.db.schema.app_info import AppInfo
from steam_manager.db.schema.apps import App, AppText
from steam_manager.db.schema.augmented import AugmentedApp
from steam_manager.db.schema.igdb import IgdbApp
from steam_manager.db.schema.itad import ItadApp
from steam_manager.db.schema.library import AchievementProgress, OwnedGame, Playtime
from steam_manager.db.schema.offers import AppOffer, Offer, OfferPrice
from steam_manager.db.schema.reviews import AppReviewHistogram, AppReviewSummary, AppReviewTotal
from steam_manager.db.user_schema import upgrade_user_tables
from tests.steam_manager.db.reports._parity import mismatches, notebook_view, report_view
from tests.steam_manager.db.reports._samples import (
    AUGMENTED,
    AUGMENTED_COLUMNS,
    FALLBACK_WITH_HOME_PRICE,
    FULL_GAME,
    IGDB,
    IGDB_COLUMNS,
    ITAD,
    ITAD_COLUMNS,
    ITAD_VALUES,
    OUTSIDE_COLUMNS,
    OWNED,
    TRACKED,
    TRACKING_COLUMNS,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample

LISTED: Final[Sample] = {
    **OWNED,  # and follows both
    "app_review_histogram": [{"appid": 620, "rollup_type": "week"}],
    "review_history": [
        {
            "appid": 620,
            "is_recent": recent,
            "date": f"2026-1{recent}-01",
            "recommendations_up": up,
            "recommendations_down": down,
        }
        for recent, up, down in ((0, 90, 4), (1, 9, 1))
    ],
    "playtime": [*OWNED["playtime"], {"appid": 625, "playtime_forever": 12}],  # 625 isn't owned
    "ignored_app": [
        {"appid": 70, "reason": "owned elsewhere"},
        {"appid": 620, "reason": "not interested"},
    ],
}
"""Two apps owned, ignored and followed: one never played and private, one with every fact."""

PLAYED_ELSEWHERE: Final = [{"appid": 624, "position": 1}, {"appid": 625, "position": 2}]
"""Two wishlisted apps, neither owned; the second was played, as a family member's can be."""

RENAMED: Final[Mapping[str, str]] = {
    "unvailable_for_country_restriction": "unavailable_for_country_restriction",
    "is_followed": "followed",
    "rtime_last_played": "last_playtime",
    "purchase_option_name": "offer_name",
    "must_purchase_as_set": "offer_must_purchase_as_set",
    "package_group": "offer_package_group",
    "free_with_master_sub_appid": "offer_free_with_master_sub_appid",
    "recurrence_info.packageid": "offer_renewal_id",
    "recurrence_info.billing_agreement_type": "offer_billing_agreement_type",
    "recurrence_info.renewal_time_unit": "offer_renewal_time_unit",
    "recurrence_info.renewal_time_period": "offer_renewal_time_period",
    "recurrence_info.renewal_price_in_cents": "renewal_price_in_cents",
    "recurrence_info.formatted_renewal_price": "formatted_renewal_price",
    "descriptors": "rating_descriptors",
    "interactive_elements": "rating_interactive_elements",
    "survey_interactive_elements": "interactive_elements",
    "extra.steam_award": "steam_awards",
}
"""What ``v_games`` calls the columns of the notebook's lists whose names say less."""


def _seconds(date: object) -> int | None:
    """
    Turn a date of the database into the epoch seconds the notebook shows.

    :param date: The date, as ISO 8601 text, or ``None``.
    :return: The seconds, or ``None``.
    """
    return None if date is None else int(datetime.fromisoformat(f"{date}+00:00").timestamp())


def _ids(related: object) -> str | None:
    """
    List the appids of an app's demos, as the notebook does beside the demos themselves.

    :param related: The demos, as a JSON array of objects, or ``None``.
    :return: The appids, as JSON, or ``None``.
    """
    return json.dumps([each["appid"] for each in json.loads(str(related))]) if related else None


def _free_weekend(row: Mapping[str, object]) -> str | None:
    """
    Write an app's free weekend as the notebook does, in one JSON object.

    :param row: The app's row of ``v_games``.
    :return: The object, or ``None`` without a free weekend.
    """
    if row["free_weekend_start"] is None:
        return None
    weekend = {
        "start_time": _seconds(row["free_weekend_start"]),
        "end_time": _seconds(row["free_weekend_end"]),
        "text": row["free_weekend_text"],
        "appid": row["free_weekend_appid"],
    }
    return json.dumps(weekend, separators=(",", ":"))


WORKED_OUT: Final[Mapping[str, Callable[[Mapping[str, object]], object]]] = {
    "item_type": lambda _: 0,  # an app, which every row is
    "visible": lambda row: int(row["success"] == 1),
    "store_url_slug": lambda row: (
        None if row["store_url_path"] is None else str(row["store_url_path"]).rpartition("/")[2]
    ),
    "free_weekend": _free_weekend,
    "packageid": lambda row: row["offer_id"] if row["offer_kind"] == "package" else None,
    "bundleid": lambda row: row["offer_id"] if row["offer_kind"] == "bundle" else None,
    "release_from_early_access_date": lambda row: _seconds(row["release_from_early_access_date"]),
    "demo_appid": lambda row: _ids(row["demos"]),
    "standalone_demo_appid": lambda row: _ids(row["standalone_demos"]),
    "playtime_2weeks": lambda row: row["playtime_2weeks"] or None,  # the notebook's blank for 0
}
"""How the notebook's other columns follow from those of ``v_games``."""

ACCOUNT_COLUMNS: Final = ("on_notion",)
"""The notebook's column that is the owner's own: Notion's flag, never shown."""

ONE_PER_APP: Final[tuple[tuple[type[SteamBase], str, frozenset[str]], ...]] = (
    (App, "", frozenset()),
    (AppText, "", frozenset()),
    (AppReviewSummary, "", frozenset()),
    (AppReviewSummary, "language_", frozenset()),
    (AppReviewSummary, "unfiltered_", frozenset()),
    (AppReviewHistogram, "histogram_", frozenset()),
    (AppOffer, "offer_", frozenset({"is_best"})),
    (Offer, "offer_", frozenset()),
    (OfferPrice, "", frozenset({"fetched_at"})),
    (AugmentedApp, "", frozenset()),
    (IgdbApp, "", frozenset()),
    (ItadApp, "", frozenset({"country"})),
    (OwnedGame, "", frozenset()),
    (Playtime, "", frozenset()),
    (AchievementProgress, "achievements_", frozenset()),
    (WishlistItem, "wishlist_", frozenset()),
    (IgnoredApp, "ignored_", frozenset()),
)
"""Each table holding one row per app, the prefix of its columns, and those left out."""

WIDE: Final[Sample] = {
    **FULL_GAME,
    **ITAD,
    "augmented_app": [{**AUGMENTED["augmented_app"][0], "wsgf_4k": "Gold"}],
    "app_text": [
        {
            "appid": 620,
            "short_description": "The sequel.",
            "full_description_bbcode": "[b]Long[/b]",
        }
    ],
    "app_review_histogram": [{"appid": 620, "rollup_type": "week"}],
    "offer_price": [
        {**FULL_GAME["offer_price"][0], "fetched_at": "2026-12-01 00:00:00"},
        *FULL_GAME["offer_price"][1:],
    ],
    "owned_game": [{"appid": 620, "library_name": "Portal 2 (library)"}],
    "playtime": [{"appid": 620, "playtime_forever": 600}],
    "private_app": [{"appid": 620}],
    "achievement_progress": [{"appid": 620, "unlocked": 51, "total": 51}],
    "wishlist_item": [{"appid": 620, "position": 1, "priority": 3}],
    "ignored_app": [{"appid": 620, "reason": "owned elsewhere"}],
}
"""Portal 2 with a row in every table holding one row per app."""

WIDE_VALUES: Final = {
    "store_url_path_override": "app/620/Portal_2_Override/",
    "short_description": "The sequel.",
    "language_review_count": 300000,
    "unfiltered_review_score_label": "Overwhelmingly Positive",
    "histogram_rollup_type": "week",
    "offer_name": "Portal 2",
    "offer_package_group": "default",
    "final_price_in_cents": 3699,
    "price_fetched_at": "2026-12-01 00:00:00",
    "wsgf_4k": "Gold",
    "itad_game_id": "018d937f-21e1-728e-86d7-9acb3c59f2bb",
    "library_name": "Portal 2 (library)",
    "playtime_forever": 600,
    "is_private": 1,
    "achievements_unlocked": 51,
    "wishlist_priority": 3,
    "ignored_reason": "owned elsewhere",
}
"""One column of each of those tables, and its value for Portal 2 in :data:`WIDE`."""


def _priced(appid: int, store_country: str, prices: dict[str, tuple[int, int]]) -> Sample:
    """
    Describe one rated app with one best offer, priced in some countries.

    :param appid: The app.
    :param store_country: The store that described it.
    :param prices: Final and original price in cents, by country.
    :return: The rows.
    """
    return {
        "app": [{"appid": appid, "name": f"App {appid}", "store_country": store_country}],
        "app_review_total": [
            {"appid": appid, "positive": 90, "negative": 10, "counts_exact": True},
        ],
        "offer": [{"kind": "package", "id": appid}],
        "app_offer": [{"appid": appid, "kind": "package", "id": appid, "is_best": True}],
        "offer_price": [
            {
                "kind": "package",
                "id": appid,
                "country": country,
                "final_price_in_cents": final,
                "original_price_in_cents": original,
            }
            for country, (final, original) in prices.items()
        ],
    }


GAMES: Final[Sample] = {
    "review_score": [{"review_score": 0}, {"review_score": 9}],
    "app": [
        {
            "appid": 70,
            "name": "Half-Life",
            "type": 0,
            "is_listed": 1,
            "store_country": "BR",
            "steam_release_date": "1998-11-08 00:00:00",
        },
        {
            "appid": 400,
            "name": "Portal",
            "type": 0,
            "is_listed": 1,
            "store_country": "BR",
            "is_free": 1,
            "steam_release_date": "2007-10-10 00:00:00",
        },
        {
            "appid": 620,
            "name": "Portal 2",
            "type": 0,
            "is_listed": 1,
            "store_country": "BR",
            "steam_release_date": "2011-04-18 17:00:00",
        },
    ],
    "app_review_summary": [
        {
            "appid": 70,
            "scope": "filtered",
            "review_count": 0,
            "percent_positive": 0,
            "review_score": 0,
        },
        {
            "appid": 620,
            "scope": "filtered",
            "review_count": 410000,
            "percent_positive": 97,
            "review_score": 9,
        },
    ],
    "app_review_total": [
        {"appid": 70, "positive": 0, "negative": 0, "counts_exact": 1},
        {"appid": 400, "positive": 147000, "negative": 3000, "counts_exact": 0},
        {"appid": 620, "positive": 398000, "negative": 12000, "counts_exact": 1},
    ],
    "offer": [{"kind": "package", "id": 1}, {"kind": "package", "id": 2}],
    "app_offer": [
        {"appid": 70, "kind": "package", "id": 1, "is_best": 1},
        {"appid": 620, "kind": "package", "id": 2, "is_best": 1},
    ],
    "offer_price": [
        {
            "kind": "package",
            "id": 1,
            "country": "BR",
            "final_price_in_cents": 1499,
            "original_price_in_cents": 2999,
        },
        {
            "kind": "package",
            "id": 2,
            "country": "BR",
            "final_price_in_cents": 3699,
            "original_price_in_cents": None,
        },
    ],
    "wishlist_item": [{"appid": 70, "position": 1}],
    "followed_app": [{"appid": 620}],
    "owned_game": [{"appid": 400}],
    "ignored_app": [{"appid": 70, "reason": "not interested"}],
}
"""Three apps the Brazilian store described: one on sale, one free, one at full price."""


def test_games_has_the_notebooks_columns_less_the_owners_own(tmp_path: Path) -> None:
    """The notebook's columns lead, but Notion's flag, the tracking status's three in its place."""
    notebooks = list(notebook_view("v_games", {}).columns)
    status = notebooks.index("status")
    notebooks[status : status + 1] = TRACKING_COLUMNS
    expected = [column for column in notebooks if column not in ACCOUNT_COLUMNS]
    price = expected.index("price") + 1
    expected[price:price] = ITAD_COLUMNS
    after = expected.index("steam_release_date") + 1
    expected[after:after] = OUTSIDE_COLUMNS

    assert report_view(tmp_path, "v_games", {}).columns[: len(expected)] == expected


def test_games_shows_every_column_of_the_tables_one_per_app(tmp_path: Path) -> None:
    """Each table holding one row per app shows each column, prefixed where its name is unclear."""
    columns = report_view(tmp_path, "v_games", {}).columns
    expected = [
        f"{prefix}{column.name}"
        for model, prefix, left_out in ONE_PER_APP
        for column in model.__table__.columns
        if not column.primary_key
        and column.name not in left_out
        and not column.name.endswith("_bbcode")
    ]

    assert [name for name in expected if name not in columns] == []
    assert {"offer_kind", "offer_id", "price_fetched_at", "is_private"} <= set(columns)
    assert {"country", "fetched_at", "is_best", "offer_is_best"}.isdisjoint(columns)


def test_games_leaves_out_the_bbcode_texts(tmp_path: Path) -> None:
    """The short texts show and the BBCode ones don't: the app page and app_text hold those."""
    columns = report_view(tmp_path, "v_games", {}).columns
    texts = [column.name for column in AppText.__table__.columns if column.name != "appid"]

    assert [text for text in texts if text.endswith("_bbcode") and text in columns] == []
    assert [text for text in texts if not text.endswith("_bbcode") and text not in columns] == []


def test_games_shows_no_bbcode_text(tmp_path: Path) -> None:
    """No BBCode text shows, whichever table holds it: the owner chose the short texts only."""
    columns = report_view(tmp_path, "v_games", {}).columns

    assert [column for column in columns if column.endswith("_bbcode")] == []


def test_games_shows_an_apps_own_rows(tmp_path: Path) -> None:
    """Each table's row for the app shows in its columns."""
    (row,) = (row for row in report_view(tmp_path, "v_games", WIDE).rows if row["appid"] == 620)

    assert {column: row[column] for column in WIDE_VALUES} == WIDE_VALUES


def test_games_column_names_are_unique(tmp_path: Path) -> None:
    """No two columns share a name, which SQLite would rename."""
    columns = report_view(tmp_path, "v_games", {}).columns

    assert len(set(columns)) == len(columns)


def test_games_shows_the_tracking_status_after_followed(tmp_path: Path) -> None:
    """An app's tracking status, its date and its custom lists follow the followed flag."""
    shown = report_view(tmp_path, "v_games", {**GAMES, **TRACKED})

    followed = shown.columns.index("followed")
    assert shown.columns[followed + 1 : followed + 4] == list(TRACKING_COLUMNS)
    assert [
        (row["appid"], *(row[column] for column in TRACKING_COLUMNS)) for row in shown.rows
    ] == [
        (70, None, None, None),
        (400, None, None, None),
        (620, "playing", "2026-12-08", '["Backlog picks","Co-op"]'),
    ]


def test_games_shows_augmented_steams_figures(tmp_path: Path) -> None:
    """An app Augmented Steam was asked about shows its figures, and any other blanks."""
    rows = report_view(tmp_path, "v_games", {**GAMES, **AUGMENTED}).rows

    assert [(row["appid"], *(row[column] for column in AUGMENTED_COLUMNS)) for row in rows] == [
        (70, *[None] * 7),
        (400, *[None] * 7),
        (620, 510, 825, 1340, 5120, 299000, 88, 93),
    ]


def test_games_shows_igdbs_figures(tmp_path: Path) -> None:
    """An app IGDB knows shows its game and times, and any other blanks."""
    rows = report_view(tmp_path, "v_games", {**GAMES, **IGDB}).rows

    assert [(row["appid"], *(row[column] for column in IGDB_COLUMNS)) for row in rows] == [
        (70, *[None] * 6),
        (400, *[None] * 6),
        (620, 277, 621, 1625, 36, 72, "Portal 2"),
    ]


def test_games_shows_itads_prices_after_steams(tmp_path: Path) -> None:
    """An app IsThereAnyDeal knows shows its prices right after Steam's, and any other blanks."""
    shown = report_view(tmp_path, "v_games", {**GAMES, **ITAD})

    price = shown.columns.index("price")
    assert shown.columns[price + 1 : price + 1 + len(ITAD_COLUMNS)] == list(ITAD_COLUMNS)
    assert [(row["appid"], *(row[column] for column in ITAD_COLUMNS)) for row in shown.rows] == [
        (70, *[None] * 13),
        (400, *[None] * 13),
        (620, *ITAD_VALUES),
    ]


def test_games_hides_itads_prices_from_another_country(tmp_path: Path) -> None:
    """Prices asked for a former home country show blanks until a sync asks the new one."""
    abroad: Sample = {"itad_app": [{**ITAD["itad_app"][0], "country": "US"}]}

    rows = report_view(tmp_path, "v_games", {**GAMES, **abroad}).rows

    assert {row[column] for row in rows for column in ITAD_COLUMNS} == {None}


def test_games_matches_the_notebook_on_the_same_rows(tmp_path: Path) -> None:
    """Counts, scores, price, release day and the wishlist and followed flags agree."""
    expected = notebook_view("v_games", GAMES).rows

    assert mismatches(expected, report_view(tmp_path, "v_games", GAMES).rows) == []
    assert [row["price"] for row in expected] == [29.99, None, 36.99]


def test_v_games_says_owned_and_ignored(tmp_path: Path) -> None:
    """The library's and the ignored apps are flagged, each app by its own lists."""
    rows = report_view(tmp_path, "v_games", GAMES).rows

    assert [(row["appid"], row["owned"], row["ignored"]) for row in rows] == [
        (70, 0, 1),
        (400, 1, 0),
        (620, 0, 0),
    ]


def test_games_lists_every_app_the_store_described(tmp_path: Path) -> None:
    """An app with no review totals, on none of the account's lists, still shows."""
    shown = report_view(tmp_path, "v_games", {"app": [{"appid": 80, "name": "Unreviewed"}]})

    assert [(row["appid"], row["name"], row["review_count"]) for row in shown.rows] == [
        (80, "Unreviewed", None)
    ]


def test_games_lists_every_account_app(tmp_path: Path) -> None:
    """An app of the account's lists shows without review totals, and even before any sync."""
    sample: Sample = {
        "app": [{"appid": 70}, {"appid": 620, "name": "Portal 2"}],
        "app_review_total": [{"appid": 620, "positive": 9, "negative": 1, "counts_exact": 1}],
        "owned_game": [{"appid": 70, "library_name": "Half-Life"}],
        "custom_list": [{"name": "Later"}],
        "custom_list_app": [{"custom_list": "Later", "appid": 999_999_001}],
    }

    rows = report_view(tmp_path, "v_games", sample).rows

    assert [(row["appid"], row["name"], row["review_count"]) for row in rows] == [
        (70, "Half-Life", None),  # the name its library gives, as the store's is blank
        (620, "Portal 2", 0),
        (999_999_001, None, None),
    ]
    assert [(row["owned"], row["custom_lists"]) for row in rows] == [
        (1, None),
        (0, None),
        (0, '["Later"]'),
    ]


@pytest.mark.parametrize(
    "rows",
    [
        {"wishlist_item": [{"appid": 70, "position": 1}]},
        {"followed_app": [{"appid": 70}]},
        {"owned_game": [{"appid": 70}]},
        {"ignored_app": [{"appid": 70}]},
        {
            "custom_list": [{"name": "Later"}],
            "custom_list_app": [{"custom_list": "Later", "appid": 70}],
        },
    ],
    ids=lambda rows: next(iter(rows)),
)
def test_games_lists_the_apps_of_each_account_list(tmp_path: Path, rows: Sample) -> None:
    """An app on one of the account's lists shows once, not once for the store and once for it."""
    shown = report_view(tmp_path, "v_games", {"app": [{"appid": 70}], **rows})

    assert [row["appid"] for row in shown.rows] == [70]


def test_games_finds_one_app_by_its_key(tmp_path: Path) -> None:
    """An app's page reads one row: a cast appid would scan every list for it instead."""
    report_view(tmp_path, "v_games", GAMES)
    query = "EXPLAIN QUERY PLAN SELECT name FROM v_games WHERE appid = 620"

    with closing(sqlite3.connect(tmp_path / "steam.sqlite")) as connection:
        steps = [str(row[3]) for row in connection.execute(query)]

    assert "SEARCH app USING INTEGER PRIMARY KEY (rowid=?)" in steps
    assert [step for step in steps if step.startswith("SCAN") and step != "SCAN d"] == []


def _called(column: str) -> str:
    """
    Say what ``v_games`` calls a column of the notebook's lists.

    :param column: The notebook's name, which may hold the answer's dots.
    :return: The name in ``v_games``.
    """
    plain = column.removeprefix("extra.").removeprefix("links_and_info.")
    return RENAMED.get(column) or plain.replace("vr_support.", "vr_").replace(".", "_")


@pytest.mark.parametrize("view", ["v_owned", "v_ignored", "v_followed"])
def test_games_holds_every_fact_of_the_notebooks_lists(tmp_path: Path, view: str) -> None:
    """Each column of the library, the ignored and the followed apps is there, or follows."""
    expected = notebook_view(view, LISTED)
    games = report_view(tmp_path, "v_games", LISTED)
    plain = [column for column in expected.columns if column not in WORKED_OUT]
    assert [column for column in plain if _called(column) not in games.columns] == []

    mine = [
        {column: row[_called(column)] for column in plain}
        | {column: WORKED_OUT[column](row) for column in expected.columns if column in WORKED_OUT}
        for row in games.rows
        if row["appid"] in {70, 620}
    ]
    for row in expected.rows:  # v_games shows the day alone, as the notebook's own does
        row["steam_release_date"] = (
            row["steam_release_date"] and str(row["steam_release_date"])[:10]
        )
    assert mismatches(expected.rows, mine) == []
    assert [row["appid"] for row in expected.rows] == [70, 620]


def test_games_shows_no_minutes_for_a_game_never_played(tmp_path: Path) -> None:
    """An owned one shows 0 in each counter, to be filtered by; an app not owned shows blanks."""
    shown = report_view(tmp_path, "v_games", {**LISTED, "wishlist_item": PLAYED_ELSEWHERE})
    minutes = [column for column in shown.columns if column.startswith("playtime_")]
    rows = {row["appid"]: row for row in shown.rows}

    assert len(minutes) == 7
    assert {rows[70][column] for column in minutes} == {0}
    assert rows[70]["last_playtime"] is None
    assert {rows[624][column] for column in minutes} == {None}
    assert (rows[625]["playtime_forever"], rows[625]["playtime_2weeks"]) == (12, None)


def test_games_lists_the_wishlist_categories(tmp_path: Path) -> None:
    """A wishlisted app's categories are one list of names, as the wishlist report has them."""
    sample: Sample = {
        **LISTED,
        "wishlist_item": [{"appid": 620, "position": 1}],
        "wishlist_category": [
            {"categoryid": 2, "name": "Later"},
            {"categoryid": 1, "name": "Duo"},
        ],
        "wishlist_item_category": [
            {"appid": 620, "categoryid": 2},
            {"appid": 620, "categoryid": 1},
        ],
    }

    rows = {row["appid"]: row for row in report_view(tmp_path, "v_games", sample).rows}

    assert rows[620]["wishlist_categories"] == '["Duo","Later"]'
    assert rows[70]["wishlist_categories"] is None


def test_games_lists_the_library_collections(tmp_path: Path) -> None:
    """An app's library collections are one list of names, in name order; the wishlist has none."""
    sample: Sample = {
        **LISTED,
        "library_collection_app": [
            {"appid": 620, "collectionid": "favorite", "collection": "Favorites"},
            {"appid": 620, "collectionid": "uc-AAAAAAAAAAAA", "collection": "Co-op"},
        ],
    }

    shown = report_view(tmp_path, "v_games", sample)

    after = shown.columns.index("wishlist_categories") + 1
    assert shown.columns[after] == "library_collections"
    listed = {row["appid"]: row["library_collections"] for row in shown.rows}
    assert listed[620] == '["Co-op","Favorites"]'
    assert listed[70] is None
    assert "library_collections" not in reports(home_country="BR")["v_wishlist"].selected_columns


def test_a_free_app_has_no_price(tmp_path: Path) -> None:
    """An app with no offer stays in the report, with a blank price rather than 0."""
    rows = {row["appid"]: row for row in report_view(tmp_path, "v_games", GAMES).rows}

    assert rows[400]["price"] is None


def test_a_price_from_another_country_never_shows(tmp_path: Path) -> None:
    """An app only the US store priced shows no price to a Brazilian profile."""
    sample = _priced(10, "US", {"US": (999, 999)})

    (row,) = report_view(tmp_path, "v_games", sample).rows

    assert row["price"] is None


def test_a_home_price_never_shows_on_an_app_another_store_described(tmp_path: Path) -> None:
    """An app the US store described has no price, even if its offer has a Brazilian one."""
    (row,) = report_view(tmp_path, "v_games", FALLBACK_WITH_HOME_PRICE).rows

    assert row["price"] is None


def test_a_new_home_country_replaces_the_views(tmp_path: Path) -> None:
    """
    Writing the views again for another home country shows that country's price.

    The rebuild a new home country brings has the loader pick that country's answer, so the
    app's describing store changes with it.
    """
    engine = open_database(tmp_path / "steam.sqlite")
    SteamBase.metadata.create_all(engine)
    upgrade_user_tables(engine)
    sample = _priced(620, "BR", {"BR": (3699, 3699), "US": (999, 999)})
    with engine.begin() as connection:
        for model in (App, AppReviewTotal, Offer, AppOffer, OfferPrice):
            connection.execute(insert(model), list(sample[model.__tablename__]))

    prices = []
    for country in ("BR", "US"):
        with engine.begin() as connection:
            connection.execute(update(App).values(store_country=country))
        create_views(engine, home_country=country)
        with engine.connect() as connection:
            prices.append(connection.scalar(text("SELECT price FROM v_games")))
    engine.dispose()

    assert prices == [36.99, 9.99]


def test_games_lists_the_tags_the_user_applied(tmp_path: Path) -> None:
    """The user's own tags are a JSON list of names, without the ones reported as wrong."""
    sample: Sample = {
        **GAMES,
        "applied_tag": [
            {"appid": 620, "tagid": 1664, "name": "Puzzle", "vote": "applied"},
            {"appid": 620, "tagid": 1685, "name": "Co-op", "vote": "applied"},
            {"appid": 620, "tagid": 19, "name": "Action", "vote": "reported"},
            {"appid": 620, "tagid": 7, "name": None, "vote": "applied"},
            {"appid": 400, "tagid": 19, "name": "Action", "vote": "reported"},
        ],
    }

    shown = report_view(tmp_path, "v_games", sample)

    assert shown.columns.index("applied_tags") == shown.columns.index("tags") + 1
    assert {row["appid"]: row["applied_tags"] for row in shown.rows} == {
        70: None,
        400: None,
        620: '["Co-op","Puzzle"]',
    }


def test_games_lists_tags_heaviest_first(tmp_path: Path) -> None:
    """An app's tags are a JSON list of names, the heaviest first, and nameless tags left out."""
    sample: Sample = {
        **FULL_GAME,
        "tag": [{"tagid": 1, "name": "Puzzle"}, {"tagid": 2, "name": "Co-op"}, {"tagid": 3}],
        "app_tag": [
            {"appid": 620, "tagid": 1, "weight": 100},
            {"appid": 620, "tagid": 2, "weight": 300},
            {"appid": 620, "tagid": 3, "weight": 500},
        ],
        "app_review_total": [
            *FULL_GAME["app_review_total"],
            {"appid": 70, "positive": 1, "negative": 0, "counts_exact": 1},
        ],
    }

    rows = {row["appid"]: row for row in report_view(tmp_path, "v_games", sample).rows}

    assert json.loads(str(rows[620]["tags"])) == ["Co-op", "Puzzle"]
    assert rows[70]["tags"] is None


LICENSE_COLUMNS: Final = ("license_date", "license_payment", "license_country", "license_count")
"""What the licenses say of an app."""

type _Granted = tuple[int, str | None, str, str | None, bool]
"""A license's package, date, payment method and country, and whether it is in force."""

ENDED: Final[_Granted] = (10, "2011-04-19 10:00:00", "card", "US", False)
"""A license older than any other here, which ended."""
BY_KEY: Final[_Granted] = (40, "2014-05-13 23:30:00", "key", "BR", True)
"""A license got with a key late in the day."""


def _licensed(*licenses: _Granted) -> Sample:
    r"""
    Give Portal 2 licenses beside the games report's three apps.

    :param \*licenses: The licenses, in Steam's order, each of a package that holds the game.
    :return: The rows.
    """
    columns = ("packageid", "time_created", "payment_method", "purchase_country_code", "in_force")
    packages = sorted(license_[0] for license_ in licenses)
    return {
        **GAMES,
        "package": [{"packageid": packageid} for packageid in packages],
        "license": [
            {"position": position, **dict(zip(columns, license_, strict=True))}
            for position, license_ in enumerate(licenses)
        ],
        "package_app": [{"packageid": packageid, "appid": 620} for packageid in packages],
    }


@pytest.mark.parametrize(
    ("licenses", "expected"),
    [
        pytest.param(
            [
                ENDED,
                (20, None, "automatic", None, True),
                (30, "2016-07-02 08:00:00", "free", "US", True),
                BY_KEY,
            ],
            ("2014-05-13", "key", "BR", 3),
            id="the earliest in force",
        ),
        pytest.param(
            [BY_KEY, (30, BY_KEY[1], "free", "US", True)],
            ("2014-05-13", "key", "BR", 2),
            id="the first in Steam's list of two of one moment",
        ),
        pytest.param(
            [(20, None, "automatic", None, True)],
            (None, "automatic", None, 1),
            id="the only one, without a date",
        ),
    ],
)
def test_v_games_shows_an_apps_earliest_license(
    tmp_path: Path, licenses: list[_Granted], expected: tuple[object, ...]
) -> None:
    """The day, the method and the country are one license's; the count is of all in force."""
    rows = report_view(tmp_path, "v_games", _licensed(*licenses)).rows

    (row,) = (row for row in rows if row["appid"] == 620)
    assert tuple(row[column] for column in LICENSE_COLUMNS) == expected


@pytest.mark.parametrize("licenses", [[], [ENDED]], ids=["no license", "one that ended"])
def test_v_games_shows_no_license_where_none_is_in_force(
    tmp_path: Path, licenses: list[_Granted]
) -> None:
    """The four columns are blank, the count too, and the library alone says what is owned."""
    rows = report_view(tmp_path, "v_games", _licensed(*licenses)).rows

    assert [
        (row["appid"], row["owned"], *(row[column] for column in LICENSE_COLUMNS)) for row in rows
    ] == [
        (70, 0, None, None, None, None),
        (400, 1, None, None, None, None),
        (620, 0, None, None, None, None),
    ]


def test_v_games_shows_the_licenses_after_why_an_app_is_ignored(tmp_path: Path) -> None:
    """The license columns follow the account's lists; the sizes and the missing DLC, them."""
    columns = report_view(tmp_path, "v_games", {}).columns

    first = columns.index("ignored_reason") + 1
    assert columns[first : columns.index("tags")] == [
        *LICENSE_COLUMNS,
        "install_mb",
        "download_mb",
        "missing_dlc_count",
        "missing_dlc_price_in_cents",
    ]


def test_v_games_looks_an_apps_licenses_up_by_key(tmp_path: Path) -> None:
    """No read of the license columns goes through every license or every package for each app."""
    report_view(tmp_path, "v_games", _licensed(ENDED, BY_KEY))
    query = (
        "EXPLAIN QUERY PLAN SELECT license_date, license_payment, license_country, license_count"
        " FROM v_games"
    )

    with closing(sqlite3.connect(tmp_path / "steam.sqlite")) as connection:
        steps = [str(row[3]) for row in connection.execute(query)]

    # Without its index, SQLite would make one of the licenses for each app, and drop it.
    assert {step for step in steps if " package_app " in step or " license " in step} == {
        "SEARCH package_app USING COVERING INDEX ix_package_app_appid (appid=?)",
        "SEARCH license USING INDEX ix_license_packageid (packageid=?)",
    }


def _told(appid: int, **columns: object) -> Mapping[str, object]:
    r"""
    Make a row of what Steam tells its client of an app.

    :param appid: The app.
    :param \*\*columns: What it tells, by column.
    :return: The row.
    """
    return {"appid": appid, "missing_token": 0, "contents": "{}", **columns}


def test_v_games_shows_an_apps_sizes(tmp_path: Path) -> None:
    """They are in millions of bytes, to one decimal, and blank where Steam told none."""
    sample: Sample = {
        **GAMES,
        "app_info": [
            _told(400, install_bytes=0),
            _told(620, install_bytes=12_345_678_901, download_bytes=2_049_999),
        ],
    }

    rows = report_view(tmp_path, "v_games", sample).rows

    assert [(row["appid"], row["install_mb"], row["download_mb"]) for row in rows] == [
        (70, None, None),
        (400, 0.0, None),
        (620, 12345.7, 2.0),
    ]


def test_v_games_shows_nothing_else_of_app_info(tmp_path: Path) -> None:
    """The rest says little beside the store's columns, and the whole of it is long."""
    others = {column.name for column in AppInfo.__table__.columns} - {"appid", "name", "type"}

    assert others.isdisjoint(report_view(tmp_path, "v_games", {}).columns)


def test_v_games_names_an_app_only_app_info_knows(tmp_path: Path) -> None:
    """The store's name and type come first, then the library's name, then app info's."""
    sample: Sample = {
        "app": [{"appid": 10, "name": "Store", "type": 0}, *({"appid": n} for n in (20, 30, 40))],
        "owned_game": [{"appid": appid, "library_name": "Library"} for appid in (10, 20)],
        "app_info": [_told(appid, name="Client", type=4) for appid in (10, 20, 30)],
    }

    rows = report_view(tmp_path, "v_games", sample).rows

    assert [(row["appid"], row["name"], row["type"]) for row in rows] == [
        (10, "Store", 0),
        (20, "Library", 4),
        (30, "Client", 4),
        (40, None, None),
    ]


def test_games_lists_languages_by_how_each_is_supported(tmp_path: Path) -> None:
    """The interface's, full audio's and subtitles' languages are JSON lists, in Steam's order."""
    sample: Sample = {
        **FULL_GAME,
        "language": [
            {"elanguage": 0, "name": "English"},
            {"elanguage": 1, "name": "German"},
            {"elanguage": 2, "name": "French"},
        ],
        "app_language": [
            {
                "appid": 620,
                "elanguage": 2,
                "eadditionallanguage": 0,
                "supported": 1,
                "subtitles": 1,
            },
            {"appid": 620, "elanguage": 1, "eadditionallanguage": 0, "subtitles": 1},
            {
                "appid": 620,
                "elanguage": 0,
                "eadditionallanguage": 0,
                "supported": 1,
                "full_audio": 1,
                "subtitles": 1,
            },
        ],
    }

    (row,) = (row for row in report_view(tmp_path, "v_games", sample).rows if row["appid"] == 620)

    assert [
        json.loads(str(row[column]))
        for column in ("interface_languages", "full_audio_languages", "subtitle_languages")
    ] == [["English", "French"], ["English"], ["English", "German", "French"]]
