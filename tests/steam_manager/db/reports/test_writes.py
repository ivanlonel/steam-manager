"""Tests for the write log's report: every Steam write, newest first, with its app's name."""

import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, Final

from tests.steam_manager.db.reports._parity import report_view

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample

LOG: Final[Sample] = {
    "app": [{"appid": 620, "name": "Portal 2"}],
    "steam_write": [
        {
            "written_at": "2026-12-15 20:11:00",
            "action": "wishlist remove",
            "appid": 620,
            "reason": None,
            "outcome": "done",
            "before": '{"priority":3,"date_added":"2020-01-01 00:00:00"}',
        },
        {
            "written_at": "2026-12-15 20:11:00",
            "action": "wishlist rank",
            "appid": 620,
            "reason": None,
            "outcome": "done",
            "before": '{"priority":3}',
            "rank": 1,
        },
        {
            "written_at": "2026-12-15 20:11:01",
            "action": "ignore",
            "appid": 999,
            "reason": "not interested",
            "outcome": "failed: no such app",
            "before": None,
        },
        {
            "written_at": "2026-12-15 20:11:02",
            "action": "category add",
            "appid": 620,
            "reason": None,
            "outcome": "done",
            "before": None,
            "category": "Co-op",
        },
        {
            "written_at": "2026-12-17 20:11:03",
            "action": "tag add",
            "appid": 620,
            "reason": None,
            "outcome": "done",
            "before": None,
            "tag": "Puzzle",
        },
    ],
}
"""Five writes: one about an app the database doesn't know, the others about one it does."""


def test_steam_writes_report_names_apps_newest_first(tmp_path: Path) -> None:
    """The last write comes first, and an app no sync knows has no name."""
    columns = report_view(tmp_path, "v_steam_writes", LOG).columns
    with closing(sqlite3.connect(tmp_path / "steam.sqlite")) as connection:
        rows = connection.execute("SELECT * FROM v_steam_writes").fetchall()
        types = {row[2] for row in connection.execute("PRAGMA table_info(v_steam_writes)")}

    assert " ".join(columns) == (
        "writeid written_at action appid name reason rank category tag outcome before"
    )
    assert [(row[0], row[3], row[4], *row[6:10]) for row in rows] == [
        (5, 620, "Portal 2", None, None, "Puzzle", "done"),
        (4, 620, "Portal 2", None, "Co-op", None, "done"),
        (3, 999, None, None, None, None, "failed: no such app"),
        (2, 620, "Portal 2", 1, None, None, "done"),
        (1, 620, "Portal 2", None, None, None, "done"),
    ]
    assert types == {"INTEGER", "TEXT"}
