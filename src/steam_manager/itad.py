"""Ask IsThereAnyDeal for an app's prices at every store, and its historical low."""

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final, cast

from pydantic import Field

from steam_manager.answers import Answer, Kind
from steam_manager.steam.models.base import SteamModel
from steam_manager.steam.webapi import is_json

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Sequence

    import httpx2

    from steam_manager.transport import Transport

__all__ = [
    "API",
    "ITAD",
    "ITAD_BATCH",
    "ITAD_INTERVAL",
    "KEY_HEADER",
    "REFUSED",
    "STEAM_SHOP",
    "ItadAmount",
    "ItadAppAnswer",
    "ItadDeal",
    "ItadHistoryLow",
    "ItadKey",
    "ItadLow",
    "ItadLows",
    "ItadNamed",
    "ItadPrices",
    "ItadRefusedError",
    "ItadUncheckedError",
    "check_key",
    "itad_apps",
]

ITAD: Final = "itad"
"""The source of the answers built from IsThereAnyDeal's."""
API: Final = "https://api.isthereanydeal.com"
"""IsThereAnyDeal's API, which takes JSON lists of ids as POST bodies."""
STEAM_SHOP: Final = 61
"""IsThereAnyDeal's id of Steam among its shops (the spike of 2026-12-12)."""
ITAD_BATCH: Final = 200
"""The most ids the prices and the historical lows take in one request: 201 get HTTP 400."""
ITAD_INTERVAL: Final = 0.5
"""Seconds between two requests to IsThereAnyDeal: 600 in five minutes, under its 1,000."""
KEY_HEADER: Final = "ITAD-API-Key"
"""The header the API key travels in, never the URL."""
REFUSED: Final = frozenset({403})
"""
The status of a price request with a wrong key or none; the lookup answers either (the spike of
2026-12-12).
"""
_CHECKED: Final = 620
"""Portal 2, which :func:`check_key` asks about."""


@dataclass(frozen=True, slots=True)
class ItadKey:
    """The API key of the app a user registered on IsThereAnyDeal."""

    key: str = field(repr=False)
    """The key, sent only in the :data:`KEY_HEADER` header."""


class ItadRefusedError(Exception):
    """IsThereAnyDeal refused an API key; the message never quotes it."""

    def __init__(self, status: int) -> None:
        """
        Name the status IsThereAnyDeal refused the key with.

        :param status: The answer's HTTP status.
        """
        super().__init__(f"IsThereAnyDeal refused the API key (HTTP {status})")
        self.status: int = status
        """The answer's HTTP status."""


class ItadUncheckedError(Exception):
    """IsThereAnyDeal named no game for the app that checks a key, so nothing could check it."""


class ItadAmount(SteamModel):
    """An amount of money, in one currency."""

    amount: float
    """The amount, as a decimal number."""
    amount_int: int = Field(alias="amountInt")
    """
    The amount in the currency's smallest unit as IsThereAnyDeal counts it: cents for most, but
    whole yen, won and rupiah (the spike of 2026-12-12).
    """
    currency: str
    """The ISO 4217 code of the currency."""


class ItadNamed(SteamModel):
    """Something IsThereAnyDeal names by id: a shop, a DRM or a platform."""

    id: int
    """IsThereAnyDeal's id of it."""
    name: str
    """Its name."""


class ItadDeal(SteamModel):
    """A shop's current price for a game."""

    shop: ItadNamed
    """The shop."""
    price: ItadAmount
    """The price now."""
    regular: ItadAmount
    """The shop's price without a cut."""
    cut: int
    """The cut, in percent."""
    voucher: str | None = None
    """The voucher code the price needs, if any."""
    store_low: ItadAmount | None = Field(default=None, alias="storeLow")
    """The shop's own lowest price for the game."""
    flag: str | None = None
    """IsThereAnyDeal's mark on the price, such as ``H`` for a historical low."""
    drm: tuple[ItadNamed, ...] = ()
    """The DRMs the game comes with from the shop."""
    platforms: tuple[ItadNamed, ...] = ()
    """The platforms the shop sells the game for."""
    timestamp: str
    """When the price began, as IsThereAnyDeal sent it."""
    expiry: str | None = None
    """When the price ends, if the shop said."""
    url: str
    """The link to the deal, as IsThereAnyDeal sent it."""


