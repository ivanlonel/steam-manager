"""
The tracked apps report: every app with a tracking status or in a custom list.

The tracking status, its date and the custom lists come after the name, then the followed
report's columns. An app no sync has fetched yet shows them with blank store columns.
"""

from typing import TYPE_CHECKING

from sqlalchemy import select, union

from steam_manager.db.reports.followed import catalog_report
from steam_manager.db.reports.store_columns import tracking_columns
from steam_manager.db.user_tables import CustomListApp, TrackedApp

if TYPE_CHECKING:
    from steam_manager.db.reports.scores import Report

__all__ = ["tracked"]


def tracked(home_country: str) -> Report:
    """
    Build the tracked apps report, ordered by appid.

    :param home_country: The profile's home country.
    :return: The query behind ``v_tracked``.
    """
    item = union(select(TrackedApp.appid), select(CustomListApp.appid)).subquery("w")
    appid = item.c.appid
    return catalog_report(item, appid, home_country, tracking_columns(appid)).order_by(appid)
