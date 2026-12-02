"""Turn the signed-in account's library into rows: its apps, play times, achievements, notes."""

import math
from typing import TYPE_CHECKING, Final

from steam_manager.db.schema.library import (
    AchievementProgress,
    GameNote,
    OwnedGame,
    Playtime,
    PrivateApp,
)
from steam_manager.loader.rows import iso

if TYPE_CHECKING:
    from steam_manager.loader.rows import Findings, Rows
    from steam_manager.steam.models.account import (
        AchievementProgressItem,
        GameNotesAnswer,
        GamesWithNotesAnswer,
        LastPlayedTimesAnswer,
        OwnedGamesAnswer,
        PrivateAppsAnswer,
    )

__all__ = ["MINUTES", "achievements", "library", "noted", "notes", "private"]

MINUTES: Final = (
    "playtime_forever",
    "playtime_2weeks",
    "playtime_windows_forever",
    "playtime_mac_forever",
    "playtime_linux_forever",
    "playtime_deck_forever",
    "playtime_disconnected",
)
"""The minutes both the library and the play dates send, under the same names."""
_DATES: Final = tuple(
    f"{when}_{platform}playtime"
    for when in ("first", "last")
    for platform in ("", "windows_", "mac_", "linux_", "deck_")
)
_LIBRARY: Final = (
    "sort_as",
    "img_icon_url",
    "capsule_filename",
    "has_workshop",
    "has_market",
    "has_dlc",
    "has_community_visible_stats",
    "has_leaderboards",
    "family_shared",
)


def library(
    owned: OwnedGamesAnswer | None,
    played: LastPlayedTimesAnswer | None,
    rows: Rows,
    findings: Findings,
) -> None:
    """
    Turn the library and the play dates into a row per owned app and per played one.

    The play dates win: the library's playtime only fills an app they don't list, if it was
    played, and where both list one, the library's figures are checked against theirs.

    :param owned: The ``GetOwnedGames`` answer, or ``None`` when none was archived.
    :param played: The ``ClientGetLastPlayedTimes`` answer, or ``None``.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores, and figures that disagree, are counted.
    """
    findings.rest(played, "last_played_times", {"response"})
    times = played.response if played else None
    findings.rest(times, "last_played_times.response", {"games"})
    dates = {entry.appid: entry for entry in times.games} if times else {}
    for entry in dates.values():
        findings.rest(entry, "last_played_times.response.games[]", {"appid", *MINUTES, *_DATES})
        rows.add(
            Playtime,
            appid=entry.appid,
            **{name: getattr(entry, name) for name in MINUTES},
            **{name: iso(getattr(entry, name)) for name in _DATES},
        )
    findings.rest(owned, "owned_games", {"response"})
    response = owned.response if owned else None
    # content_descriptorids: the full entry's are stored.
    findings.rest(response, "owned_games.response", {"game_count", "games"})
    games = response.games if response else ()
    if response is not None and response.game_count is not None:
        # Steam's count leaves out the games a family shares (checked live, 2026-12-02).
        own = sum(not game.family_shared for game in games)
        findings.same("owned_games.game_count", response.game_count, own)
    used = {"appid", "name", *_LIBRARY, *MINUTES, "rtime_last_played", "content_descriptorids"}
    for game in games:
        findings.rest(game, "owned_games.response.games[]", used)
        rows.add(
            OwnedGame,
            appid=game.appid,
            library_name=game.name,
            **{name: getattr(game, name) for name in _LIBRARY},
        )
        if (dated := dates.get(game.appid)) is not None:
            # Either answer can leave out a zero the other sends.
            for name in MINUTES:
                findings.same(
                    f"owned_games.{name}", getattr(game, name) or 0, getattr(dated, name) or 0
                )
            findings.same(
                "owned_games.rtime_last_played",
                game.rtime_last_played or 0,
                dated.last_playtime or 0,
            )
        elif game.playtime_forever or game.rtime_last_played:
            rows.add(
                Playtime,
                appid=game.appid,
                **{name: getattr(game, name) for name in MINUTES},
                last_playtime=iso(game.rtime_last_played),
            )


def private(answer: PrivateAppsAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the ``GetPrivateAppList`` answer into a row per app.

    :param answer: The answer.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores are counted.
    """
    response = answer.response
    found = response.private_apps if response else None
    findings.rest(answer, "private_apps", {"response"})
    findings.rest(response, "private_apps.response", {"private_apps"})
    findings.rest(found, "private_apps.response.private_apps", {"appids"})
    for appid in found.appids if found else ():
        rows.add(PrivateApp, appid=appid)


def achievements(answer: AchievementProgressItem, rows: Rows, findings: Findings) -> None:
    """
    Turn one app's achievement progress into its row, checking what derives from the counts.

    :param answer: The app's share of a ``GetAchievementsProgress`` answer.
    :param rows: Where the row goes.
    :param findings: Where fields nothing stores, and figures that disagree, are counted.
    """
    counts = ("groups_completed_base", "groups_total_base", "groups_completed_dlc")
    stored = ("unlocked", "total", "vetted", *counts, "groups_total_dlc", "base_game_total")
    findings.rest(
        answer,
        "achievement_progress",
        {"appid", "cache_time", "percentage", "all_unlocked", *stored},
    )
    unlocked, total = answer.unlocked or 0, answer.total or 0
    if answer.percentage is not None:
        derived = 100.0 * unlocked / total if total else 0.0
        # Steam sends a 32-bit float, so only its first digits follow.
        close = math.isclose(answer.percentage, derived, abs_tol=1e-4)
        findings.same("achievement_progress.percentage", stored=True, derived=close)
    if answer.all_unlocked is not None:
        findings.same(
            "achievement_progress.all_unlocked", answer.all_unlocked, 0 < total == unlocked
        )
    rows.add(
        AchievementProgress,
        appid=answer.appid,
        cache_time=iso(answer.cache_time),
        **{name: getattr(answer, name) for name in stored},
    )


def notes(answer: GameNotesAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn the ``GetNotesForGame`` answer into a row per note.

    :param answer: The answer.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores are counted.
    """
    response = answer.response
    findings.rest(answer, "game_notes", {"response"})
    findings.rest(response, "game_notes.response", {"notes"})
    plain = ("shortcut_name", "shortcutid", "ordinal", "title", "content")
    for note in response.notes if response else ():
        findings.rest(
            note,
            "game_notes.response.notes[]",
            {"id", "appid", "time_created", "time_modified", *plain},
        )
        rows.add(
            GameNote,
            note_id=note.id,
            appid=note.appid or None,  # a non-Steam game's note has none
            **{name: getattr(note, name) for name in plain},
            time_created=iso(note.time_created),
            time_modified=iso(note.time_modified),
        )


def noted(answer: GamesWithNotesAnswer, findings: Findings) -> set[str]:
    """
    Read which games have notes, keyed as their notes' answers are.

    :param answer: The ``GetGamesWithNotes`` answer.
    :param findings: Where fields nothing stores are counted.
    :return: Each game's appid, or ``shortcut-<id>`` for a non-Steam game.
    """
    response = answer.response
    findings.rest(answer, "games_with_notes", {"response"})
    findings.rest(response, "games_with_notes.response", {"games_with_notes"})
    # The notes hold the shortcut's name, and their count and last change follow from them.
    used = {"appid", "shortcutid", "shortcut_name", "last_modified", "note_count"}
    keys = set()
    for game in response.games_with_notes if response else ():
        findings.rest(game, "games_with_notes.response.games_with_notes[]", used)
        keys.add(str(game.appid) if game.appid else f"shortcut-{game.shortcutid}")
    return keys
