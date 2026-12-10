"""Tests for IGDB's answers about an app."""

import json
from pathlib import Path
from typing import Final

import pytest
from pydantic import ValidationError

from steam_manager.igdb import IgdbAppAnswer
from steam_manager.steam.models.base import unknown_fields

FIXTURES: Final = Path(__file__).parents[1] / "fixtures" / "igdb"
"""The answers about apps, each built from IGDB's two answers."""


def test_an_igdb_answer_reads_every_field() -> None:
    """An answer gives the game the appid names, and that game's times, with nothing unknown."""
    answer = IgdbAppAnswer.model_validate_json((FIXTURES / "igdb_app-620.json").read_bytes())

    [external] = answer.external_games
    [time] = answer.game_time_to_beats
    assert (external.id, external.uid) == (15153, "620")
    assert external.game is not None
    assert (external.game.id, external.game.name) == (72, "Portal 2")
    assert (time.id, time.game_id) == (1129, 72)
    assert (time.hastily, time.normally, time.completely, time.count) == (
        30059,
        39600,
        82800,
        154,
    )
    assert unknown_fields(answer) == []


def test_an_answer_for_an_appid_igdb_doesnt_know_holds_two_empty_lists() -> None:
    """IGDB naming no game for an appid is an answer too, so the app isn't asked again soon."""
    answer = IgdbAppAnswer.model_validate_json((FIXTURES / "igdb_app-unknown.json").read_bytes())

    assert (answer.external_games, answer.game_time_to_beats) == ((), ())


@pytest.mark.parametrize("body", [{"external_games": []}, {"game_time_to_beats": []}])
def test_an_answer_missing_a_list_is_malformed(body: dict[str, list[object]]) -> None:
    """Both lists are always built, so an answer lacking one isn't one this application made."""
    with pytest.raises(ValidationError):
        IgdbAppAnswer.model_validate_json(json.dumps(body))


def test_a_figure_igdb_sends_as_null_is_blank() -> None:
    """A time IGDB has no figure for reads as blank, whether left out or sent as null."""
    answer = IgdbAppAnswer.model_validate(
        {
            "external_games": [{"id": 1, "uid": "10"}],
            "game_time_to_beats": [{"id": 2, "game_id": 3, "hastily": None, "count": 1}],
        }
    )

    [time] = answer.game_time_to_beats
    assert (time.hastily, time.normally, time.completely) == (None, None, None)
    assert answer.external_games[0].game is None
