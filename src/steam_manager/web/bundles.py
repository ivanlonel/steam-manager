"""
Serve the Bundles page: the bundles that cost less than the apps the user cares about in them.

The page's form is a GET, so its address keeps the search: a bookmark asks it again. The bundles
come from :mod:`steam_manager.browse.bundles`; the page puts them in words.
"""

from functools import partial
from typing import TYPE_CHECKING, Final
from urllib.parse import urlencode

lazy from fastapi import Request, Response  # read when the route is added, from its annotations

from steam_manager.answers import Kind
from steam_manager.browse.bundles import (
    BundleSort,
    LeftOut,
    bundle_ask,
    find_bundles,
    read_choices,
)
from steam_manager.browse.sql import QueryError
from steam_manager.organize.common import UserDataError
from steam_manager.web.common import served_profile

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping
    from datetime import datetime

    from fastapi import FastAPI
    from fastapi.templating import Jinja2Templates

    from steam_manager.browse.bundles import BundleAsk, Found, Past
    from steam_manager.web.common import WebProfile

__all__ = ["bundle_routes"]

_HEADINGS: Final[Mapping[str, BundleSort | None]] = frozendict(
    {
        "Bundle": BundleSort.NAME,
        "You pay": BundleSort.PAY,
        "Separately": BundleSort.SEPARATELY,
        "Saved": BundleSort.SAVED,
        "Apps you care about": None,
        "Missing DLC": BundleSort.DLC,
        "Other new apps": BundleSort.OTHER,
        "You have": BundleSort.HAVE,
        "Sale ends": BundleSort.ENDS,
    }
)
"""The table's headings, each with the column that it sorts by, if any."""
_REASONS: Final[Mapping[LeftOut, str]] = frozendict(
    {
        LeftOut.UNPRICED: "with a new app that has no price at home",
        LeftOut.IN_PART: "sold only whole, or holding a package, of which you have a part",
        LeftOut.UNMATCHED: "whose packages don't add up to Steam's price",
        LeftOut.ENDED: "with a discount that has ended since",
    }
)
"""Why a bundle is left out, after how many are."""
_MISMATCHED: Final = (
    "IsThereAnyDeal's prices don't match Steam's here, so the page does without them."
)
"""What the page says when the two don't speak of the same prices."""


def _written(amount: int, *, whole: bool) -> str:
    """
    Write an amount in the currency's units.

    :param amount: It, in hundredths.
    :param whole: Whether the currency has no use for decimals.
    :return: Such as ``1,049.90``, or ``2,233``.
    """
    return f"{amount / 100:,.{0 if whole else 2}f}"


def _past(past: Past, price: int, money: Callable[[int], str]) -> str:
    """
    Say what an app cost before, beside its price in a bundle.

    :param past: What it cost before.
    :param price: Its price in the bundle.
    :param money: Writes an amount.
    :return: Such as ``5.10 in the last year``.
    """
    if price < past.low:
        return f"below its historical low, {money(past.low)}"
    if past.year is not None and past.year * 100 <= price * 98:  # at least 2% less
        return f"{money(past.year)} in the last year"
    return f"historical low {money(past.low)}, in {past.month}"


def _summary(found: Found, ask: BundleAsk) -> str:
    """
    Say how many bundles there are, and how old their prices.

    :param found: The bundles.
    :param ask: The search.
    :return: Such as ``2 bundles. Steam's prices are of 2026-12-27.``.
    """
    shown = len(found.bundles)
    if not shown:
        limited = ask.pay is not None or ask.dlc is not None or ask.name
        which = " within the limits" if limited else " fetched so far" if found.unasked else ""
        return f"No bundle{which} costs less than the apps you care about in it."
    counted = f"{shown:,} bundle{'' if shown == 1 else 's'}"
    if found.total > shown:
        counted = f"The first {shown:,} of {found.total:,} bundles"
    dated = [
        f"{whose} of {days[0] if days[0] == days[1] else ' to '.join(days)}"
        for whose, days in (
            ("Steam's prices are", found.steam_days),
            ("IsThereAnyDeal's", found.itad_days),
        )
        if days is not None
    ]
    return f"{counted}. {', '.join(dated)}."


