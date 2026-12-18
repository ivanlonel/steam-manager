"""The library report: each owned app's achievements."""

from typing import TYPE_CHECKING

from sqlalchemy import and_, case, select

from steam_manager.db.reports.scores import labelled
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.library import AchievementProgress

if TYPE_CHECKING:
    from steam_manager.db.reports.scores import Columns, Report

__all__ = ["achievement_status"]


def achievement_status() -> Report:
    """
    Build each owned app's achievement status: its name, the share unlocked, and whether all are.

    :return: The query behind ``v_achievement_status``.
    """
    progress = AchievementProgress
    columns: Columns = {
        "appid": progress.appid,
        "name": App.name,
        "unlocked": progress.unlocked,
        "total": progress.total,
        "percentage": case(
            (progress.total > 0, 100.0 * progress.unlocked / progress.total), else_=0.0
        ),
        "all_unlocked": and_(progress.total > 0, progress.unlocked == progress.total),
    }
    return (
        select(*labelled(columns))
        .select_from(progress)
        .outerjoin(App, App.appid == progress.appid)
        .order_by(progress.appid)
    )
