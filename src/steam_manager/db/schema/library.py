"""
The signed-in account's library: apps, play times, achievement progress, notes, private apps.

They come from archived answers like the rest of the Steam tables, so they are dropped,
recreated and rebuilt with them.
"""

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.base import STRICT, STRICT_WITHOUT_ROWID, SteamBase

__all__ = ["AchievementProgress", "GameNote", "OwnedGame", "Playtime", "PrivateApp"]


class OwnedGame(SteamBase):
    """An app in the library, family-shared ones included."""

    __tablename__ = "owned_game"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    library_name: Mapped[str | None]
    """Its name in the library: often not the store's, which some delisted apps lack."""
    sort_as: Mapped[str | None]
    """The name the library sorts it by, when not its name."""
    img_icon_url: Mapped[str | None]
    """The hash naming its icon."""
    capsule_filename: Mapped[str | None]
    """The file name of its library capsule."""
    has_workshop: Mapped[bool | None]
    """Whether it has a workshop."""
    has_market: Mapped[bool | None]
    """Whether its items trade on the community market."""
    has_dlc: Mapped[bool | None]
    """Whether it has downloadable content."""
    has_community_visible_stats: Mapped[bool | None]
    """Whether its stats show in the community."""
    has_leaderboards: Mapped[bool | None]
    """Whether it has leaderboards."""
    family_shared: Mapped[bool | None]
    """Whether the library holds it through a family member's licence."""


class Playtime(SteamBase):
    """How long, in minutes, and when an app was played. Not every played app is in the library."""

    __tablename__ = "playtime"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    playtime_forever: Mapped[int | None]
    """Minutes played ever."""
    playtime_2weeks: Mapped[int | None]
    """Minutes played in the last two weeks."""
    playtime_windows_forever: Mapped[int | None]
    """Minutes played on Windows."""
    playtime_mac_forever: Mapped[int | None]
    """Minutes played on macOS."""
    playtime_linux_forever: Mapped[int | None]
    """Minutes played on Linux."""
    playtime_deck_forever: Mapped[int | None]
    """Minutes played on a Steam Deck."""
    playtime_disconnected: Mapped[int | None]
    """Minutes played offline."""
    first_playtime: Mapped[str | None]
    """When it was first played."""
    first_windows_playtime: Mapped[str | None]
    """When it was first played on Windows."""
    first_mac_playtime: Mapped[str | None]
    """When it was first played on macOS."""
    first_linux_playtime: Mapped[str | None]
    """When it was first played on Linux."""
    first_deck_playtime: Mapped[str | None]
    """When it was first played on a Steam Deck."""
    last_playtime: Mapped[str | None]
    """When it was last played."""
    last_windows_playtime: Mapped[str | None]
    """When it was last played on Windows."""
    last_mac_playtime: Mapped[str | None]
    """When it was last played on macOS."""
    last_linux_playtime: Mapped[str | None]
    """When it was last played on Linux."""
    last_deck_playtime: Mapped[str | None]
    """When it was last played on a Steam Deck."""


class AchievementProgress(SteamBase):
    """How far the account got through an app's achievements."""

    __tablename__ = "achievement_progress"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    unlocked: Mapped[int | None]
    """How many it unlocked."""
    total: Mapped[int | None]
    """How many the app has."""
    cache_time: Mapped[str | None]
    """When Steam worked the figures out."""
    vetted: Mapped[bool | None]
    """Whether Steam vetted the app's achievements."""
    groups_completed_base: Mapped[int | None]
    """The base game's achievement groups completed."""
    groups_total_base: Mapped[int | None]
    """The base game's achievement groups."""
    groups_completed_dlc: Mapped[int | None]
    """The downloadable content's achievement groups completed."""
    groups_total_dlc: Mapped[int | None]
    """The downloadable content's achievement groups."""
    base_game_total: Mapped[int | None]
    """How many achievements the base game has."""


class GameNote(SteamBase):
    """A note the account wrote about a game: a Steam app, or a non-Steam shortcut."""

    __tablename__ = "game_note"
    __table_args__ = STRICT_WITHOUT_ROWID

    note_id: Mapped[str] = mapped_column(primary_key=True)
    """The note."""
    appid: Mapped[int | None] = mapped_column(ForeignKey(App.appid))
    """The app, or blank for a non-Steam shortcut."""
    shortcut_name: Mapped[str | None]
    """The shortcut's name, for a non-Steam game."""
    shortcutid: Mapped[int | None]
    """The shortcut, for a non-Steam game."""
    ordinal: Mapped[int | None]
    """Its place among the game's notes."""
    title: Mapped[str | None]
    """Its title."""
    content: Mapped[str | None]
    """Its text, in Steam's markup."""
    time_created: Mapped[str | None]
    """When it was written."""
    time_modified: Mapped[str | None]
    """When it was last changed."""


class PrivateApp(SteamBase):
    """An app the account marked private."""

    __tablename__ = "private_app"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
