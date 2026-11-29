"""Import the catalog that the steam-games Kaggle notebook publishes."""

from typing import Final

from steam_manager.steam.models.base import SteamModel

__all__ = ["GAMES_FILE", "KAGGLE", "RAW_FILE", "ReviewTotalsAnswer"]

KAGGLE: Final = "kaggle"
"""The source of the answers an import archives."""
RAW_FILE: Final = "steam_games_raw.jsonl.gz"
"""The notebook's file of store items, one record per app."""
GAMES_FILE: Final = "steam_games.csv"
"""The notebook's table of games, which holds exact review totals."""


class ReviewTotalsAnswer(SteamModel):
    """An app's exact review totals, as an import archives them from the notebook's table."""

    positive: int
    """Its positive reviews."""
    negative: int
    """Its negative reviews."""
