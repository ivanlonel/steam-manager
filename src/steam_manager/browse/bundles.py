"""
Find the bundles that cost the account less than the apps it cares about in them, bought apart.

Everything comes from what a sync already stored: no source is asked for anything. Amounts are in
hundredths of the home store's currency, as Steam's are.
"""

# pylint: disable=too-many-lines  # what the page offers, asks and finds share their words

import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final, NamedTuple

from sqlalchemy import Text, and_, cast, exists, func, select
from sqlalchemy.sql.functions import coalesce

from steam_manager.answers import Kind
from steam_manager.browse.chart import offered
from steam_manager.browse.sql import QueryError
from steam_manager.db.app_names import app_name
from steam_manager.db.reports.missing_dlc import described_in_full, held, missing_dlc
from steam_manager.db.schema.account import WishlistCategory, WishlistItem, WishlistItemCategory
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.itad import ItadApp, ItadShopPrice
from steam_manager.db.schema.offers import AppOffer, Offer, OfferApp, OfferDiscount, OfferPrice
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.db.schema.relations import AppDlc
from steam_manager.db.user_tables import CustomList, CustomListApp
from steam_manager.organize.common import require_loaded

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from collections.abc import Set as AbstractSet
    from datetime import datetime

    from sqlalchemy import ColumnElement, Connection, Select
    from sqlalchemy.orm import InstrumentedAttribute

    type _Made = tuple[_Offer, list[_Part], set[int]]

__all__ = [
    "MOST_BUNDLES",
    "STEPS",
    "AppCost",
    "Bundle",
    "BundleAsk",
    "BundleSort",
    "Choice",
    "Choices",
    "Found",
    "LeftOut",
    "Past",
    "Separately",
    "WantedApp",
    "bundle_ask",
    "discounted",
    "find_bundles",
    "read_choices",
]

MOST_BUNDLES: Final = 500
"""The bundles the page shows at most: the first in the order asked."""
STEPS: Final = (1, 5, 10, 100, 500, 1000, 5000, 10000, 50000, 100000)
"""
The steps Steam may round a discount to, in hundredths: a cent is 1, a yen 100, ten won 1000 and
500 dong 50000.
"""

_UNIT: Final = 100
"""The hundredths in one unit of a currency."""
_GAME: Final = 0
"""Steam's number for the type of a game."""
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
    """The library, and what the licenses' packages hold, when no sync has fetched them."""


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


def _for_steam() -> ColumnElement[bool]:
    """
    Keep the copies that are known to activate on Steam, as a bundle's apps do.

    :return: The condition, on a shop's price.
    """
    return func.instr(ItadShopPrice.drm, '"Steam"') > 0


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
            _for_steam(),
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
            kind for kind in (Kind.OWNED_GAMES, Kind.PACKAGE_INFO) if str(kind) not in fetched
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
    return Decimal(typed) * _UNIT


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


class LeftOut(StrEnum):
    """Why a bundle can't be judged, in the order the reasons are looked for."""

    UNPRICED = "unpriced"
    """It brings a new app that has no price at home."""
    IN_PART = "in part"
    """The account has a part of what is sold only whole: the bundle, or a package of it."""
    UNMATCHED = "unmatched"
    """Its packages don't add up to Steam's price."""
    ENDED = "ended"
    """A discount of it, or of a package of it, has ended since its price was fetched."""


@dataclass(frozen=True, slots=True)
class AppCost:
    """An app a bundle brings, and what it costs."""

    appid: int
    """The app."""
    name: str | None
    """Its name."""
    price: int
    """Its price, or that of the package for an app sold only with others."""
    beside: tuple[str, ...] = ()
    """The names of the apps it is sold only with."""


@dataclass(frozen=True, slots=True)
class Separately:
    """The cheapest way to buy an app without the bundle."""

    price: int
    """What it costs."""
    shop: str = "Steam"
    """Where."""
    url: str | None = None
    """Another shop's page of it, through IsThereAnyDeal."""
    package: str | None = None
    """The name of the Steam package, when it brings more than the app."""


