"""Turn IGDB's answer about an app into the app's row: its game and how long it takes."""

from typing import TYPE_CHECKING

from steam_manager.db.schema.igdb import IgdbApp
from steam_manager.loader.rows import MalformedAnswerError

if TYPE_CHECKING:
    from steam_manager.igdb import IgdbAppAnswer, TimeToBeat
    from steam_manager.loader.rows import Findings, Rows

__all__ = ["times"]


def times(appid: int, answer: IgdbAppAnswer, rows: Rows, findings: Findings) -> None:
    """
    Turn IGDB's answer about an app into its one row, or none when it names no game.

    An appid naming several games takes the one with the most submissions, then the lowest id;
    a game with a time beats one without. Times are floored to whole minutes.

    :param appid: The app.
    :param answer: IGDB's rows about the appid, and the times of the games they name.
    :param rows: Where the row goes.
    :param findings: Where fields nothing stores are counted.
    :raise MalformedAnswerError: When a row names another appid, or IGDB sent two times for one
        game.
    """
    findings.rest(answer, "igdb_app", {"external_games", "game_time_to_beats"})
    names: dict[int, str | None] = {}
    for external in answer.external_games:
        findings.rest(external, "igdb_app.external_games[]", {"id", "uid", "game"})
        if external.uid != str(appid):
            message = f"igdb_app names appid {external.uid}, not {appid}"
            raise MalformedAnswerError(message)
        game = external.game
        findings.rest(game, "igdb_app.external_games[].game", {"id", "name"})
        if game is not None:
            names.setdefault(game.id, game.name)
    timed: dict[int, TimeToBeat] = {}
    for entry in answer.game_time_to_beats:
        findings.rest(
            entry,
            "igdb_app.game_time_to_beats[]",
            {"id", "game_id", "hastily", "normally", "completely", "count"},
        )
        if entry.game_id in timed:
            # IGDB keeps one per game (the spike of 2026-12-09): which one counts isn't known.
            message = f"igdb_app has two times for game {entry.game_id}"
            raise MalformedAnswerError(message)
        timed[entry.game_id] = entry
    if not names:
        return
    chosen = max(names, key=lambda game: _rank(game, timed.get(game)))
    time = timed.get(chosen)
    rows.add(
        IgdbApp,
        appid=appid,
        igdb_game_id=chosen,
        igdb_game_name=names[chosen],
        igdb_hastily_minutes=_minutes(None if time is None else time.hastily),
        igdb_normally_minutes=_minutes(None if time is None else time.normally),
        igdb_completely_minutes=_minutes(None if time is None else time.completely),
        igdb_time_to_beat_count=None if time is None else time.count,
    )


def _rank(game: int, time: TimeToBeat | None) -> tuple[bool, int, int]:
    """
    Rank a game the appid names: the highest is the app's game.

    :param game: The game's IGDB id.
    :param time: Its time to beat, if IGDB has one.
    :return: Whether it has a time, its submissions, then its id negated, so the lower wins.
    """
    if time is None:
        return False, 0, -game
    return True, time.count or 0, -game


def _minutes(seconds: int | None) -> int | None:
    """
    Floor seconds to whole minutes, as Augmented Steam's server floors HowLongToBeat's.

    :param seconds: IGDB's figure, if it has one.
    :return: The whole minutes, or ``None``.
    """
    return None if seconds is None else seconds // 60
