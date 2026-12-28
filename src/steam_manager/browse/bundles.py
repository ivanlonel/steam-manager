"""
Find the bundles that cost the account less than the apps it cares about in them, bought apart.

Everything comes from what a sync already stored: no source is asked for anything. Amounts are in
hundredths of the home store's currency, as Steam's are.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Final

from sqlalchemy import and_, func, select
from sqlalchemy.sql.functions import coalesce

from steam_manager.answers import Kind
from steam_manager.browse.chart import offered
from steam_manager.browse.sql import QueryError
from steam_manager.db.reports.missing_dlc import held
from steam_manager.db.schema.account import WishlistCategory, WishlistItem, WishlistItemCategory
from steam_manager.db.schema.itad import ItadApp, ItadShopPrice
from steam_manager.db.schema.offers import AppOffer, OfferPrice
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.db.user_tables import CustomList, CustomListApp

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from sqlalchemy import ColumnElement, Connection
    from sqlalchemy.orm import InstrumentedAttribute

__all__ = ["BundleAsk", "BundleSort", "Choice", "Choices", "bundle_ask", "read_choices"]

_AMOUNT: Final = re.compile(r"\d+(?:\.\d*)?|\.\d+", re.ASCII)
"""An amount as a number box sends one, whatever decimal mark it shows."""


class BundleSort(StrEnum):
    """What orders the bundles: a column of the page."""

    NAME = "name"
    """The bundle's name."""
    PAY = "pay"
    """What the account would pay."""
    SEPARATELY = "separately"
    """What the apps cared about cost bought separately."""
    SAVED = "saved"
    """How much less the bundle costs."""
    DLC = "dlc"
    """What the missing DLC costs."""
    OTHER = "other"
    """How many other new apps it brings."""
    HAVE = "have"
    """How many of its apps the account has."""
    ENDS = "ends"
    """The day its sale ends."""


@dataclass(frozen=True, slots=True)
class Choice:
    """A set of apps the user can care about."""

    value: str
    """What the address calls it: ``wishlist``, ``category:1`` or ``list:Co-op``."""
    label: str
    """What the menu calls it."""
    count: int
    """How many of its apps the account lacks."""


@dataclass(frozen=True, slots=True)
class Choices:
    """What the page offers, and what it does without."""

    apps: tuple[Choice, ...]
    """The wishlist, its categories in Steam's order, then the custom lists by name."""
    shops: tuple[str, ...]
    """The shops besides Steam that sell copies for it, by name; none without a unit."""
    unit: int | None
    """
    How many of Steam's hundredths one of IsThereAnyDeal's units is worth, 1 or 100; ``None`` when
    the page does without its prices.
    """
    mismatched: bool
    """Whether that is because its prices for Steam aren't Steam's."""
    unfetched: tuple[Kind, ...]
    """The library and the licenses, when no sync has fetched them."""


# One field per part of the address, which hides none of them.
@dataclass(frozen=True, slots=True)
class BundleAsk:  # pylint: disable=too-many-instance-attributes
    """A search of bundles as its address asks for it."""

    apps: str = "wishlist"
    """The apps the user cares about, as a :class:`Choice` names them."""
    shops: frozenset[str] = frozenset()
    """The shops ticked besides Steam."""
    pay: Decimal | None = None
    """The most the account would pay, in hundredths; ``None`` for any amount."""
    dlc: Decimal | None = None
    """The most the missing DLC may cost, likewise."""
    name: str = ""
    """What the bundle's name, or one of its apps cared about, holds; empty for any."""
    beaten: bool = False
    """Whether to show the bundles another one beats."""
    sort: BundleSort = BundleSort.SAVED
    """The column that orders them."""
    descending: bool = True
    """Whether the largest come first."""


def _lacked(appid: InstrumentedAttribute[int]) -> ColumnElement[int]:
    """
    Count the apps of a set that the account lacks.

    :param appid: The column that names them.
    :return: The count.
    """
    return func.count(appid).filter(~held(appid))


def _app_choices(connection: Connection) -> tuple[Choice, ...]:
    """
    List the sets of apps the user can care about.

    :param connection: The profile database.
    :return: The wishlist, its categories, then the custom lists.
    """
    wished = connection.execute(select(_lacked(WishlistItem.appid))).scalar_one()
    categories = connection.execute(
        select(
            WishlistCategory.categoryid,
            WishlistCategory.name,
            _lacked(WishlistItemCategory.appid),
        )
        .outerjoin(WishlistItemCategory)
        .group_by(WishlistCategory.categoryid)
        .order_by(WishlistCategory.categoryid)
    )
    lists = connection.execute(
        select(CustomList.name, _lacked(CustomListApp.appid))
        .outerjoin(CustomListApp)
        .group_by(CustomList.name)
        .order_by(CustomList.name)
    )
    return (
        Choice("wishlist", "Wishlist", wished),
        *(
            Choice(
                f"category:{categoryid}",
                f"Wishlist category: {name}" if name else f"Wishlist category {categoryid}",
                count,
            )
            for categoryid, name, count in categories
        ),
        *(Choice(f"list:{name}", f"Custom list: {name}", count) for name, count in lists),
    )


