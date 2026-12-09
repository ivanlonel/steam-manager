"""
The tables holding the user's own data: tracking statuses and custom lists.

They aren't Steam's: nothing rebuilds them, so the Steam schema's drop never sees them, and
Alembic migrates them. None of them points at a Steam table, so an app can have a status before
any sync knows it, and a rebuild of the Steam tables can't touch them.
"""

from typing import ClassVar

from sqlalchemy import ForeignKey, PrimaryKeyConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from steam_manager.db.schema.base import STRICT_WITHOUT_ROWID, SteamBase

__all__ = ["CustomList", "CustomListApp", "TrackedApp", "TrackingStatus", "UserBase"]


class UserBase(DeclarativeBase):
    """
    The base of every table holding the user's own data: never dropped, migrated by Alembic.

    Its columns take the types the Steam tables' do, which STRICT tables allow.
    """

    type_annotation_map: ClassVar = SteamBase.type_annotation_map
    """The column type each Python type gets."""


class TrackingStatus(UserBase):
    """A tracking status the user can give an app: a default one, or one the user added."""

    __tablename__ = "tracking_status"
    __table_args__ = STRICT_WITHOUT_ROWID

    name: Mapped[str] = mapped_column(primary_key=True)
    """The status's name."""
    position: Mapped[int] = mapped_column(unique=True)
    """Where it comes among the statuses: one added goes last."""


class TrackedApp(UserBase):
    """An app the user gave a tracking status."""

    __tablename__ = "tracked_app"
    __table_args__ = STRICT_WITHOUT_ROWID

    appid: Mapped[int] = mapped_column(primary_key=True)
    """The app, which no sync may have fetched yet."""
    tracking_status: Mapped[str] = mapped_column(
        ForeignKey(TrackingStatus.name, onupdate="CASCADE")
    )
    """Its status: renamed with it, and a status an app has can't be deleted."""
    tracking_status_changed: Mapped[str]
    """The local date the user last changed it, as ``YYYY-MM-DD``."""


class CustomList(UserBase):
    """A custom list: a named set of apps, which stays while empty until it is deleted."""

    __tablename__ = "custom_list"
    __table_args__ = STRICT_WITHOUT_ROWID

    name: Mapped[str] = mapped_column(primary_key=True)
    """The list's name."""


class CustomListApp(UserBase):
    """An app in a custom list; an app can be in many."""

    __tablename__ = "custom_list_app"
    # Keyed by app first: the reports look an app's lists up by its appid.
    __table_args__ = (PrimaryKeyConstraint("appid", "custom_list"), STRICT_WITHOUT_ROWID)

    custom_list: Mapped[str] = mapped_column(
        ForeignKey(CustomList.name, onupdate="CASCADE", ondelete="CASCADE")
    )
    """The list: renamed with it, and deleted with it."""
    appid: Mapped[int]
    """The app, which no sync may have fetched yet."""