@dataclass(frozen=True, slots=True)
class Past:
    """What a copy of an app cost before, at any shop."""

    low: int
    """Its historical low."""
    month: str
    """The month of it, as ``YYYY-MM``."""
    year: int | None
    """The lowest price of the last year."""


@dataclass(frozen=True, slots=True)
class WantedApp:
    """An app the user cares about that a bundle brings."""

    cost: AppCost
    """What it costs in the bundle, less the discount."""
    separately: Separately
    """What it costs without it."""
    past: Past | None = None
    """What it cost before; ``None`` when it isn't known, or the app is sold only with others."""


# One field per column of the page.
@dataclass(frozen=True, slots=True)
class Bundle:  # pylint: disable=too-many-instance-attributes
    """A bundle that costs the account less than what it cares about in it, bought separately."""

    bundleid: int
    """Steam's id for it."""
    name: str | None
    """Its name."""
    pay: int
    """What the account would pay: for what it lacks alone."""
    separately: int
    """What the apps cared about cost bought separately."""
    wanted: tuple[WantedApp, ...]
    """Those apps, by appid."""
    other: tuple[AppCost, ...]
    """The other new apps, by appid."""
    have: int
    """How many of its apps the account has."""
    ends: str | None
    """The day in UTC when the first of its discounts ends, as ``YYYY-MM-DD``."""
    dlc: tuple[AppCost, ...]
    """The missing DLC of the games cared about, but for what it brings, the dearest first."""
    dlc_at_least: bool
    """Whether there can be more, as no full entry of one of those games was fetched."""
    fetched: tuple[str, str]
    """When the oldest and the newest of Steam's prices here were fetched, in UTC."""

    @property
    def saved(self) -> int:
        """How much less it costs than the apps cared about do separately."""
        return self.separately - self.pay

    @property
    def dlc_price(self) -> int:
        """What the missing DLC costs together."""
        return sum(cost.price for cost in self.dlc)


@dataclass(frozen=True, slots=True)
class Found:
    """What a search finds."""

    bundles: tuple[Bundle, ...]
    """The bundles, in the order asked: at most :data:`MOST_BUNDLES`."""
    total: int
    """How many there are."""
    left_out: Mapping[LeftOut, int]
    """How many can't be judged, for each reason that applies to one."""
    unasked: int
    """How many of the apps cared about the home store was never asked about in full."""
    whole: bool
    """Whether the currency has no use for decimals: Steam rounds to a whole unit or more."""
    steam_days: tuple[str, str] | None
    """The days of the oldest and the newest of Steam's prices shown, as ``YYYY-MM-DD``."""
    itad_days: tuple[str, str] | None
    """And of IsThereAnyDeal's."""


class _Offer(NamedTuple):
    """A package or a bundle that the home store sells."""

    id: int
    """Its id."""
    name: str | None
    """Its name."""
    price: int
    """What it costs."""
    percent: int
    """What a bundle takes off each of its packages, in percent."""
    as_set: bool
    """Whether it is sold only whole."""
    fetched_at: str
    """When its price was fetched, in UTC, as the dates of the discounts are written."""
    apps: set[int]
    """The apps it holds; empty when no answer told."""
    pages: set[int]
    """The apps whose store page sells it."""
    ends: list[str]
    """When its discounts end."""


class _App(NamedTuple):
    """An app that a bundle holds."""

    name: str | None
    """Its name."""
    kind: int | None
    """Steam's number for its type."""
    free: bool
    """Whether it costs nothing."""
    had: bool
    """Whether the account has it."""
    in_full: bool
    """Whether a full entry of the home store describes it, which lists its DLC."""


class _Part(NamedTuple):
    """A package of a bundle, or an app of it that is free and in none."""

    apps: AbstractSet[int]
    """The apps it holds."""
    price: int
    """What it costs before the bundle's discount."""
    offer: _Offer | None
    """The package."""