def _itad_unit(connection: Connection, home_country: str) -> tuple[int | None, bool]:
    """
    Tell what IsThereAnyDeal's amounts are worth in Steam's, from the regular prices both give.

    IsThereAnyDeal counts some currencies, such as yen, in whole units, where Steam's amounts are
    always hundredths, and neither says so.

    :param connection: The profile database.
    :param home_country: The profile's home country.
    :return: How many hundredths its unit is, by the ratio most apps have, or ``None`` for a ratio
        that is no unit's, or no price to compare; then whether it is the former.
    """
    steam = coalesce(OfferPrice.original_price_in_cents, OfferPrice.final_price_in_cents)
    ratio = steam / ItadShopPrice.regular_amount_int
    found = connection.scalar(
        select(ratio)
        .select_from(ItadShopPrice)
        .join(ItadApp, ItadApp.appid == ItadShopPrice.appid)
        .join(AppOffer, and_(AppOffer.appid == ItadShopPrice.appid, AppOffer.is_best))
        .join(OfferPrice, and_(OfferPrice.kind == AppOffer.kind, OfferPrice.id == AppOffer.id))
        .where(
            ItadShopPrice.shop == "Steam",
            ItadShopPrice.regular_amount_int > 0,
            ItadApp.country == home_country,
            AppOffer.kind == "package",
            OfferPrice.country == home_country,
            steam.is_not(None),
        )
        .group_by(ratio)
        .order_by(func.count().desc(), ratio)
        .limit(1)
    )
    if found in {1, 100}:
        return int(found), False
    return None, found is not None


def read_choices(connection: Connection, home_country: str) -> Choices:
    """
    Read what the page offers.

    :param connection: The profile database.
    :param home_country: The profile's home country.
    :return: The sets of apps and the shops to choose from, and what the page does without.
    """
    unit, mismatched = _itad_unit(connection, home_country)
    shops = (
        select(ItadShopPrice.shop)
        .distinct()
        .join(ItadApp, ItadApp.appid == ItadShopPrice.appid)
        .where(
            ItadApp.country == home_country,
            ItadShopPrice.shop != "Steam",
            func.instr(ItadShopPrice.drm, '"Steam"') > 0,
        )
        .order_by(ItadShopPrice.shop)
    )
    fetched = set(
        connection.scalars(
            select(LoadedAnswer.kind).distinct().where(LoadedAnswer.source == "steam")
        )
    )
    return Choices(
        apps=_app_choices(connection),
        shops=tuple(connection.scalars(shops)) if unit else (),
        unit=unit,
        mismatched=mismatched,
        unfetched=tuple(
            kind for kind in (Kind.OWNED_GAMES, Kind.LICENSES) if str(kind) not in fetched
        ),
    )


def _amount(text: str, what: str) -> Decimal | None:
    """
    Read an amount in the currency's units.

    :param text: What the address holds.
    :param what: The box it was typed in, as the page names it.
    :return: It in hundredths; ``None`` for an empty box.
    :raise QueryError: When it isn't one.
    """
    if not (typed := text.strip()):
        return None
    if _AMOUNT.fullmatch(typed) is None:
        message = f"{what} takes an amount such as 50 or 49.90, not {text!r}"
        raise QueryError(message)
    return Decimal(typed) * 100


def bundle_ask(params: Mapping[str, str], shops: Collection[str], choices: Choices) -> BundleAsk:
    """
    Read the search an address asks for, filling in the defaults of what it leaves out.

    :param params: The address's query, as text.
    :param shops: Every ``shop`` in it, which can come many times; ``any`` stands for them all.
    :param choices: What the page offers.
    :return: The search. It has no shops while the page does without IsThereAnyDeal's prices.
    :raise QueryError: When it holds a value the page doesn't offer; the message names the field.
    """
    if (apps := params.get("apps") or "wishlist") not in {choice.value for choice in choices.apps}:
        message = f"Apps you care about has no choice {apps!r}"
        raise QueryError(message)
    ticked = frozenset(choices.shops if "any" in shops else shops)
    if choices.unit is None:
        ticked = frozenset()
    if unknown := sorted(ticked.difference(choices.shops)):
        message = f"Separately at has no shop {unknown[0]!r}"
        raise QueryError(message)
    if (beaten := params.get("beaten", "")) not in {"", "1"}:
        message = f"Also those another beats takes 1 or nothing, not {beaten!r}"
        raise QueryError(message)
    sort = params.get("sort") or f"-{BundleSort.SAVED}"
    try:
        column = BundleSort(sort.removeprefix("-"))
    except ValueError:
        message = f"the page sorts by {offered(list(BundleSort))}, not {sort!r}"
        raise QueryError(message) from None
    return BundleAsk(
        apps=apps,
        shops=ticked,
        pay=_amount(params.get("pay", ""), "You pay up to"),
        dlc=_amount(params.get("dlc", ""), "Missing DLC up to"),
        name=params.get("name", "").strip(),
        beaten=bool(beaten),
        sort=column,
        descending=sort.startswith("-"),
    )
