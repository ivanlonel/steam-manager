"""The games report: every app with review totals, with its scores, price and account flags."""

from typing import TYPE_CHECKING

from sqlalchemy import Text, and_, case, exists, func, select
from sqlalchemy.orm import aliased

from steam_manager.db.reports.scores import labelled, scores
from steam_manager.db.reports.store_columns import (
    itad_columns,
    outside_columns,
    tracking_columns,
)
from steam_manager.db.schema.account import FollowedApp, IgnoredApp, WishlistItem
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.augmented import AugmentedApp
from steam_manager.db.schema.igdb import IgdbApp
from steam_manager.db.schema.itad import ItadApp
from steam_manager.db.schema.library import OwnedGame
from steam_manager.db.schema.offers import AppOffer, OfferPrice
from steam_manager.db.schema.reviews import AppReviewSummary, AppReviewTotal

if TYPE_CHECKING:
    from steam_manager.db.reports.scores import Columns, Report

__all__ = ["games"]


def games(home_country: str) -> Report:
    """
    Build the games report: one row per app with review totals, ordered by appid.

    The price shows only for apps the home store described, in its currency, as the notebook
    showed only Brazilian prices. The library and ignored apps are known only to a sync signed
    in. The tracking status and custom lists are the user's own data.

    :param home_country: The profile's home country.
    :return: The query behind ``v_games``.
    """
    totals = aliased(AppReviewTotal, name="s")
    app = aliased(App, name="a")
    summary = aliased(AppReviewSummary, name="f")
    best = aliased(AppOffer, name="o")
    price = aliased(OfferPrice, name="p")
    columns: Columns = {
        "appid": totals.appid,
        "name": app.name,
        "type": app.type,
        "is_listed": app.is_listed,
        "review_count": func.coalesce(summary.review_count, 0),
        "percent_positive": case((summary.review_count > 0, summary.percent_positive)),
        "positive": totals.positive,
        "negative": totals.negative,
        "counts_exact": totals.counts_exact,
        **scores(totals),
        "price": func.coalesce(price.original_price_in_cents, price.final_price_in_cents) / 100.0,
        **itad_columns(),
        "steam_release_date": func.substr(app.steam_release_date, 1, 10, type_=Text),
        **outside_columns(),
        "wishlist": exists().where(WishlistItem.appid == totals.appid),
        "owned": exists().where(OwnedGame.appid == totals.appid),
        "ignored": exists().where(IgnoredApp.appid == totals.appid),
        "followed": exists().where(FollowedApp.appid == totals.appid),
        # Where the notebook had its status: the glossary's term, and when and in what lists.
        **tracking_columns(totals.appid),
    }
    return (
        select(*labelled(columns))
        .select_from(totals)
        .join(app, app.appid == totals.appid)
        .outerjoin(summary, and_(summary.appid == totals.appid, summary.scope == "filtered"))
        .outerjoin(best, and_(best.appid == totals.appid, best.is_best.is_(True)))
        .outerjoin(
            price,
            and_(
                price.kind == best.kind,
                price.id == best.id,
                price.country == home_country,
                app.store_country == home_country,
            ),
        )
        .outerjoin(AugmentedApp, AugmentedApp.appid == totals.appid)
        .outerjoin(IgdbApp, IgdbApp.appid == totals.appid)
        .outerjoin(ItadApp, and_(ItadApp.appid == totals.appid, ItadApp.country == home_country))
        .order_by(totals.appid)
    )