def discounted(price: int, percent: int, step: int) -> int:
    """
    Take a bundle's discount off a package's price as Steam does: rounded half up, to a step.

    :param price: The price, in hundredths.
    :param percent: The discount.
    :param step: The step, one of :data:`STEPS`.
    :return: What is left.
    """
    return price - (price * percent + 50 * step) // (100 * step) * step


def _total(parts: Iterable[_Part], percent: int, step: int) -> int:
    """
    Add up a bundle's packages, each less its discount.

    :param parts: The packages.
    :param percent: The bundle's discount.
    :param step: The step Steam rounds each one to.
    :return: The sum.
    """
    return sum(discounted(part.price, percent, step) for part in parts)


def _cheapest(packages: Iterable[_Offer]) -> _Offer | None:
    """
    Choose the cheapest package, and of two alike the older one.

    :param packages: The packages.
    :return: It, or ``None`` when there is none.
    """
    return min(packages, key=lambda package: (package.price, package.id), default=None)


def _bundled(home_country: str) -> Select[int]:
    """
    List the apps that the home store's bundles hold.

    :param home_country: The profile's home country.
    :return: The query.
    """
    return select(OfferApp.appid).where(
        OfferApp.kind == "bundle", OfferApp.country == home_country
    )


def _sold(connection: Connection, kind: str, home_country: str) -> dict[int, _Offer]:
    """
    Read the packages, or the bundles, that the home store sells for good.

    :param connection: The profile database.
    :param kind: ``package`` or ``bundle``.
    :param home_country: The profile's home country.
    :return: They, by id: none that renews, as a membership does, and only those that hold an app
        some bundle holds, or are on its page, as most packages have nothing to do with bundles.
    """
    about = (
        select(AppOffer.id)
        .where(AppOffer.kind == kind, AppOffer.appid.in_(_bundled(home_country)))
        .union(
            select(OfferApp.id).where(
                OfferApp.kind == kind,
                OfferApp.country == home_country,
                OfferApp.appid.in_(_bundled(home_country)),
            )
        )
    )
    priced = (
        select(
            OfferPrice.id,
            Offer.name,
            OfferPrice.final_price_in_cents,
            coalesce(OfferPrice.bundle_discount_pct, 0),
            coalesce(Offer.must_purchase_as_set, False),
            func.datetime(OfferPrice.fetched_at),
        )
        .join(Offer, and_(Offer.kind == OfferPrice.kind, Offer.id == OfferPrice.id))
        .where(
            OfferPrice.kind == kind,
            OfferPrice.country == home_country,
            OfferPrice.id.in_(about),
            Offer.renewal_time_period.is_(None),
            Offer.unavailable_for_country_restriction.is_not(True),
        )
    )
    holding = select(OfferApp.id, OfferApp.appid).where(
        OfferApp.kind == kind, OfferApp.country == home_country
    )
    paged = select(AppOffer.id, AppOffer.appid).where(AppOffer.kind == kind)
    ending = select(OfferDiscount.id, OfferDiscount.discount_end_date).where(
        OfferDiscount.kind == kind, OfferDiscount.country == home_country
    )
    offers = {
        offer_id: _Offer(offer_id, name, price, percent, as_set, fetched_at, set(), set(), [])
        for offer_id, name, price, percent, as_set, fetched_at in connection.execute(priced)
        if price is not None
    }
    for offer_id, appid in connection.execute(holding):
        if offer_id in offers:
            offers[offer_id].apps.add(appid)
    for offer_id, appid in connection.execute(paged):
        if offer_id in offers:
            offers[offer_id].pages.add(appid)
    for offer_id, end in connection.execute(ending):
        if offer_id in offers and end is not None:
            offers[offer_id].ends.append(end)
    return offers


def _at_steam(package: _Offer, appid: int) -> Separately:
    """
    Buy an app at Steam.

    :param package: The package that holds it.
    :param appid: The app.
    :return: Its price, and its name when it brings more than the app.
    """
    name = package.name or f"package {package.id}"
    return Separately(package.price, package=name if package.apps - {appid} else None)


