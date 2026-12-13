"""Tests for the store columns the wishlist and followed reports share."""

from typing import TYPE_CHECKING, Final

import pytest

from tests.steam_manager.db.reports._parity import report_view
from tests.steam_manager.db.reports._samples import (
    AUGMENTED,
    AUGMENTED_COLUMNS,
    FALLBACK_ONLY,
    FALLBACK_WITH_HOME_PRICE,
    FULL_GAME,
    IGDB,
    IGDB_COLUMNS,
    ITAD,
    ITAD_COLUMNS,
    ITAD_VALUES,
    TRACKED,
    TRACKING_COLUMNS,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample

STORE_REPORTS: Final = ("v_wishlist", "v_followed")
"""The reports that show the store columns."""

PRICE_COLUMNS: Final = (
    "final_price_in_cents",
    "formatted_final_price",
    "original_price_in_cents",
    "formatted_original_price",
    "discount_pct",
)
"""Columns that hold a price or come from one."""

BOTH_TRACKED: Final = [
    {"appid": appid, "tracking_status": "playing", "tracking_status_changed": "2026-12-08"}
    for appid in (70, 620)
]
"""Both of the full game sample's apps given a tracking status, so ``v_tracked`` lists them."""


def test_store_categories_lists_internal_names(tmp_path: Path) -> None:
    """An app's store categories are one JSON list of their internal names, in id order."""
    rows = report_view(tmp_path, "v_followed", FULL_GAME).rows

    assert [row["store_categories"] for row in rows] == [
        None,
        '["SinglePlayer","FullControllerSupport"]',
    ]


def _on_every_list(sample: Sample) -> Sample:
    """
    Put the full game sample's two apps on every list of the account, beside *sample*.

    :param sample: More rows, such as Augmented Steam's.
    :return: The rows.
    """
    rows = [{"appid": 70}, {"appid": 620}]
    return {
        **FULL_GAME,
        **sample,
        "wishlist_item": [{**row, "position": place} for place, row in enumerate(rows, 1)],
        "owned_game": rows,
        "followed_app": rows,
        "ignored_app": [{**row, "reason": "not interested"} for row in rows],
    }


@pytest.mark.parametrize("view", ["v_wishlist", "v_owned", "v_followed", "v_ignored"])
def test_the_lists_show_the_tracking_status_and_lists_last(tmp_path: Path, view: str) -> None:
    """An app's tracking status, its date and its custom lists end each list; others are blank."""
    shown = report_view(tmp_path, view, _on_every_list(TRACKED))

    assert shown.columns[-3:] == list(TRACKING_COLUMNS)
    assert [
        (row["appid"], *(row[column] for column in TRACKING_COLUMNS)) for row in shown.rows
    ] == [
        (70, None, None, None),
        (620, "playing", "2026-12-08", '["Backlog picks","Co-op"]'),
    ]


@pytest.mark.parametrize("view", ["v_wishlist", "v_owned", "v_followed", "v_ignored"])
def test_the_lists_show_augmented_steams_figures(tmp_path: Path, view: str) -> None:
    """An app Augmented Steam was asked about shows its figures, and any other blanks."""
    shown = report_view(tmp_path, view, _on_every_list(AUGMENTED)).rows

    assert [(row["appid"], *(row[column] for column in AUGMENTED_COLUMNS)) for row in shown] == [
        (70, *[None] * 7),
        (620, 510, 825, 1340, 5120, 299000, 88, 93),
    ]


@pytest.mark.parametrize("view", ["v_wishlist", "v_owned", "v_followed", "v_ignored", "v_tracked"])
def test_the_lists_show_igdbs_figures(tmp_path: Path, view: str) -> None:
    """An app IGDB knows shows its game and times, and any other blanks."""
    tracked = [
        {"appid": appid, "tracking_status": "playing", "tracking_status_changed": "2026-12-08"}
        for appid in (70, 620)
    ]
    shown = report_view(tmp_path, view, _on_every_list({**IGDB, "tracked_app": tracked})).rows

    assert [(row["appid"], *(row[column] for column in IGDB_COLUMNS)) for row in shown] == [
        (70, *[None] * 6),
        (620, 277, 621, 1625, 36, 72, "Portal 2"),
    ]


@pytest.mark.parametrize("view", ["v_wishlist", "v_owned", "v_followed", "v_ignored", "v_tracked"])
def test_the_lists_show_itads_prices(tmp_path: Path, view: str) -> None:
    """An app IsThereAnyDeal knows shows its prices after Steam's, and any other blanks."""
    shown = report_view(tmp_path, view, _on_every_list({**ITAD, "tracked_app": BOTH_TRACKED}))

    after = shown.columns.index("combined_discount_pct") + 1
    assert shown.columns[after : after + len(ITAD_COLUMNS)] == list(ITAD_COLUMNS)
    assert [(row["appid"], *(row[column] for column in ITAD_COLUMNS)) for row in shown.rows] == [
        (70, *[None] * 13),
        (620, *ITAD_VALUES),
    ]


@pytest.mark.parametrize("view", ["v_wishlist", "v_owned", "v_followed", "v_ignored", "v_tracked"])
def test_prices_from_another_country_dont_show(tmp_path: Path, view: str) -> None:
    """Prices asked for a former home country show blanks until a sync asks the new one."""
    abroad: Sample = {
        "itad_app": [{**ITAD["itad_app"][0], "country": "US"}],
        "tracked_app": BOTH_TRACKED,
    }

    rows = report_view(tmp_path, view, _on_every_list(abroad)).rows

    assert {row[column] for row in rows for column in ITAD_COLUMNS} == {None}


@pytest.mark.parametrize("view", STORE_REPORTS)
def test_a_home_price_never_shows_on_an_app_another_store_described(
    tmp_path: Path, view: str
) -> None:
    """An app the US store described shows no price, even one its offer has at home."""
    (row,) = report_view(tmp_path, view, FALLBACK_WITH_HOME_PRICE).rows

    assert row["unvailable_for_country_restriction"] == 1
    assert [row[column] for column in PRICE_COLUMNS] == [None] * len(PRICE_COLUMNS)


def test_a_genre_steam_never_names_is_left_out(tmp_path: Path) -> None:
    """A genre the store page doesn't show, so appdetails never names it, isn't shown by its id."""
    sample: Sample = {
        **FALLBACK_ONLY,
        "genre": [*FALLBACK_ONLY["genre"], {"genreid": 34, "name": None}],
        "app_genre": [*FALLBACK_ONLY["app_genre"], {"appid": 10, "genreid": 34, "position": 1}],
    }

    (row,) = report_view(tmp_path, "v_followed", sample).rows

    assert row["genres"] == "Action"
