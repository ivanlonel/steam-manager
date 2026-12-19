"""Tests for what a preset is, and finding one by its name."""

from typing import Final

import pytest
from pydantic import ValidationError

from steam_manager.organize.common import UserDataError
from steam_manager.presets import GridPreset, find_preset, match_columns

PRESETS: Final = {
    "Owned": GridPreset(where="owned"),
    "Short games": GridPreset(where="hltb_story_minutes < 300", columns=("appid", "name")),
}
"""A grid's presets, by name."""


def test_find_preset_reads_a_name_whatever_its_case_and_spaces() -> None:
    """A preset is found by its name in any case and spacing, and comes with the name it has."""
    found = find_preset(PRESETS, "  short   GAMES ", report="v_games")

    assert found == ("Short games", PRESETS["Short games"])


def test_find_preset_names_the_presets_there_are() -> None:
    """A name no preset has is refused with the grid's presets, in order."""
    with pytest.raises(
        UserDataError, match=r"^v_games has no preset 'Long'; it has: Owned, Short"
    ):
        find_preset(PRESETS, "Long", report="v_games")


def test_find_preset_in_a_grid_without_any() -> None:
    """A grid without presets says so."""
    with pytest.raises(UserDataError, match=r"^v_wishlist has no preset 'Long'; it has none$"):
        find_preset({}, "Long", report="v_wishlist")


def test_find_preset_names_what_it_looked_for() -> None:
    """A refusal says what kind of preset is missing, as a ranking's does."""
    with pytest.raises(UserDataError, match=r"^v_wishlist has no ranking 'Long'; it has none$"):
        find_preset({}, "Long", report="v_wishlist", what="ranking")


def test_match_columns_folds_ascii_alone() -> None:
    """A column is found in any case, as SQLite finds it: only ASCII letters fold."""
    assert match_columns(["APPID", "É", "gone"], ["appid", "é"]) == ["appid", None, None]


def test_a_preset_refuses_a_field_it_doesnt_know() -> None:
    """A preset edited by hand with a misspelt field is refused, not read without it."""
    with pytest.raises(ValidationError, match="filter"):
        GridPreset.model_validate({"filter": "owned"})
