"""Tests for turning IGDB's answers about an app into its row."""

import json
from collections import Counter
from pathlib import Path
from typing import Final

import pytest

from steam_manager.igdb import IgdbAppAnswer
from steam_manager.loader.igdb import times
from steam_manager.loader.rows import Findings, MalformedAnswerError, Rows

FIXTURES: Final = Path(__file__).parents[2] / "fixtures" / "igdb"
"""The answers about apps, each built from IGDB's two answers."""


def turned(appid: int, answer: object) -> tuple[list[dict[str, object]], Findings]:
    """
    Turn an answer into rows.

    :param appid: The app the answer is about.
    :param answer: The answer, as JSON data.
    :return: The ``igdb_app`` rows, and what the turn found.
    """
    rows, findings = Rows(), Findings()
    times(appid, IgdbAppAnswer.model_validate(answer), rows, findings)
    return rows.tables["igdb_app"], findings


def named(*games: tuple[int, str]) -> list[dict[str, object]]:
    """
    Build the rows of ``external_games`` that name games for appid 10.

    :param games: Each game's id and name.
    :return: The rows, as IGDB sends them.
    """
    return [
        {"id": 100 + number, "uid": "10", "game": {"id": game, "name": name}}
        for number, (game, name) in enumerate(games)
    ]


def test_an_igdb_answer_becomes_the_apps_row() -> None:
    """The game's id and name, its times floored to whole minutes, and its submissions."""
    # Recorded from IGDB: 16,650 seconds is 277.5 minutes, kept as 277.
    data = json.loads((FIXTURES / "igdb_app-620.json").read_bytes())

    rows, findings = turned(620, data)

    assert rows == [
        {
            "appid": 620,
            "igdb_game_id": 72,
            "igdb_game_name": "Portal 2",
            "igdb_hastily_minutes": 277,
            "igdb_normally_minutes": 621,
            "igdb_completely_minutes": 1625,
            "igdb_time_to_beat_count": 36,
        }
    ]
    assert findings.unknown == Counter()


def test_an_appid_igdb_doesnt_know_gets_no_row() -> None:
    """Two empty lists, or rows that name no game, give the app no row at all."""
    empty, _ = turned(10, {"external_games": [], "game_time_to_beats": []})
    gameless, _ = turned(
        10, {"external_games": [{"id": 1, "uid": "10"}], "game_time_to_beats": []}
    )

    assert (empty, gameless) == ([], [])


def test_an_appid_naming_several_games_takes_the_most_submitted() -> None:
    """The most submissions win, then the lower id; a game with any time beats one without."""
    most, _ = turned(
        10,
        {
            "external_games": named((10, "Few"), (11, "Many")),
            "game_time_to_beats": [
                {"id": 1, "game_id": 10, "normally": 600, "count": 3},
                {"id": 2, "game_id": 11, "normally": 1200, "count": 40},
            ],
        },
    )
    tied, _ = turned(
        10,
        {
            "external_games": named((12, "Later"), (11, "Earlier")),
            "game_time_to_beats": [
                {"id": 1, "game_id": 12, "normally": 600, "count": 5},
                {"id": 2, "game_id": 11, "normally": 1200, "count": 5},
            ],
        },
    )
    timed, _ = turned(
        10,
        {
            "external_games": named((5, "Untimed"), (9, "Timed")),
            "game_time_to_beats": [{"id": 1, "game_id": 9, "normally": 600}],
        },
    )

    assert [(row["igdb_game_id"], row["igdb_game_name"]) for row in (*most, *tied, *timed)] == [
        (11, "Many"),
        (11, "Earlier"),
        (9, "Timed"),
    ]


def test_a_game_without_a_time_to_beat_has_blank_times() -> None:
    """A game IGDB has no time for still names the app's game, with its times blank."""
    rows, _ = turned(10, {"external_games": named((7, "Untimed")), "game_time_to_beats": []})

    assert rows == [
        {
            "appid": 10,
            "igdb_game_id": 7,
            "igdb_game_name": "Untimed",
            "igdb_hastily_minutes": None,
            "igdb_normally_minutes": None,
            "igdb_completely_minutes": None,
            "igdb_time_to_beat_count": None,
        }
    ]


def test_a_time_with_some_figures_keeps_them() -> None:
    """Each figure IGDB sends is kept, floored to minutes, and each it lacks stays blank."""
    rows, _ = turned(
        10,
        {
            "external_games": named((7, "Partly")),
            "game_time_to_beats": [{"id": 1, "game_id": 7, "hastily": 59, "completely": 3661}],
        },
    )

    assert [
        (
            row["igdb_hastily_minutes"],
            row["igdb_normally_minutes"],
            row["igdb_completely_minutes"],
            row["igdb_time_to_beat_count"],
        )
        for row in rows
    ] == [(0, None, 61, None)]


def test_a_game_with_two_times_is_malformed() -> None:
    """IGDB keeps one time per game; two would leave the figures to chance, so none is stored."""
    with pytest.raises(MalformedAnswerError, match="igdb_app has two times for game 7"):
        turned(
            10,
            {
                "external_games": named((7, "Twice")),
                "game_time_to_beats": [
                    {"id": 1, "game_id": 7, "normally": 600, "count": 1},
                    {"id": 2, "game_id": 7, "normally": 6000, "count": 99},
                ],
            },
        )


def test_a_row_naming_another_appid_is_malformed() -> None:
    """A row of ``external_games`` whose uid isn't the app's means the answer was built wrong."""
    answer = {
        "external_games": [{"id": 1, "uid": "11", "game": {"id": 7, "name": "Other"}}],
        "game_time_to_beats": [],
    }

    with pytest.raises(MalformedAnswerError, match=r"^igdb_app names appid 11, not 10$"):
        turned(10, answer)


def test_igdb_fields_nothing_stores_are_reported() -> None:
    """A field IGDB sends that nothing stores is counted under its path, at every level."""
    rows, findings = turned(
        10,
        {
            "external_games": [
                {"id": 1, "uid": "10", "game": {"id": 7, "name": "G", "slug": "g"}, "extra": 1}
            ],
            "game_time_to_beats": [{"id": 2, "game_id": 7, "count": 1, "checksum": "c"}],
            "note": "n",
        },
    )

    assert len(rows) == 1
    assert findings.unknown == Counter(
        {
            "igdb_app.note": 1,
            "igdb_app.external_games[].extra": 1,
            "igdb_app.external_games[].game.slug": 1,
            "igdb_app.game_time_to_beats[].checksum": 1,
        }
    )
