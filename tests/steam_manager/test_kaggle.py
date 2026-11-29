"""Tests for the Kaggle import."""

from steam_manager.kaggle import ReviewTotalsAnswer
from steam_manager.steam.models.base import unknown_fields


def test_review_totals_model_reads_text_counts() -> None:
    """The counts an import archives as the CSV's text are read as numbers."""
    answer = ReviewTotalsAnswer.model_validate_json('{"positive": "305472", "negative": "4100"}')

    assert (answer.positive, answer.negative) == (305472, 4100)
    assert unknown_fields(answer) == []
