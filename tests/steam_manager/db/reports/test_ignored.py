"""Tests for the ignored apps report, compared with the notebook's view."""

from typing import TYPE_CHECKING, Final

from tests.steam_manager.db.reports._parity import mismatches, notebook_view, report_view
from tests.steam_manager.db.reports._samples import (
    FULL_GAME,
    OUTSIDE_COLUMNS,
    TRACKING_COLUMNS,
    itad_spliced,
)

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample

IGNORED: Final[Sample] = {
    **FULL_GAME,
    "ignored_app": [
        {"appid": 70, "reason": "owned elsewhere"},
        {"appid": 620, "reason": "not interested"},
    ],
}
"""Both of the sample's apps, ignored for each reason."""


def test_ignored_has_the_notebooks_columns_plus_store_categories(tmp_path: Path) -> None:
    """The notebook's columns in order with ITAD's prices, then store categories and the rest."""
    notebooks = itad_spliced(notebook_view("v_ignored", {}).columns)

    assert report_view(tmp_path, "v_ignored", {}).columns == [
        *notebooks,
        "store_categories",
        *OUTSIDE_COLUMNS,
        *TRACKING_COLUMNS,
    ]


def test_ignored_matches_the_notebook_on_the_same_rows(tmp_path: Path) -> None:
    """Every shared column agrees, the reason included."""
    expected = notebook_view("v_ignored", IGNORED).rows

    assert mismatches(expected, report_view(tmp_path, "v_ignored", IGNORED).rows) == []
    assert [row["ignored_reason"] for row in expected] == ["owned elsewhere", "not interested"]
