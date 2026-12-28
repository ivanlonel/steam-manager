"""
The account's lists: the wishlist and followed apps, and signed in, ignored apps and more.

More is the wishlist's categories and the tags the user applied. The library collections come from
the Steam client on this computer, signed in or not.

They come from archived answers like the rest of the Steam tables, so they are dropped,
recreated and rebuilt with them.
"""

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.base import STRICT, STRICT_WITHOUT_ROWID, SteamBase

__all__ = [
    "AppliedTag",
    "FollowedApp",
    "IgnoredApp",
    "LibraryCollectionApp",
    "WishlistCategory",
    "WishlistItem",
    "WishlistItemCategory",
]


class WishlistItem(SteamBase):
    """An app on the account's wishlist."""

    __tablename__ = "wishlist_item"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    position: Mapped[int] = mapped_column(unique=True)
    """Its place in the order Steam answered with."""
    priority: Mapped[int | None]
    """The number Steam keeps for its rank, which can skip some; blank when unranked."""
    date_added: Mapped[str | None]
    """When it was added."""


class FollowedApp(SteamBase):
    """An app the account follows."""

    __tablename__ = "followed_app"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""


class IgnoredApp(SteamBase):
    """An app the account ignores in the store."""

    __tablename__ = "ignored_app"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    reason: Mapped[str | None]
    """Why: ``not interested``, ``owned elsewhere``, or Steam's number for another reason."""


class WishlistCategory(SteamBase):
    """A category the account sorts its wishlist into."""

    __tablename__ = "wishlist_category"
    __table_args__ = STRICT

    categoryid: Mapped[int] = mapped_column(primary_key=True)
    """The category."""
    name: Mapped[str | None]
    """Its name."""
    notification_opt_in: Mapped[bool | None]
    """Whether the account is told about its apps' sales."""


class WishlistItemCategory(SteamBase):
    """A wishlisted app's place in a category."""

    __tablename__ = "wishlist_item_category"
    __table_args__ = STRICT_WITHOUT_ROWID

    appid: Mapped[int] = mapped_column(ForeignKey(WishlistItem.appid), primary_key=True)
    """The app."""
    categoryid: Mapped[int] = mapped_column(
        ForeignKey(WishlistCategory.categoryid), primary_key=True
    )
    """The category."""


class AppliedTag(SteamBase):
    """A tag the user applied to an app, or reported on it, of the apps whose page was read."""

    __tablename__ = "applied_tag"
    __table_args__ = STRICT_WITHOUT_ROWID

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    tagid: Mapped[int] = mapped_column(primary_key=True)
    """The tag, which Steam's list of tags may not have."""
    name: Mapped[str | None]
    """Its name, as the app's store page gives it."""
    vote: Mapped[str]
    """``applied``, or ``reported`` for one the user told Steam is wrong for the app."""


class LibraryCollectionApp(SteamBase):
    """An app of a library collection, a group of games in the library of the Steam client."""

    __tablename__ = "library_collection_app"
    __table_args__ = STRICT_WITHOUT_ROWID

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    collectionid: Mapped[str] = mapped_column(primary_key=True)
    """The collection, by Steam's own id for it."""
    collection: Mapped[str]
    """Its name, which another collection can have too."""
