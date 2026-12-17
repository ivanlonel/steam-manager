"""Tests for the applied tags report: a row for each tag the user applied or reported."""

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING

from tests.steam_manager.db.reports._parity import report_view

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample


def test_applied_tags_report_has_a_row_per_app_and_tag(tmp_path: Path) -> None:
    """Each vote shows its app and its tag, a tag's apps together, without a name if unknown."""
    sample: Sample = {
        "app": [
            {"appid": 400, "name": "Portal"},
            {"appid": 620, "name": "Portal 2"},
            {"appid": 9},
        ],
        "applied_tag": [
            {"appid": 620, "tagid": 1664, "name": "Puzzle", "vote": "applied"},
            {"appid": 620, "tagid": 19, "name": "Action", "vote": "reported"},
            {"appid": 400, "tagid": 1664, "name": "Puzzle", "vote": "applied"},
            {"appid": 9, "tagid": 7, "name": None, "vote": "applied"},
        ],
    }

    columns = report_view(tmp_path, "v_applied_tags", sample).columns
    with closing(sqlite3.connect(tmp_path / "steam.sqlite")) as connection:
        rows = connection.execute("SELECT * FROM v_applied_tags").fetchall()

    assert columns == ["appid", "name", "tagid", "tag", "vote"]
    assert rows == [
        (9, None, 7, None, "applied"),
        (620, "Portal 2", 19, "Action", "reported"),
        (400, "Portal", 1664, "Puzzle", "applied"),
        (620, "Portal 2", 1664, "Puzzle", "applied"),
    ]