class _Market:
    """What the home store sells: its bundles, their apps, and the packages that hold each app."""

    def __init__(self, connection: Connection, home_country: str) -> None:
        """
        Read the home store's offers whole, as one query a table is faster than one an app.

        :param connection: The profile database.
        :param home_country: The profile's home country.
        """
        apps = select(
            App.appid,
            app_name(App.name, App.appid),
            App.type,
            coalesce(App.is_free, False),
            held(App.appid),
            described_in_full(App.appid, home_country),
        ).where(App.appid.in_(_bundled(home_country)))
        self.bundles = list(_sold(connection, "bundle", home_country).values())
        self.apps = {row[0]: _App(*row[1:]) for row in connection.execute(apps)}
        self.had = {appid for appid, app in self.apps.items() if app.had}
        self._listed: defaultdict[int, list[_Offer]] = defaultdict(list)
        """The packages each app's page sells, but for those that hold other apps alone."""
        self._holding: defaultdict[int, list[_Offer]] = defaultdict(list)
        """The packages that short records say hold each app."""
        for package in _sold(connection, "package", home_country).values():
            for appid in package.pages:
                if not package.apps or appid in package.apps:
                    self._listed[appid].append(package)
            for appid in package.apps:
                self._holding[appid].append(package)

    def name(self, appid: int) -> str:
        """
        Name an app of a bundle.

        :param appid: The app.
        :return: Its name, or its appid when no source gives one.
        """
        return self.apps[appid].name or f"app {appid}"

    def cheapest(self, appid: int) -> _Offer | None:
        """
        Find the cheapest package that holds an app, whatever else it brings.

        :param appid: The app.
        :return: Of those its page sells, or else of those short records name.
        """
        return _cheapest(self._listed[appid] or self._holding[appid])

    def _own(self, appid: int) -> _Offer | None:
        """
        Find the cheapest package that holds an app and nothing else, as far as is known.

        :param appid: The app.
        :return: Of those its page sells, or else of those short records name.
        """
        listed = [package for package in self._listed[appid] if len(package.apps) <= 1]
        named = [package for package in self._holding[appid] if len(package.apps) == 1]
        return _cheapest(listed or named)

    def parts(self, apps: AbstractSet[int]) -> tuple[list[_Part], set[int]]:
        """
        Work out the packages a bundle is made of, which Steam doesn't say.

        :param apps: The apps it holds.
        :return: The packages, then the apps no package sells: each app's own, and for those sold
            only together, the cheapest that holds them and no app from outside the bundle.
        """
        own = {appid: self._own(appid) for appid in sorted(apps)}
        parts: list[_Part] = []
        placed: set[int] = set()
        unpriced: set[int] = set()
        for appid in (appid for appid, package in own.items() if package is None):
            if appid in placed:
                continue
            shared = _cheapest(p for p in self._holding[appid] if p.apps <= apps)
            if shared is not None:
                parts.append(_Part(shared.apps, shared.price, shared))
                placed |= shared.apps
            elif self.apps[appid].free:
                parts.append(_Part({appid}, 0, None))
            else:
                unpriced.add(appid)
        parts += [
            _Part({appid}, package.price, package)
            for appid, package in own.items()
            if package is not None and appid not in placed
        ]
        return parts, unpriced


class _Itad(NamedTuple):
    """What IsThereAnyDeal says of the apps at home, in Steam's hundredths."""

    copies: dict[int, Separately]
    """Each app's cheapest copy for Steam at the shops ticked."""
    past: dict[int, Past]
    """What each app cost before."""
    fetched: dict[int, str]
    """When each app's prices were fetched, in UTC."""


