"""The applied tags report: each tag the user applied to an app, or reported on it."""

from typing import TYPE_CHECKING

from sqlalchemy import select

from steam_manager.db.reports.scores import labelled
from steam_manager.db.schema.account import AppliedTag
from steam_manager.db.schema.apps import App

if TYPE_CHECKING:
    from steam_manager.db.reports.scores import Columns, Report

__all__ = ["applied_tags"]


def applied_tags() -> Report:
    """
    Build the applied tags report: a row per app and tag, each tag's apps together, by name.

    :return: The query behind ``v_applied_tags``.
    """
    columns: Columns = {
        "appid": AppliedTag.appid,
        "name": App.name,
        "tagid": AppliedTag.tagid,
        "tag": AppliedTag.name,
        "vote": AppliedTag.vote,
    }
    return (
        select(*labelled(columns))
        .join(App, App.appid == AppliedTag.appid)
        .order_by(AppliedTag.name, App.name, AppliedTag.appid, AppliedTag.tagid)
    )
