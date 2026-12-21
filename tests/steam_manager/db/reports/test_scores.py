"""Tests for the review scores every report shows, compared with the notebook's views."""

from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import func, literal

from steam_manager.db.reports.scores import labelled, merged
from tests.steam_manager.db.reports._parity import mismatches, notebook_view, report_view

if TYPE_CHECKING:
    from pathlib import Path

    from tests.steam_manager.db.reports._parity import Sample

SCORED: Final[Sample] = {
    "review_score": [
        {"review_score": 0, "label": None},
        {"review_score": 5, "label": "Mixed"},
        {"review_score": 9, "label": "Overwhelmingly Positive"},
    ],
    "app": [
        {"appid": 10, "name": "Counter-Strike"},
        {"appid": 30, "name": "Day of Defeat"},
        {"appid": 50, "name": "Opposing Force"},
        {"appid": 400, "name": "Portal"},
        {"appid": 620, "name": "Portal 2"},
    ],
    "app_review_summary": [
        {
            "appid": 10,
            "scope": "filtered",
            "review_count": 50,
            "percent_positive": 80,
            "review_score": 5,
        },
        {
            "appid": 30,
            "scope": "filtered",
            "review_count": 0,
            "percent_positive": 0,
            "review_score": 0,
        },
        {
            "appid": 50,
            "scope": "filtered",
            "review_count": 3,
            "percent_positive": 66,
            "review_score": 0,
        },
        {
            "appid": 400,
            "scope": "filtered",
            "review_count": 150000,
            "percent_positive": 98,
            "review_score": 9,
        },
        {
            "appid": 620,
            "scope": "filtered",
            "review_count": 400000,
            "percent_positive": 98,
            "review_score": 9,
        },
    ],
    "app_review_total": [
        {"appid": 10, "positive": 40, "negative": 10, "counts_exact": 1},
        {"appid": 30, "positive": 0, "negative": 0, "counts_exact": 1},
        {"appid": 50, "positive": 2, "negative": 1, "counts_exact": 1},
        {"appid": 400, "positive": 147000, "negative": 3000, "counts_exact": 0},
        {"appid": 620, "positive": 392000, "negative": 8000, "counts_exact": 1},
    ],
    "app_review_histogram": [
        {
            "appid": 620,
            "rollup_type": "week",
            "start_date": "2011-04-18",
            "end_date": "2026-11-01",
        },
    ],
    "review_history": [
        {
            "appid": 620,
            "is_recent": 0,
            "date": "2026-10-01",
            "recommendations_up": 100,
            "recommendations_down": 5,
        },
        {
            "appid": 620,
            "is_recent": 0,
            "date": "2026-11-01",
            "recommendations_up": 80,
            "recommendations_down": 3,
        },
        {
            "appid": 620,
            "is_recent": 1,
            "date": "2026-11-10",
            "recommendations_up": 10,
            "recommendations_down": 1,
        },
    ],
}
"""Apps with many, few and no reviews, an estimated total, and a review history."""

UNRATED: Final[Sample] = {
    "app": [{"appid": 30, "name": "Day of Defeat"}],
    "app_review_total": [{"appid": 30, "positive": 0, "negative": 0, "counts_exact": 1}],
}
"""A catalog where no app has a review."""


def test_games_matches_the_notebooks_app_scores_on_the_same_rows(tmp_path: Path) -> None:
    """
    Labels, totals, both averages and the history sums come out as the notebook's app scores.

    ``v_games`` replaced the notebook's ``v_app_scores``. It blanks ``percent_positive`` where an
    app has no reviews, which the notebook showed as 0.
    """
    expected = [
        {**row, "percent_positive": None} if row["review_count"] == 0 else row
        for row in notebook_view("v_app_scores", SCORED).rows
    ]

    assert mismatches(expected, report_view(tmp_path, "v_games", SCORED).rows) == []
    assert expected[0]["bayes_avg"] is not None


def test_no_rated_apps_gives_blank_scores(tmp_path: Path) -> None:
    """With no review anywhere, the prior and every score are blank rather than an error."""
    (row,) = report_view(tmp_path, "v_games", UNRATED).rows

    assert (row["avg_rating"], row["bayes_avg"], row["wilson_score"]) == (None, None, None)


def test_a_column_of_unknown_type_is_refused() -> None:
    """A report column whose type SQLAlchemy can't tell is an error, not an untyped view column."""
    with pytest.raises(TypeError, match="'mystery'"):
        labelled({"mystery": func.mystery()})


def test_merged_joins_column_sets_in_order() -> None:
    """Column sets join in the order given, each column in its set's order."""
    joined = merged({"a": literal(1), "b": literal(2)}, {"c": literal(3)})

    assert list(joined) == ["a", "b", "c"]


def test_merged_refuses_a_name_twice() -> None:
    """A name two sets both hold is refused, not silently replaced by the later one."""
    with pytest.raises(ValueError, match="'a'"):
        merged({"a": literal(1)}, {"a": literal(2)})
