"""The name an app shows, whichever source gives it one."""

from typing import TYPE_CHECKING

from sqlalchemy import func, select

from steam_manager.db.schema.app_info import AppInfo
from steam_manager.db.schema.library import OwnedGame

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement, SQLColumnExpression

__all__ = ["app_name"]


def app_name(
    stored: SQLColumnExpression[str | None], appid: SQLColumnExpression[int]
) -> ColumnElement[str | None]:
    """
    Name an app as the store does, or else the library, or else what Steam's client is told.

    :param stored: The store's name for it, from the query's own ``app``.
    :param appid: Its appid in the query.
    :return: The name; blank when none of the three gives one.
    """
    # Looked up by key: joined instead, a search by name would read the whole library.
    library = select(OwnedGame.library_name).where(OwnedGame.appid == appid).scalar_subquery()
    client = select(AppInfo.name).where(AppInfo.appid == appid).scalar_subquery()
    return func.coalesce(stored, library, client)
