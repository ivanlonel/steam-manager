"""Tests for the library reports, compared with the notebook's views."""

from typing import TYPE_CHECKING

from tests.steam_manager.db.reports._parity import mismatches, notebook_view, report_view
from tests.steam_manager.db.reports._samples import (
    FULL_GAME,
    OUTSIDE_COLUMNS,
    OWNED,
    TRACKING_COLUMNS,
    itad_spliced,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample


def test_owned_has_the_notebooks_columns_with_the_owners_changes(tmp_path: Path) -> None:
    """The describing store after visible, and the store categories as a list, as the wishlist."""
    expected = itad_spliced(notebook_view("v_owned", {}).columns)
    expected.insert(expected.index("visible") + 1, "store_country")
    expected.insert(expected.index("extra.season_pass.appid") + 1, "store_categories")
    expected.extend((*OUTSIDE_COLUMNS, *TRACKING_COLUMNS))

    assert report_view(tmp_path, "v_owned", {}).columns == expected


def test_owned_matches_the_notebook_on_the_same_rows(tmp_path: Path) -> None:
    """Every shared column agrees, the library's and the play times' included."""
    expected = notebook_view("v_owned", OWNED).rows

    assert mismatches(expected, report_view(tmp_path, "v_owned", OWNED).rows) == []
    assert expected[1]["playtime_forever"] == 600


def test_v_owned_marks_private_apps(tmp_path: Path) -> None:
    """An app the account marked private says so."""
    rows = report_view(tmp_path, "v_owned", OWNED).rows

    assert [(row["appid"], row["is_private"]) for row in rows] == [(70, 1), (620, 0)]


def test_v_owned_shows_zero_playtime_for_an_unplayed_game(tmp_path: Path) -> None:
    """A game never played has no play times: 0 minutes, and no last play or recent minutes."""
    half_life, _ = report_view(tmp_path, "v_owned", OWNED).rows

    assert (
        half_life["playtime_forever"],
        half_life["playtime_deck_forever"],
        half_life["playtime_2weeks"],
        half_life["rtime_last_played"],
    ) == (0, 0, None, None)


def test_achievement_status_matches_the_notebook(tmp_path: Path) -> None:
    """The percentage and whether all are unlocked, an app without achievements at 0 and false."""
    sample: Sample = {
        **FULL_GAME,
        "achievement_progress": [
            {"appid": 70, "unlocked": 0, "total": 0},
            {"appid": 620, "unlocked": 51, "total": 51},
        ],
    }
    expected = notebook_view("v_achievement_status", sample)

    found = report_view(tmp_path, "v_achievement_status", sample)
    assert found.columns == ["appid", "name", *expected.columns[1:]]
    assert mismatches(expected.rows, found.rows) == []
    assert [(row["percentage"], row["all_unlocked"]) for row in found.rows] == [
        (0.0, 0),
        (100.0, 1),
    ]


def test_achievement_status_names_each_app(tmp_path: Path) -> None:
    """Each app's achievements come with its name, after its appid."""
    sample: Sample = {
        **FULL_GAME,
        "achievement_progress": [
            {"appid": 70, "unlocked": 0, "total": 0},
            {"appid": 620, "unlocked": 51, "total": 51},
        ],
    }

    found = report_view(tmp_path, "v_achievement_status", sample)

    assert [(row["appid"], row["name"]) for row in found.rows] == [
        (70, "Half-Life"),
        (620, "Portal 2"),
    ]
