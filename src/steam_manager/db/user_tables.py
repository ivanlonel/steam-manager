"""
The tables holding the user's own data: statuses, lists, the write log and the export record.

They aren't Steam's: nothing rebuilds them, so the Steam schema's drop never sees them, and
Alembic migrates them. None of them points at a Steam table, so an app can have a status before
any sync knows it, and a rebuild of the Steam tables can't touch them.
"""

from typing import ClassVar

from sqlalchemy import ForeignKey, PrimaryKeyConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from steam_manager.db.schema.base import STRICT, STRICT_WITHOUT_ROWID, SteamBase

__all__ = [
    "CloudExport",
    "CloudExportApp",
    "CloudExportName",
    "CustomList",
    "CustomListApp",
    "SteamWrite",
    "TrackedApp",
    "TrackingStatus",
    "UserBase",
]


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


class SteamWrite(UserBase):
    """
    A change to one of the account's lists sent to Steam: the write log keeps each.

    No answer in the raw archive tells what the list held before it, so nothing could rebuild it.
    """

    __tablename__ = "steam_write"
    __table_args__ = STRICT

    writeid: Mapped[int] = mapped_column(primary_key=True)
    """Its place in the log: a later one has a higher number."""
    written_at: Mapped[str]
    """When it was sent, in UTC, as ``YYYY-MM-DD HH:MM:SS``, as the Steam tables have dates."""
    action: Mapped[str]
    """What was asked, such as ``wishlist remove``."""
    appid: Mapped[int]
    """The app, which no sync may have fetched yet."""
    reason: Mapped[str | None]
    """Why the app was to be ignored, or ``None`` for any other action."""
    outcome: Mapped[str]
    """
    ``unanswered`` until Steam answers, then ``done``, or ``failed:`` and why.

    A run cut off before the answer was logged leaves ``unanswered``: Steam may have changed it.
    """
    before: Mapped[str | None]
    """
    What the change loses, as a JSON object: a wishlist item's rank, priority, date and
    categories, or why the app was ignored. ``None`` when it loses nothing.
    """
    rank: Mapped[int | None]
    """The rank a ranking gave the app, or ``None`` for any other action."""
    category: Mapped[str | None]
    """The wishlist category the app was put in or taken out of, or ``None``."""
    tag: Mapped[str | None]
    """The tag applied to the app, reported on it or withdrawn from it, or ``None``."""


class CloudExport(UserBase):
    """
    The last export to a cloud copy, which an import compares the copy with.

    Nothing in the archive or the cloud tells what was sent, so nothing could rebuild it.
    """

    __tablename__ = "cloud_export"
    __table_args__ = STRICT_WITHOUT_ROWID

    cloud_copy: Mapped[str] = mapped_column(primary_key=True)
    """The cloud copy, by its name in the profile's settings."""
    exported_at: Mapped[str]
    """When the export began, in UTC, as ``YYYY-MM-DD HH:MM:SS``."""


class CloudExportApp(UserBase):
    """What an export sent of an app, as its cloud copy holds it."""

    __tablename__ = "cloud_export_app"
    __table_args__ = STRICT_WITHOUT_ROWID

    cloud_copy: Mapped[str] = mapped_column(
        ForeignKey(CloudExport.cloud_copy, onupdate="CASCADE", ondelete="CASCADE"),
        primary_key=True,
    )
    """The cloud copy; its record goes with it."""
    appid: Mapped[int] = mapped_column(primary_key=True)
    """The app."""
    # Names, not keys: a status or a list renamed or deleted here is in the copy all the same.
    tracking_status: Mapped[str | None]
    """The tracking status sent, or ``None`` for none."""
    custom_lists: Mapped[str]
    """The custom lists sent, as a JSON array of their names."""


class CloudExportName(UserBase):
    """A tracking status or a custom list an export sent, which no app may have."""

    __tablename__ = "cloud_export_name"
    __table_args__ = STRICT_WITHOUT_ROWID

    cloud_copy: Mapped[str] = mapped_column(
        ForeignKey(CloudExport.cloud_copy, onupdate="CASCADE", ondelete="CASCADE"),
        primary_key=True,
    )
    """The cloud copy; its record goes with it."""
    kind: Mapped[str] = mapped_column(primary_key=True)
    """``status`` or ``list``."""
    name: Mapped[str] = mapped_column(primary_key=True)
    """Its name."""
