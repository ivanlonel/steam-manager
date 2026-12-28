"""
What a game's missing DLC costs at home, and what the account has.

The games report and the wishlist show the first; the *Bundles* page needs both.
"""

from typing import TYPE_CHECKING, Final

from sqlalchemy import Text, and_, case, cast, exists, func, literal, or_, select
from sqlalchemy.orm import aliased

from steam_manager.answers import Kind
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.library import OwnedGame
from steam_manager.db.schema.licenses import License, PackageApp
from steam_manager.db.schema.offers import AppOffer, Offer, OfferApp, OfferPrice
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.db.schema.relations import AppDlc

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement, Select, SQLColumnExpression

    from steam_manager.db.reports.scores import Columns

__all__ = ["described_in_full", "held", "missing_dlc", "missing_dlc_columns"]

_GAME: Final = 0
"""Steam's number for a game."""
_DLC: Final = 4
"""Steam's number for DLC; a soundtrack sold as music has another."""
_NOT_PERMANENT: Final = 524288
"""The flag of a license that is to end (``ELicenseFlags``)."""
_EXTRAS: Final = (
    "soundtrack",
    "sound track",
    "original score",
    "artbook",
    "art book",
    "digital art",
    "concept art",
    "wallpaper",
    "wall paper",
    "digital extras",
    "digital goodies",
    "digital goods",
    "bonus content",
)
"""What the name of DLC that isn't content to play says, in any case."""


def held(appid: SQLColumnExpression[int]) -> ColumnElement[bool]:
    """
    Say whether the account has an app for good: in its library, or by a license in force.

    An app the family shares isn't the account's. A license that a subscription pays for, that is
    flagged as not permanent or that is for some minutes alone is to end, and with it what it alone
    brings to the library.

    :param appid: The app's appid in the query.
    :return: The condition.
    """
    licensed = exists().where(
        PackageApp.appid == appid,
        License.packageid == PackageApp.packageid,
        License.in_force.is_(True),
    )
    # Not is_distinct_from: SQLAlchemy leaves its value a parameter, which no view takes.
    to_end = or_(
        func.coalesce(License.payment_method, "") == "subscription",
        func.coalesce(License.flags, 0).bitwise_and(_NOT_PERMANENT) != 0,
        func.coalesce(License.minute_limit, 0) > 0,
    )
    listed = exists().where(OwnedGame.appid == appid, OwnedGame.family_shared.is_not(True))
    return or_(and_(listed, ~licensed.where(to_end)), licensed.where(~to_end))


def described_in_full(appid: SQLColumnExpression[int], home_country: str) -> ColumnElement[bool]:
    """
    Say whether an app's data comes from a full entry of the home store, which lists its DLC.

    :param appid: The app's appid in the query.
    :param home_country: The profile's home country.
    :return: The condition.
    """
    return exists().where(
        # A sync's or the imported catalog's: all there are, named for SQLite to use the whole key.
        LoadedAnswer.source.in_(("steam", "kaggle")),
        LoadedAnswer.kind == str(Kind.STORE_ITEM),
        LoadedAnswer.key == cast(appid, Text),
        LoadedAnswer.country == home_country,
        LoadedAnswer.describes.is_(True),
    )


def _is_extra(name: SQLColumnExpression[str | None]) -> ColumnElement[bool]:
    """
    Say whether the name of a DLC tells an extra, such as a soundtrack, not content to play.

    :param name: The name.
    :return: The condition: false without a name.
    """
    word = "[^A-Za-z0-9_]"  # around OST, so that HOSTEL isn't one
    alone = literal(" ").concat(name).concat(" ").bool_op("GLOB")(f"*{word}OST{word}*")
    # An artbook, unless it is a campaign or an expansion, such as one on The Art of War.
    artbook = and_(name.like("%the art of%"), ~name.like("%campaign%"), ~name.like("%expansion%"))
    # SQLite's LIKE ignores the case of A to Z by itself, in half the time that lower() takes.
    words = (name.like(f"%{extra}%") for extra in _EXTRAS)
    return func.coalesce(or_(alone, artbook, *words), False)


def _own_price(home_country: str) -> ColumnElement[int | None]:
    """
    Price the DLC of the query around: its cheapest package at home that holds nothing else.

    :param home_country: The profile's home country.
    :return: The price in hundredths, blank for DLC not sold by itself there.
    """
    return (
        select(func.min(OfferPrice.final_price_in_cents))
        .select_from(AppOffer)
        .join(Offer, and_(Offer.kind == AppOffer.kind, Offer.id == AppOffer.id))
        .join(OfferPrice, and_(OfferPrice.kind == AppOffer.kind, OfferPrice.id == AppOffer.id))
        .where(
            AppOffer.appid == AppDlc.dlc_appid,
            AppOffer.kind == "package",
            OfferPrice.country == home_country,
            Offer.renewal_time_period.is_(None),
            # The DLC by the query right around: SQLAlchemy correlates with no other.
            ~exists().where(
                OfferApp.kind == AppOffer.kind,
                OfferApp.id == AppOffer.id,
                OfferApp.country == home_country,
                OfferApp.appid != AppOffer.appid,
            ),
        )
        .scalar_subquery()
    )


def _lacked() -> Select[int, int, str | None]:
    """
    List the DLC to play that the account lacks, sold or not.

    :return: A row per app and DLC the store lists for it: the app, the DLC and its name.
    """
    dlc = aliased(App, name="dlc")
    return (
        select(AppDlc.appid, AppDlc.dlc_appid, dlc.name)
        .select_from(AppDlc)
        .join(dlc, dlc.appid == AppDlc.dlc_appid)
        .where(dlc.type == _DLC, ~_is_extra(dlc.name), ~held(AppDlc.dlc_appid))
    )


def missing_dlc(home_country: str) -> Select[int, int, str | None, int | None]:
    """
    List the DLC to play that the account lacks and the home store sells by itself.

    :param home_country: The profile's home country.
    :return: A row per app and DLC the store lists for it: the app, the DLC, its name, and its
        price in hundredths, never blank.
    """
    price = _own_price(home_country)
    return _lacked().add_columns(price.label("price")).where(price > 0)


def missing_dlc_columns(
    appid: SQLColumnExpression[int], kind: SQLColumnExpression[int | None], home_country: str
) -> Columns:
    """
    Say how many DLC a game lacks, and what they cost together at home now.

    Both are blank where that isn't known: for an app that isn't a game, for one without a full
    entry from the home store, and, until a sync has read what the licenses' packages hold, for
    one the account has, as only they say which DLC it has.

    :param appid: The app's appid in the report.
    :param kind: Its type there.
    :param home_country: The profile's home country.
    :return: The two columns, by name.
    """
    packages = exists().where(
        LoadedAnswer.source == "steam", LoadedAnswer.kind == str(Kind.PACKAGE_INFO)
    )
    known = and_(
        kind == _GAME, described_in_full(appid, home_country), or_(packages, ~held(appid))
    )
    lacked = _lacked().where(AppDlc.appid == appid)
    price = _own_price(home_country)
    count = lacked.with_only_columns(func.count()).where(price > 0)
    # Every price, as those that are blank or 0 add nothing: asked for once, not twice.
    total = lacked.with_only_columns(func.coalesce(func.sum(price), 0))
    return {
        "missing_dlc_count": case((known, count.scalar_subquery())),
        "missing_dlc_price_in_cents": case((known, total.scalar_subquery())),
    }
