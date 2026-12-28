"""Tests for the wishlist report, compared with the notebook's view."""

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, Final

from tests.steam_manager.db.reports._parity import (
    mismatches,
    notebook_view,
    report_database,
    report_view,
)
from tests.steam_manager.db.reports._samples import (
    FALLBACK_ONLY,
    FULL_GAME,
    OUTSIDE_COLUMNS,
    TRACKING_COLUMNS,
    itad_spliced,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample

WISHLIST: Final[Sample] = {
    **FULL_GAME,
    "app_review_histogram": [{"appid": 620, "rollup_type": "week"}],
    "review_history": [
        {
            "appid": 620,
            "is_recent": 0,
            "date": "2026-10-01",
            "recommendations_up": 90,
            "recommendations_down": 4,
        },
        {
            "appid": 620,
            "is_recent": 1,
            "date": "2026-11-10",
            "recommendations_up": 9,
            "recommendations_down": 1,
        },
    ],
    "wishlist_item": [
        {"appid": 70, "position": 1, "priority": None, "date_added": "2026-01-02 03:04:05"},
        {"appid": 620, "position": 2, "priority": 1, "date_added": "2025-06-07 08:09:10"},
    ],
}
"""Two Brazilian apps on the wishlist, one ranked and one not, one of them followed."""


def test_wishlist_has_the_notebooks_columns_with_the_owners_changes(tmp_path: Path) -> None:
    """No recommended order, the describing store after visible, both kinds of category lists."""
    expected = itad_spliced(notebook_view("v_wishlist", {}).columns)
    expected.remove("recommended_sort_order")
    expected.insert(expected.index("visible") + 1, "store_country")
    expected.insert(expected.index("name") + 1, "wishlist_categories")
    expected.insert(expected.index("extra.season_pass.appid") + 1, "store_categories")
    expected.extend(("missing_dlc_count", "missing_dlc_price_in_cents"))
    expected.extend((*OUTSIDE_COLUMNS, *TRACKING_COLUMNS))

    assert report_view(tmp_path, "v_wishlist", {}).columns == expected


def test_wishlist_matches_the_notebook_on_the_same_rows(tmp_path: Path) -> None:
    """Every shared column agrees; the ranked item comes first in the original order."""
    expected = notebook_view("v_wishlist", WISHLIST).rows

    assert mismatches(expected, report_view(tmp_path, "v_wishlist", WISHLIST).rows) == []
    assert [(row["appid"], row["original_sort_order"]) for row in expected] == [(70, 2), (620, 1)]
    assert expected[1]["hist_positive"] == 90


def test_v_wishlist_works_out_only_the_columns_asked_for(tmp_path: Path) -> None:
    """A page that shows or filters by few columns doesn't pay for the others, row by row."""
    report_view(tmp_path, "v_wishlist", WISHLIST)
    query = "EXPLAIN QUERY PLAN SELECT appid, priority FROM v_wishlist WHERE name LIKE 'Portal%'"

    with closing(sqlite3.connect(tmp_path / "steam.sqlite")) as connection:
        steps = [str(row[3]) for row in connection.execute(query)]

    assert [step for step in steps if "SUBQUERY" in step] == []


def test_v_wishlist_breaks_ties_as_the_stores_page_does(tmp_path: Path) -> None:
    """Unranked apps come last, by the date added, then by appid, whatever order Steam sent."""
    listed: Sample = {
        "app": [{"appid": appid, "name": f"App {appid}"} for appid in (10, 20, 30, 40)],
        "wishlist_item": [
            {"appid": 30, "position": 1, "priority": None, "date_added": "2026-01-02 00:00:00"},
            {"appid": 20, "position": 2, "priority": None, "date_added": "2026-01-02 00:00:00"},
            {"appid": 40, "position": 3, "priority": None, "date_added": "2025-01-02 00:00:00"},
            {"appid": 10, "position": 4, "priority": 7, "date_added": "2026-05-05 00:00:00"},
        ],
    }

    with closing(report_database(tmp_path, listed, home_country="BR")) as connection:
        rows = connection.execute("SELECT appid, original_sort_order FROM v_wishlist").fetchall()

    assert rows == [(10, 1), (40, 2), (20, 3), (30, 4)]


def test_v_wishlist_lists_each_items_categories(tmp_path: Path) -> None:
    """An item's wishlist categories are one list of names, by category; blank with none."""
    categorized: Sample = {
        **WISHLIST,
        "wishlist_category": [
            {"categoryid": 2, "name": "Later"},
            {"categoryid": 1, "name": "Most Wanted"},
        ],
        "wishlist_item_category": [
            {"appid": 620, "categoryid": 2},
            {"appid": 620, "categoryid": 1},
        ],
    }

    rows = report_view(tmp_path, "v_wishlist", categorized).rows

    assert {row["appid"]: row["wishlist_categories"] for row in rows} == {
        70: None,
        620: '["Most Wanted","Later"]',
    }


def test_wishlist_category_size_matches_the_notebook(tmp_path: Path) -> None:
    """Each category shows its name and counts its items, an empty one 0, as the notebook does."""
    sample: Sample = {
        **WISHLIST,
        "wishlist_category": [{"categoryid": 1, "name": "Most Wanted"}, {"categoryid": 2}],
        "wishlist_item_category": [
            {"appid": 70, "categoryid": 1},
            {"appid": 620, "categoryid": 1},
        ],
    }
    expected = notebook_view("v_wishlist_category_size", sample)

    found = report_view(tmp_path, "v_wishlist_category_size", sample)
    assert found.columns == ["categoryid", "name", "item_count"]
    assert found.rows == [
        {"categoryid": 1, "name": "Most Wanted", "item_count": 2},
        {"categoryid": 2, "name": None, "item_count": 0},
    ]
    assert [{key: row[key] for key in expected.columns} for row in found.rows] == expected.rows


def test_a_fallback_app_shows_its_store_but_no_price(tmp_path: Path) -> None:
    """A wishlisted app only the US store described shows its data, not sold at home, unpriced."""
    (row,) = report_view(tmp_path, "v_wishlist", FALLBACK_ONLY).rows

    assert (row["store_country"], row["success"], row["review_count"]) == ("US", 1, 900)
    assert row["unvailable_for_country_restriction"] == 1
    assert (row["final_price_in_cents"], row["formatted_final_price"]) == (None, None)
