"""Ask IGDB which games an app is, and how long they take to beat."""

from typing import Final

from steam_manager.steam.models.base import SteamModel

__all__ = ["IGDB", "ExternalGame", "IgdbAppAnswer", "IgdbGame", "TimeToBeat"]

IGDB: Final = "igdb"
"""The source of the answers built from IGDB's."""


class IgdbGame(SteamModel):
    """An IGDB game, as an external game names it."""

    id: int
    """IGDB's id of the game."""
    name: str | None = None
    """The game's name on IGDB."""


class ExternalGame(SteamModel):
    """IGDB's record that an id on another service, here a Steam appid, is one of its games."""

    id: int
    """IGDB's id of the record."""
    uid: str
    """The other service's id: the appid, as text."""
    game: IgdbGame | None = None
    """The game the appid is."""


class TimeToBeat(SteamModel):
    """
    How long a game takes to beat, averaged over IGDB's users' submissions, in seconds.

    A figure IGDB has no submission for is left out, or sent as ``null``: either reads as blank.
    """

    id: int
    """IGDB's id of the record."""
    game_id: int
    """The game it times."""
    hastily: int | None = None
    """To its credits, without spending notable time on extras."""
    normally: int | None = None
    """To its credits, mixing in some extras."""
    completely: int | None = None
    """To 100% completion."""
    count: int | None = None
    """How many submissions the figures average."""


class IgdbAppAnswer(SteamModel):
    """
    What IGDB says about one app, built from its two answers: each row as IGDB sent it.

    Both lists are always built, empty for an appid IGDB doesn't know: an answer missing one is
    malformed.
    """

    external_games: tuple[ExternalGame, ...]
    """The rows that name the appid, each with its game."""
    game_time_to_beats: tuple[TimeToBeat, ...]
    """The times of the games those rows name."""
