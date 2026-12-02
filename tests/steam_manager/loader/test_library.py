"""Tests for turning the signed-in account's library into rows, against recorded answers."""

import json
from collections import Counter
from pathlib import Path
from typing import Final

from steam_manager.loader.library import achievements, library, notes, private
from steam_manager.loader.rows import Findings, Rows
from steam_manager.steam.models.account import (
    AchievementProgressItem,
    GameNotesAnswer,
    LastPlayedTimesAnswer,
    OwnedGamesAnswer,
    PrivateAppsAnswer,
)

FIXTURES: Final = Path(__file__).parents[2] / "fixtures" / "steam" / "account"
"""The recorded answers of a signed-in account."""


def read(name: str) -> dict[str, object]:
    """
    Read a recorded answer.

    :param name: The fixture's name, without ``.json``.
    :return: Its JSON.
    """
    found: dict[str, object] = json.loads((FIXTURES / f"{name}.json").read_bytes())
    return found


def owned() -> OwnedGamesAnswer:
    """
    Read the recorded library.

    :return: It, validated.
    """
    return OwnedGamesAnswer.model_validate(read("owned_games"))


def played() -> LastPlayedTimesAnswer:
    """
    Read the recorded play times.

    :return: They, validated.
    """
    return LastPlayedTimesAnswer.model_validate(read("last_played_times"))


def by_appid(rows: Rows, table: str) -> dict[int, dict[str, object]]:
    """
    Index a table's rows by app.

    :param rows: The rows.
    :param table: The table.
    :return: Each app's row.
    """
    return {int(str(row["appid"])): row for row in rows.tables[table]}


def test_library_writes_owned_games_and_their_playtime() -> None:
    """Each owned app is a row, family-shared ones flagged; each played one has its playtime."""
    rows, findings = Rows(), Findings()

    library(owned(), played(), rows, findings)

    games = by_appid(rows, "owned_game")
    assert games[620] == {
        "appid": 620,
        "library_name": "Portal 2",
        "sort_as": None,
        "img_icon_url": "2e478fc6874d06ae5baf0d147f6f21203291aa02",
        "capsule_filename": "library_600x900.jpg",
        "has_workshop": True,
        "has_market": False,
        "has_dlc": True,
        "has_community_visible_stats": True,
        "has_leaderboards": None,
        "family_shared": None,
    }
    assert (games[108600]["sort_as"], games[108600]["family_shared"]) == ("Zomboid", True)
    times = by_appid(rows, "playtime")
    assert times[620] == {
        "appid": 620,
        "playtime_forever": 1260,
        "playtime_2weeks": 95,
        "playtime_windows_forever": 1200,
        "playtime_mac_forever": 0,
        "playtime_linux_forever": 0,
        "playtime_deck_forever": 60,
        "playtime_disconnected": 0,
        "first_playtime": "2023-11-14 22:13:20",
        "first_windows_playtime": "2023-11-14 22:13:20",
        "first_mac_playtime": None,
        "first_linux_playtime": None,
        "first_deck_playtime": "2025-10-09 08:53:20",
        "last_playtime": "2025-11-24 16:00:00",
        "last_windows_playtime": "2025-11-13 02:13:20",
        "last_mac_playtime": None,
        "last_linux_playtime": None,
        "last_deck_playtime": "2025-11-24 16:00:00",
    }
    assert findings.unknown == Counter()
    assert not +findings.mismatches


def test_the_library_fills_the_playtime_play_dates_lack() -> None:
    """An app the play dates don't list takes the library's minutes and last play, if played."""
    rows, findings = Rows(), Findings()

    library(owned(), played(), rows, findings)

    times = by_appid(rows, "playtime")
    assert times[570] == {
        "appid": 570,
        "playtime_forever": 30,
        "playtime_2weeks": None,
        "playtime_windows_forever": 30,
        "playtime_mac_forever": 0,
        "playtime_linux_forever": 0,
        "playtime_deck_forever": 0,
        "playtime_disconnected": 0,
        "last_playtime": "2020-09-13 12:26:40",
    }
    assert 108600 not in times  # never played


def test_play_dates_win_over_the_library_playtime() -> None:
    """Where both have an app, the play dates' figures stand, and a differing one is reported."""
    data = read("last_played_times")
    game = data["response"]["games"][0]  # type: ignore[index]  # ty: ignore[not-subscriptable]  # the fixture's shape is known
    game.update(playtime_forever=1300, last_playtime=1764000100)
    rows, findings = Rows(), Findings()

    library(owned(), LastPlayedTimesAnswer.model_validate(data), rows, findings)

    times = by_appid(rows, "playtime")
    assert (times[620]["playtime_forever"], times[620]["last_playtime"]) == (
        1300,
        "2025-11-24 16:01:40",
    )
    assert +findings.mismatches == Counter(
        {"owned_games.playtime_forever": 1, "owned_games.rtime_last_played": 1}
    )


def test_a_figure_one_answer_leaves_out_counts_as_zero() -> None:
    """The library leaves out a zero the play dates send, such as ``playtime_2weeks``."""
    library_answer = OwnedGamesAnswer.model_validate(
        {"response": {"game_count": 1, "games": [{"appid": 570, "playtime_forever": 30}]}}
    )
    dated = {"appid": 570, "playtime_forever": 30, "playtime_2weeks": 0, "last_playtime": 0}
    dates = LastPlayedTimesAnswer.model_validate({"response": {"games": [dated]}})
    findings = Findings()

    library(library_answer, dates, Rows(), findings)

    assert not +findings.mismatches


