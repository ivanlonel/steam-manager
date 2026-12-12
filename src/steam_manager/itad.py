"""Ask IsThereAnyDeal for an app's prices at every store, and its historical low."""

from typing import Final

from pydantic import Field

from steam_manager.steam.models.base import SteamModel

__all__ = [
    "ITAD",
    "ItadAmount",
    "ItadAppAnswer",
    "ItadDeal",
    "ItadHistoryLow",
    "ItadLow",
    "ItadLows",
    "ItadNamed",
    "ItadPrices",
]

ITAD: Final = "itad"
"""The source of the answers built from IsThereAnyDeal's."""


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
