"""Tests for the signed-in account's library and its own lists, compared with the notebook's."""

from typing import Final

import pytest

from tests.steam_manager.db.schema._notebook import differences

LIBRARY_TABLES: Final = (
    "owned_game",
    "playtime",
    "achievement_progress",
    "game_note",
    "private_app",
)
"""The library and what only its signed-in owner can read about it."""


@pytest.mark.parametrize("table", LIBRARY_TABLES)
def test_a_library_table_matches_the_notebook(table: str) -> None:
    """Each has the notebook's columns, keys and references."""
    assert differences(table) == []
