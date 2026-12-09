"""Tests for the tracked apps report: every app with a tracking status or in a custom list."""

from typing import TYPE_CHECKING

from tests.steam_manager.db.reports._parity import report_view
from tests.steam_manager.db.reports._samples import TRACKING_COLUMNS

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample


def test_tracked_shows_the_tracking_columns_then_the_followed_reports(tmp_path: Path) -> None:
    """The appid and name, the status, its date and the lists, then v_followed's columns."""
    (tmp_path / "followed").mkdir()
    (tmp_path / "tracked").mkdir()
    followed = report_view(tmp_path / "followed", "v_followed", {}).columns

    tracked = report_view(tmp_path / "tracked", "v_tracked", {}).columns

    assert tracked == [*followed[:2], *TRACKING_COLUMNS, *followed[2:-3]]


def test_tracked_lists_every_app_with_a_status_or_in_a_list(tmp_path: Path) -> None:
    """An app with a status, one in a list and one with both show once each; others don't."""
    sample: Sample = {
        "app": [{"appid": appid, "name": f"App {appid}"} for appid in (70, 400, 620, 730)],
        "custom_list": [{"name": "Co-op"}],
        "custom_list_app": [
            {"custom_list": "Co-op", "appid": 70},
            {"custom_list": "Co-op", "appid": 620},
        ],
        "tracked_app": [
            {"appid": 400, "tracking_status": "dropped", "tracking_status_changed": "2026-11-30"},
            {"appid": 620, "tracking_status": "playing", "tracking_status_changed": "2026-12-08"},
        ],
    }

    rows = report_view(tmp_path, "v_tracked", sample).rows

    assert [
        (row["appid"], row["name"], *(row[column] for column in TRACKING_COLUMNS)) for row in rows
    ] == [
        (70, "App 70", None, None, '["Co-op"]'),
        (400, "App 400", "dropped", "2026-11-30", None),
        (620, "App 620", "playing", "2026-12-08", '["Co-op"]'),
    ]


def test_an_app_no_sync_fetched_shows_in_tracked_with_blanks(tmp_path: Path) -> None:
    """An app the database doesn't know yet shows its status and lists, and blank store columns."""
    sample: Sample = {
        "custom_list": [{"name": "Co-op"}],
        "custom_list_app": [{"custom_list": "Co-op", "appid": 999}],
        "tracked_app": [
            {"appid": 999, "tracking_status": "backlog", "tracking_status_changed": "2026-12-08"}
        ],
    }

    (row,) = report_view(tmp_path, "v_tracked", sample).rows

    assert (row["appid"], row["name"], row["type"], row["review_count"]) == (999, None, None, None)
    assert tuple(row[column] for column in TRACKING_COLUMNS) == (
        "backlog",
        "2026-12-08",
        '["Co-op"]',
    )
