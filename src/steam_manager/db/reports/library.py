"""
The library reports: every owned app with its store columns and play times, and achievements.

An app the home store didn't describe shows the store that did, named in ``store_country``,
with no price, as the wishlist report shows it. An owned app never played shows 0 minutes.
"""

from typing import TYPE_CHECKING

from sqlalchemy import and_, case, exists, literal, select
from sqlalchemy.orm import aliased
from sqlalchemy.sql.functions import coalesce

from steam_manager.db.reports.scores import labelled
from steam_manager.db.reports.store_columns import Store, content_descriptors
from steam_manager.db.reports.wishlist import history_and_players, scored_store_columns
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.library import AchievementProgress, OwnedGame, Playtime, PrivateApp

if TYPE_CHECKING:
    from steam_manager.db.reports.scores import Columns, Report

__all__ = ["achievement_status", "owned"]


def owned(home_country: str) -> Report:
    """
    Build the library report, ordered by appid.

    :param home_country: The profile's home country.
    :return: The query behind ``v_owned``.
    """
    item = aliased(OwnedGame, name="w")
    played = aliased(Playtime, name="g")
    store = Store.aliases()
    app, named = store.app, store.listed
    success = coalesce(app.success, 15)
    columns: Columns = {
        "appid": item.appid,
        "item_type": literal(0),
        "success": success,
        "visible": success == 1,
        "store_country": app.store_country,
        "name": named.name,
        "is_private": exists().where(PrivateApp.appid == item.appid),
        **scored_store_columns(store, home_country),
        "library_name": item.library_name,
        "playtime_forever": coalesce(played.playtime_forever, 0),
        "playtime_windows_forever": coalesce(played.playtime_windows_forever, 0),
        "playtime_mac_forever": coalesce(played.playtime_mac_forever, 0),
        "playtime_linux_forever": coalesce(played.playtime_linux_forever, 0),
        "playtime_deck_forever": coalesce(played.playtime_deck_forever, 0),
        "rtime_last_played": played.last_playtime,
        "has_workshop": item.has_workshop,
        "has_market": item.has_market,
        "has_dlc": item.has_dlc,
        "content_descriptorids": content_descriptors(named),
        "playtime_disconnected": coalesce(played.playtime_disconnected, 0),
        "sort_as": item.sort_as,
        "has_community_visible_stats": item.has_community_visible_stats,
        "has_leaderboards": item.has_leaderboards,
        # Steam leaves out a zero, so a game not played lately shows blank, as the notebook did.
        "playtime_2weeks": case((played.playtime_2weeks != 0, played.playtime_2weeks)),
        "family_shared": item.family_shared,
        **history_and_players(store),
    }
    return (
        store.report(columns, item, item.appid, home_country)
        .outerjoin(played, played.appid == item.appid)
        .order_by(item.appid)
    )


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
