"""The table of IGDB's time to beat: the game an app is on IGDB, and how long it takes."""

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.base import STRICT, SteamBase

__all__ = ["IgdbApp"]


class IgdbApp(SteamBase):
    """
    The IGDB game an app is, and how long IGDB's users took to beat it.

    An app IGDB knows of no game for has no row; a game IGDB has no time for has blank times.
    """

    __tablename__ = "igdb_app"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    igdb_game_id: Mapped[int]
    """IGDB's id of the game: the one with the most submissions, when the appid names several."""
    igdb_game_name: Mapped[str | None]
    """The game's name on IGDB, to tell a wrong match."""
    igdb_hastily_minutes: Mapped[int | None]
    """The time to its credits, without spending notable time on extras, in whole minutes."""
    igdb_normally_minutes: Mapped[int | None]
    """The time to its credits, mixing in some extras, in whole minutes."""
    igdb_completely_minutes: Mapped[int | None]
    """The time to 100% completion, in whole minutes."""
    igdb_time_to_beat_count: Mapped[int | None]
    """How many submissions the times average."""
