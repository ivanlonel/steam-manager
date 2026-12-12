"""Tests for the games report, compared with the notebook's view."""

from typing import TYPE_CHECKING, Final

from sqlalchemy import insert, text, update

from steam_manager.db.engine import open_database
from steam_manager.db.reports import create_views
from steam_manager.db.schema import SteamBase
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.offers import AppOffer, Offer, OfferPrice
from steam_manager.db.schema.reviews import AppReviewTotal
from steam_manager.db.user_schema import upgrade_user_tables
from tests.steam_manager.db.reports._parity import mismatches, notebook_view, report_view
from tests.steam_manager.db.reports._samples import (
    AUGMENTED,
    AUGMENTED_COLUMNS,
    FALLBACK_WITH_HOME_PRICE,
    IGDB,
    IGDB_COLUMNS,
    ITAD,
    ITAD_COLUMNS,
    ITAD_VALUES,
    OUTSIDE_COLUMNS,
    TRACKED,
    TRACKING_COLUMNS,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample

ACCOUNT_COLUMNS: Final = ("on_notion",)
"""The notebook's column that is the owner's own: Notion's flag, never shown."""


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
    """The notebook's columns but Notion's flag, the tracking status's three in its place."""
    notebooks = list(notebook_view("v_games", {}).columns)
    status = notebooks.index("status")
    notebooks[status : status + 1] = TRACKING_COLUMNS
    expected = [column for column in notebooks if column not in ACCOUNT_COLUMNS]
    price = expected.index("price") + 1
    expected[price:price] = ITAD_COLUMNS
    after = expected.index("steam_release_date") + 1
    expected[after:after] = OUTSIDE_COLUMNS

    assert report_view(tmp_path, "v_games", {}).columns == expected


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