def _read_itad(
    connection: Connection, shops: Collection[str], unit: int | None, home_country: str
) -> _Itad:
    """
    Read what IsThereAnyDeal says of the apps at home.

    :param connection: The profile database.
    :param shops: The shops ticked.
    :param unit: How many hundredths one of its units is, or ``None`` to do without its prices.
    :param home_country: The profile's home country.
    :return: It: nothing without a unit.
    """
    itad = _Itad({}, {}, {})
    if unit is None:
        return itad
    copies = (
        select(
            ItadShopPrice.appid,
            ItadShopPrice.price_amount_int,
            ItadShopPrice.shop,
            ItadShopPrice.url,
        )
        .join(ItadApp, ItadApp.appid == ItadShopPrice.appid)
        .where(ItadApp.country == home_country, ItadShopPrice.shop.in_(shops), _for_steam())
        # The dearest first, so that the last one kept is an app's cheapest.
        .order_by(ItadShopPrice.price_amount_int.desc(), ItadShopPrice.position.desc())
    )
    for appid, price, shop, url in connection.execute(copies):
        itad.copies[appid] = Separately(
            price * unit, shop, url if url.startswith("https://") else None
        )
    known = (
        select(
            ItadApp.appid,
            ItadApp.itad_low_price_amount_int,
            ItadApp.itad_low_at,
            ItadApp.itad_low_1y_amount_int,
            LoadedAnswer.fetched_at,
        )
        .join(LoadedAnswer, LoadedAnswer.key == cast(ItadApp.appid, Text))
        .where(
            ItadApp.country == home_country,
            LoadedAnswer.source == "itad",
            LoadedAnswer.kind == str(Kind.ITAD_APP),
            LoadedAnswer.country == home_country,
        )
    )
    for appid, low, low_at, year, fetched_at in connection.execute(known):
        itad.fetched[appid] = fetched_at
        if low is not None and low_at is not None:
            itad.past[appid] = Past(low * unit, low_at[:7], None if year is None else year * unit)
    return itad


def _read_dlc(
    connection: Connection, apps: Iterable[int], home_country: str
) -> defaultdict[int, list[AppCost]]:
    """
    Read the missing DLC of the games among some apps.

    :param connection: The profile database.
    :param apps: The apps.
    :param home_country: The profile's home country.
    :return: What each game lacks.
    """
    # One parameter, as SQLite takes only so many and a wishlist can be of any size.
    asked = func.json_each(json.dumps(list(apps))).table_valued("value")
    games = select(App.appid).where(App.appid.in_(select(asked.c.value)), App.type == _GAME)
    missing: defaultdict[int, list[AppCost]] = defaultdict(list)
    lacked = missing_dlc(home_country).where(AppDlc.appid.in_(games))
    for game, appid, name, price in connection.execute(lacked):
        missing[game].append(AppCost(appid, name, price or 0))
    return missing


def _days(times: Iterable[str]) -> tuple[str, str] | None:
    """
    Tell the oldest and the newest day of some times.

    :param times: The times, each beginning with its day.
    :return: The two days; ``None`` without a time.
    """
    days = sorted(time[:10] for time in times)
    return (days[0], days[-1]) if days else None


def _rounding(made: Collection[_Made]) -> int:
    """
    Find the step Steam rounds a discount to in the home currency, which no answer names.

    :param made: Every bundle the home store sells, with its packages and the apps none sells.
    :return: The one of :data:`STEPS` by which the packages of the most bundles add up.
    """

    def fitting(step: int) -> int:
        return sum(
            _total(parts, bundle.percent, step) == bundle.price
            for bundle, parts, unpriced in made
            if not unpriced
        )

    return max(STEPS, key=fitting)


