"""The account apps: every app on one of the account's lists, or organized by the user."""

from typing import TYPE_CHECKING, Final

from sqlalchemy import select, union

from steam_manager.db.schema.account import FollowedApp, IgnoredApp, WishlistItem
from steam_manager.db.schema.library import OwnedGame
from steam_manager.db.user_tables import CustomListApp, TrackedApp

if TYPE_CHECKING:
    from sqlalchemy import CompoundSelect, Select

__all__ = ["ACCOUNT_APPS", "ACCOUNT_SELECTS"]

ACCOUNT_SELECTS: Final[tuple[Select[int], ...]] = (
    select(WishlistItem.appid),
    select(FollowedApp.appid),
    select(OwnedGame.appid),
    select(IgnoredApp.appid),
    # The apps the user organized, which no sync may have fetched yet.
    select(TrackedApp.appid),
    select(CustomListApp.appid),
)
"""
The account apps' appids, a query for each list, with an app on several once in each.

Apart, for a union with another query: SQLite takes no union inside a union.
"""

ACCOUNT_APPS: Final[CompoundSelect[int]] = union(*ACCOUNT_SELECTS)
"""The account apps' appids, each once."""
