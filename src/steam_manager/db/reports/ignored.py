"""
The ignored apps report: every app the account ignores, why, and its catalog and store columns.

The columns are the followed apps report's, with the reason after the name, as the notebook's
Ignored tab has them.
"""

from typing import TYPE_CHECKING

from sqlalchemy.orm import aliased

from steam_manager.db.reports.followed import catalog_report
from steam_manager.db.schema.account import IgnoredApp

if TYPE_CHECKING:
    from steam_manager.db.reports.scores import Report

__all__ = ["ignored"]


def ignored(home_country: str) -> Report:
    """
    Build the ignored apps report.

    :param home_country: The profile's home country.
    :return: The query behind ``v_ignored``.
    """
    item = aliased(IgnoredApp, name="w")
    return catalog_report(item, item.appid, home_country, {"ignored_reason": item.reason})