class _Judge(NamedTuple):
    """What tells whether a bundle is worth a look, and what it costs."""

    market: _Market
    """What the home store sells."""
    itad: _Itad
    """What IsThereAnyDeal says."""
    missing: Mapping[int, Sequence[AppCost]]
    """The missing DLC of the games cared about, by game."""
    cared: AbstractSet[int]
    """The apps the user cares about, without those the account has."""
    step: int
    """The step Steam rounds a discount to."""
    now: str
    """The time, in UTC, as the dates of the discounts are written."""

    def reason(
        self, bundle: _Offer, parts: Iterable[_Part], unpriced: AbstractSet[int]
    ) -> LeftOut | None:
        """
        Tell why a bundle can't be judged.

        :param bundle: The bundle.
        :param parts: Its packages.
        :param unpriced: Its apps that no package sells.
        :return: The first reason that applies, or ``None``.
        """
        had = self.market.had
        if unpriced - had:
            return LeftOut.UNPRICED
        whole = [part.apps for part in parts] + ([bundle.apps] if bundle.as_set else [])
        if any(apps & had and apps - had for apps in whole):
            return LeftOut.IN_PART
        if unpriced or _total(parts, bundle.percent, self.step) != bundle.price:
            return LeftOut.UNMATCHED
        offers = [bundle, *(part.offer for part in parts if part.offer)]
        if any(offer.fetched_at < end <= self.now for offer in offers for end in offer.ends):
            return LeftOut.ENDED
        return None

    def _alone(self, package: _Offer, apps: AbstractSet[int]) -> int:
        """
        Price some apps without any other package: in their cheapest one, or a copy of each.

        :param package: The package.
        :param apps: The apps it is the cheapest of; none costs nothing.
        :return: The lower of the two, or the package's when a copy is missing.
        """
        copies = [copy.price for appid in apps if (copy := self.itad.copies.get(appid))]
        return min(package.price, sum(copies)) if len(copies) == len(apps) else package.price

    def _apart(self, appids: Iterable[int]) -> tuple[dict[int, Separately], list[_Offer], int]:
        """
        Find the cheapest way to buy some apps without the bundle.

        A Steam package that brings several of them is bought once, so what it is compared with is
        a copy of each at another shop, and what it saves on those that have a cheaper package.

        :param appids: The apps.
        :return: How to buy each, the packages that are its cheapest, then what it all costs.
        """
        ways = {appid: Separately(0) for appid in appids}
        packages: dict[int, _Offer] = {}
        left: defaultdict[int, set[int]] = defaultdict(set)
        for appid in ways:
            package = self.market.cheapest(appid)
            if package is not None and not self.market.apps[appid].free:
                packages[package.id] = package
                left[package.id].add(appid)
        total = 0
        # The dearest first: bought for one app, it can bring another that costs less alone.
        for package in sorted(packages.values(), key=lambda one: (-one.price, -len(one.apps))):
            served = left.pop(package.id)
            price = self._alone(package, served)
            saved = sum(
                self._alone(packages[other], apps)
                - self._alone(packages[other], apps - package.apps)
                for other, apps in left.items()
            )
            if price + saved >= package.price:
                price = package.price
                for apps in left.values():
                    served |= apps & package.apps
                    apps.difference_update(package.apps)
                ways.update({appid: _at_steam(package, appid) for appid in served})
            else:
                ways.update({appid: self.itad.copies[appid] for appid in served})
            total += price
        return ways, list(packages.values()), total

    def weigh(self, bundle: _Offer, parts: Collection[_Part]) -> Bundle:
        """
        Work out what a bundle costs the account, and what the apps cared about cost without it.

        :param bundle: The bundle.
        :param parts: Its packages.
        :return: The bundle.
        """
        market = self.market
        new = bundle.apps - market.had
        paid = [part for part in parts if part.apps & new]
        costs = {
            appid: AppCost(
                appid,
                market.apps[appid].name,
                discounted(part.price, bundle.percent, self.step),
                tuple(market.name(other) for other in sorted(part.apps - {appid})),
            )
            for part in paid
            for appid in part.apps
        }
        ways, packages, separately = self._apart(sorted(new & self.cared))
        offers = [bundle, *(part.offer for part in paid if part.offer)]
        fetched = sorted(offer.fetched_at for offer in (*offers, *packages))
        lacked = {
            cost.appid: cost
            for appid in ways
            for cost in self.missing.get(appid, ())
            if cost.appid not in bundle.apps
        }
        ends = min((end for offer in offers for end in offer.ends if end > self.now), default=None)
        return Bundle(
            bundleid=bundle.id,
            name=bundle.name,
            pay=_total(paid, bundle.percent, self.step),
            separately=separately,
            wanted=tuple(
                WantedApp(
                    costs[appid], way, None if costs[appid].beside else self.itad.past.get(appid)
                )
                for appid, way in ways.items()
            ),
            other=tuple(costs[appid] for appid in sorted(new - self.cared)),
            have=len(bundle.apps & market.had),
            ends=ends and ends[:10],
            dlc=tuple(sorted(lacked.values(), key=lambda cost: (-cost.price, cost.appid))),
            dlc_at_least=any(
                market.apps[appid].kind in {_GAME, None} and not market.apps[appid].in_full
                for appid in ways
            ),
            fetched=(fetched[0], fetched[-1]),
        )

    def look(self, made: Iterable[_Made]) -> tuple[list[Bundle], dict[LeftOut, int]]:
        """
        Weigh the bundles that hold an app cared about and are on the page of one.

        A bundle that Steam has ended can live on in an older answer about another app, but not on
        those pages, which a sync fetches again once they are a day old.

        :param made: The bundles, each with its packages and the apps none sells.
        :return: Those that cost less than the apps cared about do separately, then how many can't
            be judged, for each reason that applies to one.
        """
        bundles: list[Bundle] = []
        left_out: Counter[LeftOut] = Counter()
        for bundle, parts, unpriced in made:
            if not (bundle.apps & self.cared and bundle.pages & self.cared):
                continue
            if (reason := self.reason(bundle, parts, unpriced)) is not None:
                left_out[reason] += 1
            elif (weighed := self.weigh(bundle, parts)).pay < weighed.separately:
                bundles.append(weighed)
        return bundles, {reason: left_out[reason] for reason in LeftOut if reason in left_out}


