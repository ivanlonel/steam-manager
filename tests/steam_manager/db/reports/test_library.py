"""Tests for the library report, compared with the notebook's view."""

from typing import TYPE_CHECKING

from tests.steam_manager.db.reports._parity import mismatches, notebook_view, report_view
from tests.steam_manager.db.reports._samples import FULL_GAME

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample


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