def _unfetched(kinds: Collection[Kind]) -> str:
    """
    Say what no sync has fetched of what the account has.

    :param kinds: The library, the licenses' packages, or both.
    :return: The notice.
    """
    names = ["the library" if kind is Kind.OWNED_GAMES else "the licenses" for kind in kinds]
    tellers = "it" if names == ["the library"] else "they"
    return (
        f"No sync has fetched {' or '.join(names)} yet: what only {tellers} would tell counts"
        " as new."
    )


def _headings(
    kept: Iterable[tuple[str, str]], ask: BundleAsk
) -> list[tuple[str, str | None, str | None]]:
    """
    Link each heading to the bundles in its order.

    :param kept: The rest of the address: its fields but the order.
    :param ask: The search.
    :return: For each one its words; its link, or ``None`` for one that doesn't sort; and which
        way it sorts now, if it does. Its link then turns that round; another one begins with the
        smallest, but *Saved* with the largest.
    """
    address = list(kept)
    headings: list[tuple[str, str | None, str | None]] = []
    for words, column in _HEADINGS.items():
        if column is None:
            headings.append((words, None, None))
            continue
        sorting, descending = None, column is BundleSort.SAVED
        if column is ask.sort:
            sorting = "descending" if ask.descending else "ascending"
            descending = not ask.descending
        order = f"-{column}" if descending else str(column)
        headings.append((words, f"?{urlencode([*address, ('sort', order)])}", sorting))
    return headings


def _shown(found: Found, ask: BundleAsk, address: Iterable[tuple[str, str]]) -> dict[str, object]:
    """
    Put the bundles in the page's words.

    :param found: The bundles.
    :param ask: The search.
    :param address: The page's fields, in their order.
    :return: What the template shows, and the functions with which it writes amounts.
    """
    money = partial(_written, whole=found.whole)
    return {
        "found": found,
        "summary": _summary(found, ask),
        "left_out": "; ".join(
            f"{count:,} {_REASONS[reason]}" for reason, count in found.left_out.items()
        ),
        "ended": LeftOut.ENDED in found.left_out,
        "headings": _headings([(key, value) for key, value in address if key != "sort"], ask),
        "money": money,
        "past": partial(_past, money=money),
    }


def bundle_routes(
    app: FastAPI,
    *,
    served: Mapping[int, WebProfile],
    templates: Jinja2Templates,
    now: Callable[[], datetime],
) -> None:
    """
    Add the Bundles page.

    :param app: The application.
    :param served: The profiles, by SteamID64.
    :param templates: The pages' templates.
    :param now: Tells the time, by which a sale has ended or not.
    """

    @app.get("/p/{steamid}/bundles")
    def bundles_page(request: Request, steamid: int) -> Response:
        profile = served_profile(served, steamid)
        home_country = profile.settings.home_country
        # Read as text: a value the form doesn't offer is refused on the page, not with a 422.
        params = request.query_params
        shops = params.getlist("shop")
        shown: dict[str, object] = {"found": None}
        refusal, to_sync = "", False
        with profile.reader.connect() as connection:
            # One transaction, so that a sync's load meanwhile changes nothing of what it reads.
            connection.exec_driver_sql("BEGIN")
            choices = read_choices(connection, home_country)
            try:
                ask = bundle_ask(params, shops, choices)
                found = find_bundles(
                    connection, ask, choices, home_country=home_country, now=now()
                )
            except (QueryError, UserDataError) as error:
                refusal, to_sync = str(error), isinstance(error, UserDataError)
            else:
                shown = _shown(found, ask, params.multi_items())
        page = {
            "settings": profile.settings,
            "asked": params,
            "choices": choices,
            "shops": shops,
            "ticked": ["any shop"] if "any" in shops else [s for s in choices.shops if s in shops],
            "refusal": refusal,
            "to_sync": to_sync,
            "notices": [
                *([_unfetched(choices.unfetched)] if choices.unfetched else []),
                *([_MISMATCHED] if choices.mismatched else []),
            ],
            **shown,
        }
        # Back asks for it again: a sync may have changed its prices since.
        return templates.TemplateResponse(
            request,
            "bundles.html",
            page,
            status_code=400 if refusal else 200,
            headers={"Cache-Control": "no-store"},
        )