def _within(bundle: Bundle, ask: BundleAsk) -> bool:
    """
    Tell whether a bundle is within the limits of a search.

    :param bundle: The bundle.
    :param ask: The search.
    :return: Whether it is.
    """
    names = (bundle.name, *(app.cost.name for app in bundle.wanted))
    return (
        (ask.pay is None or bundle.pay <= ask.pay)
        and (ask.dlc is None or bundle.dlc_price <= ask.dlc)
        and any(ask.name.casefold() in (name or "").casefold() for name in names)
    )


def _unbeaten(bundles: Iterable[Bundle]) -> list[Bundle]:
    """
    Leave out the bundles another one beats.

    The other holds the same apps cared about, or those and more, for less, or it holds more for
    the same price; and it leaves no dearer missing DLC. Of two alike, the lower id stays.

    :param bundles: The bundles.
    :return: The others.
    """
    kept: list[Bundle] = []
    # Those kept, by each app cared about: comparing every pair of a big wishlist takes too long.
    holding: defaultdict[int, list[tuple[set[int], int]]] = defaultdict(list)
    for bundle in sorted(bundles, key=lambda one: (one.pay, -len(one.wanted), one.bundleid)):
        apps = {app.cost.appid for app in bundle.wanted}
        rivals = min((holding[appid] for appid in apps), key=len)
        if any(apps <= more and dlc <= bundle.dlc_price for more, dlc in rivals):
            continue
        kept.append(bundle)
        for appid in apps:
            holding[appid].append((apps, bundle.dlc_price))
    return kept


_VALUES: Final[Mapping[BundleSort, Callable[[Bundle], Any]]] = frozendict(
    {
        BundleSort.NAME: lambda bundle: bundle.name and bundle.name.casefold(),
        BundleSort.PAY: lambda bundle: bundle.pay,
        BundleSort.SEPARATELY: lambda bundle: bundle.separately,
        BundleSort.SAVED: lambda bundle: bundle.saved,
        BundleSort.DLC: lambda bundle: bundle.dlc_price,
        BundleSort.OTHER: lambda bundle: len(bundle.other),
        BundleSort.HAVE: lambda bundle: bundle.have,
        BundleSort.ENDS: lambda bundle: bundle.ends,
    }
)
"""What each column orders a bundle by; ``None`` for a blank."""