def test_the_game_count_leaves_out_family_shared_games() -> None:
    """Steam's ``game_count`` counts the account's own games, not those a family shares."""
    games = [{"appid": 570}, {"appid": 620, "family_shared": True}]
    library_answer = OwnedGamesAnswer.model_validate(
        {"response": {"game_count": 1, "games": games}}
    )
    findings = Findings()

    library(library_answer, None, Rows(), findings)

    assert not +findings.mismatches


def test_a_played_app_outside_the_library_keeps_its_playtime() -> None:
    """Play dates list apps the library doesn't hold, such as one since refunded."""
    rows = Rows()

    library(owned(), played(), rows, Findings())

    assert 1172470 not in by_appid(rows, "owned_game")
    assert by_appid(rows, "playtime")[1172470]["playtime_forever"] == 45


def test_either_answer_alone_is_loaded() -> None:
    """Without play dates the library's playtime stands; without a library, the play dates."""
    alone, dates = Rows(), Rows()

    library(owned(), None, alone, Findings())
    library(None, played(), dates, Findings())

    assert sorted(by_appid(alone, "playtime")) == [570, 620]
    assert sorted(by_appid(dates, "playtime")) == [620, 1172470]
    assert "owned_game" not in dates.tables


def test_private_apps() -> None:
    """Each private app is a row."""
    rows, findings = Rows(), Findings()

    private(PrivateAppsAnswer.model_validate(read("private_apps")), rows, findings)

    assert rows.tables["private_app"] == [{"appid": 108600}]
    assert findings.unknown == Counter()


def progress(index: int) -> AchievementProgressItem:
    """
    Read one app's recorded achievement progress.

    :param index: Its place in the recorded answer.
    :return: It, validated.
    """
    items = read("achievement_progress")["response"]["achievement_progress"]  # type: ignore[index]  # ty: ignore[not-subscriptable]  # the fixture's shape is known
    return AchievementProgressItem.model_validate(items[index])


def test_achievements_leave_out_what_derives_from_the_counts() -> None:
    """The percentage and whether every one is unlocked follow from the counts, and are checked."""
    rows, findings = Rows(), Findings()

    achievements(progress(0), rows, findings)
    achievements(progress(1), rows, findings)

    assert rows.tables["achievement_progress"][0] == {
        "appid": 620,
        "unlocked": 30,
        "total": 51,
        "cache_time": "2025-11-24 16:01:40",
        "vetted": True,
        "groups_completed_base": 1,
        "groups_total_base": 2,
        "groups_completed_dlc": 0,
        "groups_total_dlc": 1,
        "base_game_total": 50,
    }
    assert findings.unknown == Counter()
    assert findings.mismatches == Counter(
        {"achievement_progress.percentage": 0, "achievement_progress.all_unlocked": 0}
    )


def test_a_percentage_that_disagrees_is_reported() -> None:
    """A percentage that doesn't follow from the counts is counted."""
    findings = Findings()
    wrong = progress(0).model_copy(update={"percentage": 50.0, "all_unlocked": True})

    achievements(wrong, Rows(), findings)

    assert findings.mismatches == Counter(
        {"achievement_progress.percentage": 1, "achievement_progress.all_unlocked": 1}
    )


def test_notes_keep_their_game_and_dates() -> None:
    """A note is a row of its game, Steam's or a shortcut, which has no appid."""
    shortcut = {
        "id": "note-2",
        "appid": 0,
        "shortcut_name": "A non-Steam game",
        "shortcutid": 3000000001,
        "ordinal": 0,
        "title": "Another",
        "content": "",
        "time_created": 1760000000,
        "time_modified": 1760000000,
    }
    data = read("game_notes")
    data["response"]["notes"].append(shortcut)  # type: ignore[index]  # ty: ignore[not-subscriptable]  # the fixture's shape is known
    rows, findings = Rows(), Findings()

    notes(GameNotesAnswer.model_validate(data), rows, findings)

    assert rows.tables["game_note"] == [
        {
            "note_id": "note-1",
            "appid": 620,
            "shortcut_name": None,
            "shortcutid": None,
            "ordinal": 0,
            "title": "A note",
            "content": "[p]What the note says.[/p]",
            "time_created": "2025-10-09 08:53:20",
            "time_modified": "2025-10-20 22:40:00",
        },
        {
            "note_id": "note-2",
            "appid": None,
            "shortcut_name": "A non-Steam game",
            "shortcutid": 3000000001,
            "ordinal": 0,
            "title": "Another",
            "content": "",
            "time_created": "2025-10-09 08:53:20",
            "time_modified": "2025-10-09 08:53:20",
        },
    ]
    assert findings.unknown == Counter()


def test_empty_answers_give_no_rows() -> None:
    """An answer without its response object lists nothing."""
    rows = Rows()

    library(OwnedGamesAnswer(), LastPlayedTimesAnswer(), rows, Findings())
    private(PrivateAppsAnswer(), rows, Findings())
    notes(GameNotesAnswer(), rows, Findings())

    assert not rows.tables
