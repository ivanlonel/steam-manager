"""Turn IsThereAnyDeal's answer about an app into its best deal, its lows and its shops' prices."""

import json
from typing import TYPE_CHECKING, Final

from steam_manager.db.schema.itad import ItadApp, ItadShopPrice
from steam_manager.loader.rows import MalformedAnswerError

if TYPE_CHECKING:
    from collections.abc import Iterable

    from steam_manager.itad import ItadAmount, ItadAppAnswer, ItadDeal, ItadLow
    from steam_manager.loader.rows import Findings, Rows

__all__ = ["prices"]

_AMOUNT: Final = frozenset({"amount", "amount_int", "currency"})
_NAMED: Final = frozenset({"id", "name"})
_DEAL: Final = frozenset(
    {
        "shop",
        "price",
        "regular",
        "cut",
        "store_low",
        "flag",
        "drm",
        "platforms",
        "timestamp",
        "expiry",
        "url",
    }
)
_DEALS: Final = "itad_app.prices.deals[]"


def prices(
    appid: int, country: str, answer: ItadAppAnswer, rows: Rows, findings: Findings
) -> None:
    """
    Turn IsThereAnyDeal's answer about an app into rows, or into none when it names no game.

    The app gets one row, with its best deal and its lows, and one for each price of a shop. The
    best deal is the lowest price, then the lowest shop id. Not stored: the prices' and the
    historical low's ``id``, the game the answer names; each shop's ``id``, which breaks ties,
    as its name is stored; each amount's ``amount``, which ``amount_int`` repeats; each deal's
    ``flag``, ``platforms``, ``timestamp`` and ``expiry``; and the prices' ``all_time`` low, which
    the historical low repeats with its shop and date. A deal's ``voucher`` is reported: none
    comes by default, and nothing stores it.

    :param appid: The app.
    :param country: The home country the prices were asked for.
    :param answer: IsThereAnyDeal's game for the appid, its prices and its historical low.
    :param rows: Where the rows go.
    :param findings: Where fields nothing stores are counted.
    :raise MalformedAnswerError: When the amounts come in more than one currency.
    """
    findings.rest(answer, "itad_app", {"game", "prices", "history_low"})
    if answer.game is None:
        return
    amounts: list[ItadAmount] = []
    best = y1 = m3 = None
    if (found := answer.prices) is not None:
        findings.rest(found, "itad_app.prices", {"id", "history_low", "deals"})
        lows = found.history_low
        findings.rest(lows, "itad_app.prices.history_low", {"all_time", "y1", "m3"})
        y1, m3 = lows.y1, lows.m3
        amounts += _amounts(
            findings, "itad_app.prices.history_low", all_time=lows.all_time, y1=y1, m3=m3
        )
        for deal in found.deals:
            amounts += _deal(deal, findings)
        best = min(
            found.deals, key=lambda deal: (deal.price.amount_int, deal.shop.id), default=None
        )
    low = None if answer.history_low is None else answer.history_low.low
    if low is not None:
        amounts += _low(low, answer, findings)
    currencies = sorted({amount.currency for amount in amounts})
    if len(currencies) > 1:
        message = f"itad_app has prices in more than one currency: {', '.join(currencies)}"
        raise MalformedAnswerError(message)
    rows.add(
        ItadApp,
        appid=appid,
        country=country,
        itad_game_id=answer.game,
        itad_currency=currencies[0] if currencies else None,
        itad_best_price_amount_int=None if best is None else best.price.amount_int,
        itad_best_regular_amount_int=None if best is None else best.regular.amount_int,
        itad_best_cut=None if best is None else best.cut,
        itad_best_shop=None if best is None else best.shop.name,
        itad_best_url=None if best is None else best.url,
        itad_low_price_amount_int=None if low is None else low.price.amount_int,
        itad_low_regular_amount_int=None if low is None else low.regular.amount_int,
        itad_low_cut=None if low is None else low.cut,
        itad_low_shop=None if low is None else low.shop.name,
        itad_low_at=None if low is None else low.timestamp,
        itad_low_1y_amount_int=None if y1 is None else y1.amount_int,
        itad_low_3m_amount_int=None if m3 is None else m3.amount_int,
    )
    if found is not None:
        _shop_prices(appid, found.deals, rows)


def _shop_prices(appid: int, deals: Iterable[ItadDeal], rows: Rows) -> None:
    """
    Add what each shop asks for an app.

    :param appid: The app.
    :param deals: The shops' deals, in the answer's order.
    :param rows: Where the rows go.
    """
    for position, deal in enumerate(deals):
        drms = [drm.name for drm in deal.drm]
        rows.add(
            ItadShopPrice,
            appid=appid,
            position=position,
            shop=deal.shop.name,
            drm=json.dumps(drms, ensure_ascii=False) if drms else None,
            price_amount_int=deal.price.amount_int,
            regular_amount_int=deal.regular.amount_int,
            cut=deal.cut,
            low_amount_int=None if deal.store_low is None else deal.store_low.amount_int,
            url=deal.url,
        )


def _deal(deal: ItadDeal, findings: Findings) -> list[ItadAmount]:
    """
    Report what a deal sent that no model declares.

    :param deal: One shop's deal.
    :param findings: Where fields nothing stores are counted.
    :return: Its amounts.
    """
    findings.rest(deal, _DEALS, _DEAL)
    findings.rest(deal.shop, f"{_DEALS}.shop", _NAMED)
    for drm in deal.drm:
        findings.rest(drm, f"{_DEALS}.drm[]", _NAMED)
    for platform in deal.platforms:
        findings.rest(platform, f"{_DEALS}.platforms[]", _NAMED)
    return _amounts(
        findings, _DEALS, price=deal.price, regular=deal.regular, store_low=deal.store_low
    )


def _low(low: ItadLow, answer: ItadAppAnswer, findings: Findings) -> list[ItadAmount]:
    """
    Report what the historical low sent that no model declares.

    :param low: The game's lowest price ever.
    :param answer: The answer it came in.
    :param findings: Where fields nothing stores are counted.
    :return: Its amounts.
    """
    findings.rest(answer.history_low, "itad_app.history_low", {"id", "low"})
    path = "itad_app.history_low.low"
    findings.rest(low, path, {"shop", "price", "regular", "cut", "timestamp"})
    findings.rest(low.shop, f"{path}.shop", _NAMED)
    return _amounts(findings, path, price=low.price, regular=low.regular)


def _amounts(findings: Findings, path: str, **amounts: ItadAmount | None) -> list[ItadAmount]:
    r"""
    Report what each amount sent that no model declares, and list the amounts sent.

    :param findings: Where fields nothing stores are counted.
    :param path: Where the amounts sit in the answer.
    :param \*\*amounts: Each amount by its field's name, or ``None`` when not sent.
    :return: The amounts sent.
    """
    for name, amount in amounts.items():
        findings.rest(amount, f"{path}.{name}", _AMOUNT)
    return [amount for amount in amounts.values() if amount is not None]