def _ordered(bundles: Iterable[Bundle], ask: BundleAsk) -> list[Bundle]:
    """
    Order bundles by the column asked.

    :param bundles: The bundles.
    :param ask: The search.
    :return: They, the blanks last in either direction, and of two alike the lower id first.
    """
    value = _VALUES[ask.sort]
    by_id = sorted(bundles, key=lambda bundle: bundle.bundleid)
    filled = [bundle for bundle in by_id if value(bundle) is not None]
    return [
        *sorted(filled, key=value, reverse=ask.descending),
        *(bundle for bundle in by_id if value(bundle) is None),
    ]


def _chosen(connection: Connection, apps: str) -> set[int]:
    """
    Read the apps of the set the user chose.

    :param connection: The profile database.
    :param apps: The set, as the address calls it.
    :return: Its apps, those the account has included.
    :raise steam_manager.organize.common.UserDataError: When it is the wishlist, or a category of
        it, and no sync has fetched the wishlist.
    """
    kind, _, key = apps.partition(":")
    if kind == "list":
        listed = select(CustomListApp.appid).where(CustomListApp.custom_list == key)
        return set(connection.scalars(listed))
    refusal = "no sync has fetched the wishlist yet"
    require_loaded(connection, Kind.WISHLIST, refusal, sync="wishlist")
    if kind == "wishlist":
        return set(connection.scalars(select(WishlistItem.appid)))
    placed = select(WishlistItemCategory.appid).where(WishlistItemCategory.categoryid == int(key))
    return set(connection.scalars(placed))


def _unasked(connection: Connection, apps: Iterable[int], home_country: str) -> int:
    """
    Count the apps that the home store was never asked about in full, whose bundles can be missing.

    :param connection: The profile database.
    :param apps: The apps.
    :param home_country: The profile's home country.
    :return: How many of those the account lacks: one that the store doesn't know was asked about.
    """
    listed = func.json_each(json.dumps(list(apps))).table_valued("value")
    asked = exists().where(
        # A sync's or the imported catalog's: all there are, named for SQLite to use the whole key.
        LoadedAnswer.source.in_(("steam", "kaggle")),
        LoadedAnswer.kind == str(Kind.STORE_ITEM),
        LoadedAnswer.key == cast(listed.c.value, Text),
        LoadedAnswer.country == home_country,
    )
    return connection.execute(
        select(func.count()).select_from(listed).where(~asked, ~held(listed.c.value))
    ).scalar_one()


def find_bundles(
    connection: Connection, ask: BundleAsk, choices: Choices, *, home_country: str, now: datetime
) -> Found:
    """
    Find the bundles that cost the account less than the apps it cares about, bought separately.

    :param connection: The profile database.
    :param ask: The search.
    :param choices: What the page offers, which tells what IsThereAnyDeal's amounts are worth.
    :param home_country: The profile's home country.
    :param now: The time.
    :return: The bundles within its limits, but for those another one beats, unless it asks for
        them; and how many can't be judged.
    :raise steam_manager.organize.common.UserDataError: When no sync has fetched the wishlist that
        the search is about.
    """
    cared = _chosen(connection, ask.apps)
    market = _Market(connection, home_country)
    cared -= market.had
    made = [(bundle, *market.parts(bundle.apps)) for bundle in market.bundles]
    judge = _Judge(
        market=market,
        itad=_read_itad(connection, ask.shops, choices.unit, home_country),
        missing=_read_dlc(connection, cared & market.apps.keys(), home_country),
        cared=cared,
        step=_rounding(made),
        now=f"{now.astimezone(UTC):%Y-%m-%d %H:%M:%S}",
    )
    weighed, left_out = judge.look(made)
    kept = [bundle for bundle in weighed if _within(bundle, ask)]
    if not ask.beaten:
        kept = _unbeaten(kept)
    bundles = _ordered(kept, ask)[:MOST_BUNDLES]
    wanted = {app.cost.appid for bundle in bundles for app in bundle.wanted}
    return Found(
        bundles=tuple(bundles),
        total=len(kept),
        left_out=left_out,
        unasked=_unasked(connection, cared, home_country),
        whole=judge.step >= _UNIT,
        steam_days=_days(time for bundle in bundles for time in bundle.fetched),
        itad_days=_days(time for appid, time in judge.itad.fetched.items() if appid in wanted),
    )
