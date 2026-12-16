"""
The wishlist report: every wishlisted app, in Steam's order, with its store columns.

An app the home store didn't describe shows the store that did, named in ``store_country``,
with no price, and counts as not sold at home.
"""

from typing import TYPE_CHECKING, Any

from sqlalchemy import Integer, case, exists, func, join, literal, select
from sqlalchemy.orm import aliased
from sqlalchemy.sql.functions import coalesce

from steam_manager.db.reports.scores import history_total, labelled, scores
from steam_manager.db.reports.store_columns import Store, genres, json_rows, store_columns
from steam_manager.db.schema.account import (
    FollowedApp,
    WishlistCategory,
    WishlistItem,
    WishlistItemCategory,
)
from steam_manager.db.schema.reviews import ReviewHistory

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement

    from steam_manager.db.reports.scores import Columns, Report

__all__ = [
    "history_and_players",
    "rank_order",
    "scored_store_columns",
    "wishlist",
    "wishlist_category_size",
]


def scored_store_columns(store: Store, home_country: str) -> Columns:
    """
    Build the columns the notebook's wishlist and library tabs show after the app's name.

    :param store: The report's aliases.
    :param home_country: The profile's home country.
    :return: The two scores, then the store columns, an app another store described counting
        as not sold at home.
    """
    app = store.app
    ranked = scores(store.totals)
    return {
        "bayes_avg": ranked["bayes_avg"],
        "wilson_score": ranked["wilson_score"],
        **store_columns(store, home_country),
        # Steam's spelling. Not sold at home, unless the home store described the app.
        "unvailable_for_country_restriction": case(
            (app.store_country == home_country, app.unavailable_for_country_restriction),
            else_=1,
        ),
    }


def history_and_players(store: Store) -> Columns:
    """
    Build the columns the notebook's wishlist and library tabs end with.

    :param store: The report's aliases.
    :return: The genres, whether the app is followed, its review history's totals and its
        players now.
    """
    named = store.listed
    return {
        "genres": genres(store.app),
        "is_followed": exists().where(FollowedApp.appid == named.appid),
        "hist_positive": history_total(ReviewHistory.recommendations_up, named.appid),
        "hist_negative": history_total(ReviewHistory.recommendations_down, named.appid),
        "current_players": named.current_players,
    }


def rank_order(item: type[WishlistItem]) -> tuple[ColumnElement[Any], ...]:
    """
    Order the wishlist as the store's page does, which makes an app's place its rank.

    :param item: The wishlist's items, or an alias of them.
    :return: The priority, blank for an unranked app and so last, then the date added and the
        appid, which break ties.
    """
    return (item.priority.asc().nulls_last(), item.date_added.asc(), item.appid.asc())


def wishlist(home_country: str) -> Report:
    """
    Build the wishlist report, in the order of the store's page, which numbers it.

    Filter it as a subquery: ``ROW_NUMBER`` runs after ``WHERE``, so a filter added to this query
    would number only the rows it keeps.

    :param home_country: The profile's home country.
    :return: The query behind ``v_wishlist``.
    """
    item = aliased(WishlistItem, name="w")
    store = Store.aliases()
    app, named = store.app, store.listed
    success = coalesce(app.success, 15)
    order = rank_order(item)
    columns: Columns = {
        "appid": item.appid,
        "priority": item.priority,
        "date_added": item.date_added,
        "item_type": literal(0),
        "success": success,
        "visible": success == 1,
        "store_country": app.store_country,
        "original_sort_order": func.row_number(type_=Integer).over(order_by=order),
        "name": named.name,
        # The notebook made a column per category; one list holds any account's.
        "wishlist_categories": json_rows(
            func.json_quote(WishlistCategory.name),
            WishlistCategory.categoryid,
            join(
                WishlistItemCategory,
                WishlistCategory,
                WishlistCategory.categoryid == WishlistItemCategory.categoryid,
            ),
            WishlistItemCategory.appid == item.appid,
        ),
        **scored_store_columns(store, home_country),
        **history_and_players(store),
    }
    return store.report(columns, item, item.appid, home_country).order_by(*order)


def wishlist_category_size() -> Report:
    """
    Build the category sizes: each wishlist category's name and how many apps it holds.

    Steam's own count comes with each category, and the loader checks it against these.

    :return: The query behind ``v_wishlist_category_size``.
    """
    columns: Columns = {
        "categoryid": WishlistCategory.categoryid,
        "name": WishlistCategory.name,
        "item_count": func.count(WishlistItemCategory.appid),
    }
    return (
        select(*labelled(columns))
        .select_from(WishlistCategory)
        .outerjoin(
            WishlistItemCategory, WishlistItemCategory.categoryid == WishlistCategory.categoryid
        )
        .group_by(WishlistCategory.categoryid, WishlistCategory.name)
        .order_by(WishlistCategory.categoryid)
    )