class ItadLows(SteamModel):
    """A game's lowest prices at any shop: ever, in the last year and in the last three months."""

    all_time: ItadAmount | None = Field(default=None, alias="all")
    """The lowest price ever."""
    y1: ItadAmount | None = None
    """The lowest price in the last year."""
    m3: ItadAmount | None = None
    """The lowest price in the last three months."""


class ItadPrices(SteamModel):
    """A game's item of IsThereAnyDeal's prices: its lows and every shop's current deal."""

    id: str
    """IsThereAnyDeal's id of the game."""
    history_low: ItadLows = Field(alias="historyLow")
    """Its lowest prices over three periods."""
    deals: tuple[ItadDeal, ...] = ()
    """Each shop's current price."""


class ItadLow(SteamModel):
    """A game's lowest price ever, with the shop and the date."""

    shop: ItadNamed
    """The shop that sold it so."""
    price: ItadAmount
    """The price."""
    regular: ItadAmount
    """The shop's price without a cut, then."""
    cut: int
    """The cut, in percent."""
    timestamp: str
    """When the shop sold it so, as IsThereAnyDeal sent it."""


class ItadHistoryLow(SteamModel):
    """A game's item of IsThereAnyDeal's historical lows."""

    id: str
    """IsThereAnyDeal's id of the game."""
    low: ItadLow
    """Its lowest price ever."""


class ItadAppAnswer(SteamModel):
    """
    What IsThereAnyDeal says about one app, built from its three answers: each item as sent.

    All three keys are always built, ``null`` where IsThereAnyDeal sent nothing: for an appid it
    doesn't know, and for a game it has no deal or no historical low for. An answer missing a key
    is malformed.
    """

    game: str | None
    """IsThereAnyDeal's id of the game the appid names."""
    prices: ItadPrices | None
    """The game's item of the prices."""
    history_low: ItadHistoryLow | None
    """The game's item of the historical lows."""


