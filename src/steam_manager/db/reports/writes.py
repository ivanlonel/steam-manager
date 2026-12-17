"""The write log's report: every change to the account's lists sent to Steam, newest first."""

from typing import TYPE_CHECKING

from sqlalchemy import select

from steam_manager.db.reports.scores import labelled
from steam_manager.db.schema.apps import App
from steam_manager.db.user_tables import SteamWrite

if TYPE_CHECKING:
    from steam_manager.db.reports.scores import Columns, Report

__all__ = ["steam_writes"]


def steam_writes() -> Report:
    """
    Build the write log's report: the log, with the name of each app a sync has fetched.

    :return: The query behind ``v_steam_writes``.
    """
    columns: Columns = {
        "writeid": SteamWrite.writeid,
        "written_at": SteamWrite.written_at,
        "action": SteamWrite.action,
        "appid": SteamWrite.appid,
        "name": App.name,
        "reason": SteamWrite.reason,
        "rank": SteamWrite.rank,
        "category": SteamWrite.category,
        "tag": SteamWrite.tag,
        "outcome": SteamWrite.outcome,
        "before": SteamWrite.before,
    }
    return (
        select(*labelled(columns))
        .select_from(SteamWrite)
        .outerjoin(App, App.appid == SteamWrite.appid)
        .order_by(SteamWrite.writeid.desc())
    )