def _headers(key: ItadKey) -> dict[str, str]:
    """
    Build the headers of a request to IsThereAnyDeal.

    :param key: The API key.
    :return: The key, and a JSON body sent and asked for.
    """
    return {
        KEY_HEADER: key.key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def _named_by(asked: Collection[str]) -> Callable[[httpx2.Response], str | None]:
    """
    Make a check that rejects a lookup not naming exactly the ids asked, each a game or null.

    An id left out would archive as an app IsThereAnyDeal doesn't know.

    :param asked: The ids asked, such as ``app/620``.
    :return: The check.
    """

    def check(response: httpx2.Response) -> str | None:
        if (problem := is_json(response)) is not None:
            return problem
        body = response.json()
        named = (
            isinstance(body, dict)
            and body.keys() == set(asked)
            and all(game is None or isinstance(game, str) for game in body.values())
        )
        return None if named else "not the ids asked"

    return check


def _items_of(asked: Collection[str]) -> Callable[[httpx2.Response], str | None]:
    """
    Make a check that rejects an answer that isn't items, or holds one for a game not asked.

    A game left out passes: IsThereAnyDeal leaves out a game with no deal or no historical low.
    A refusal passes too, for the caller to raise.

    :param asked: The games asked.
    :return: The check.
    """

    def check(response: httpx2.Response) -> str | None:
        if response.status_code in REFUSED:
            return None
        return is_json(response) or _unasked(response.json(), asked)

    return check


def _unasked(items: object, asked: Collection[str]) -> str | None:
    """
    Tell why an answer's body isn't items for the games asked.

    :param items: The body.
    :param asked: The games asked.
    :return: Why it is rejected, or ``None``.
    """
    if not (isinstance(items, list) and all(isinstance(item, dict) for item in items)):
        return "not a list of items"
    # An id of another shape, such as a list, would make ``in`` raise: it is refused too.
    matched = all(isinstance(game := item.get("id"), str) and game in asked for item in items)
    if not matched:
        return "an item for a game not asked"
    # A second item would replace the first unseen.
    games = [item["id"] for item in items]
    return None if len(set(games)) == len(games) else "two items for one game"


async def _games(
    transport: Transport, key: ItadKey, appids: Sequence[int]
) -> dict[int, str | None]:
    """
    Look up the game each appid is on IsThereAnyDeal.

    :param transport: Sends the request.
    :param key: The API key.
    :param appids: The appids.
    :return: Each appid's game, or ``None`` when IsThereAnyDeal knows none, in the order given.
    :raise RequestFailedError: When the request failed.
    """
    ids = [f"app/{appid}" for appid in appids]
    response = await transport.post(
        f"{API}/lookup/id/shop/{STEAM_SHOP}/v1",
        interval=ITAD_INTERVAL,
        content=json.dumps(ids),
        headers=_headers(key),
        check=_named_by(ids),
    )
    found = cast("dict[str, str | None]", response.json())
    return {appid: found[f"app/{appid}"] for appid in appids}


async def _items(
    transport: Transport, endpoint: str, key: ItadKey, games: Sequence[str], country: str | None
) -> dict[str, object]:
    """
    Ask one of IsThereAnyDeal's endpoints about games.

    :param transport: Sends the request.
    :param endpoint: The endpoint's path, such as ``games/prices/v3``.
    :param key: The API key.
    :param games: The games.
    :param country: The country whose shops and currency to ask, or ``None`` for the API's own.
    :return: Each game's item, as sent, by game; a game IsThereAnyDeal left out has none.
    :raise ItadRefusedError: When IsThereAnyDeal refuses the key.
    :raise RequestFailedError: When the request failed.
    """
    response = await transport.post(
        f"{API}/{endpoint}",
        interval=ITAD_INTERVAL,
        params=None if country is None else {"country": country},
        content=json.dumps(list(games)),
        headers=_headers(key),
        allow=REFUSED,
        check=_items_of(games),
    )
    if response.status_code in REFUSED:
        raise ItadRefusedError(response.status_code)
    items = cast("list[dict[str, object]]", response.json())
    return {cast("str", item["id"]): item for item in items}


async def check_key(transport: Transport, key: ItadKey) -> None:
    """
    Check an API key with IsThereAnyDeal: look up Portal 2, then ask its prices, which need it.

    :param transport: Sends the requests.
    :param key: The API key.
    :raise ItadRefusedError: When IsThereAnyDeal refuses the key.
    :raise ItadUncheckedError: When the lookup names no game for Portal 2: no prices are asked.
    :raise RequestFailedError: When a request failed.
    """
    games = await _games(transport, key, [_CHECKED])
    known = [game for game in games.values() if game is not None]
    if not known:  # an empty list would get HTTP 400, read as IsThereAnyDeal not answering
        message = f"IsThereAnyDeal named no game for app {_CHECKED}, which checks the key"
        raise ItadUncheckedError(message)
    await _items(transport, "games/prices/v3", key, known, None)


async def itad_apps(
    transport: Transport, key: ItadKey, appids: Sequence[int], *, country: str
) -> list[Answer]:
    """
    Ask IsThereAnyDeal which game each appid is, then those games' prices and historical lows.

    A game two appids name is asked once, and both answers hold its items.

    :param transport: Sends the requests.
    :param key: The API key.
    :param appids: The appids, at most :data:`ITAD_BATCH` of them.
    :param country: The home country, whose shops and currency the prices are in.
    :return: One answer per appid, in the order given: its game, or ``null`` for an appid
        IsThereAnyDeal doesn't know, then the game's items, or ``null`` where it sent none.
    :raise ItadRefusedError: When IsThereAnyDeal refuses the key: no answer of the batch comes.
    :raise RequestFailedError: When a request failed: no answer of the batch comes.
    """
    games = await _games(transport, key, appids)
    known = list(dict.fromkeys(game for game in games.values() if game is not None))
    prices: dict[str, object] = {}
    lows: dict[str, object] = {}
    if known:
        prices = await _items(transport, "games/prices/v3", key, known, country)
        lows = await _items(transport, "games/historylow/v1", key, known, country)
    fetched_at = datetime.now(UTC)
    answers = []
    for appid, game in games.items():
        body = {
            "game": game,
            "prices": None if game is None else prices.get(game),
            "history_low": None if game is None else lows.get(game),
        }
        text = json.dumps(body, ensure_ascii=False)
        answers.append(Answer(ITAD, Kind.ITAD_APP, str(appid), country, text, fetched_at))
    return answers
