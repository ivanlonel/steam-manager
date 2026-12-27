"""The tables of IsThereAnyDeal's prices: an app's best deal and lows, and each shop's price."""

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from steam_manager.db.schema.apps import App
from steam_manager.db.schema.base import STRICT, SteamBase

__all__ = ["ItadApp", "ItadShopPrice"]


class ItadApp(SteamBase):
    """
    An app's game on IsThereAnyDeal: its best deal now, its historical low and two recent lows.

    Amounts are IsThereAnyDeal's ``amountInt`` as sent: cents for most currencies, but whole
    yen, won and rupiah, where Steam's ``*_in_cents`` are still hundredths. An app
    IsThereAnyDeal knows of no game for has no row; a figure it sent none for is blank.
    """

    __tablename__ = "itad_app"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    country: Mapped[str]
    """The home country the prices were asked for."""
    itad_game_id: Mapped[str]
    """IsThereAnyDeal's id of the game the appid names."""
    itad_currency: Mapped[str | None]
    """The currency of every amount in the row."""
    itad_best_price_amount_int: Mapped[int | None]
    """The lowest price now, at any shop."""
    itad_best_regular_amount_int: Mapped[int | None]
    """That shop's price without a cut."""
    itad_best_cut: Mapped[int | None]
    """That shop's cut, in percent."""
    itad_best_shop: Mapped[str | None]
    """The shop: the one with the lowest id, when several sell at that price."""
    itad_best_url: Mapped[str | None]
    """The link to the deal, as IsThereAnyDeal sent it."""
    itad_low_price_amount_int: Mapped[int | None]
    """The lowest price ever, at any shop."""
    itad_low_regular_amount_int: Mapped[int | None]
    """That shop's price without a cut, then."""
    itad_low_cut: Mapped[int | None]
    """That shop's cut then, in percent."""
    itad_low_shop: Mapped[str | None]
    """The shop that sold it so."""
    itad_low_at: Mapped[str | None]
    """When it sold so, as IsThereAnyDeal sent it."""
    itad_low_1y_amount_int: Mapped[int | None]
    """The lowest price in the last year."""
    itad_low_3m_amount_int: Mapped[int | None]
    """The lowest price in the last three months."""


class ItadShopPrice(SteamBase):
    """
    What a shop asks for an app now, and the lowest price IsThereAnyDeal recorded there.

    Amounts are as in :class:`ItadApp`, whose row gives their currency and their country. A shop
    can ask two prices, as for keys of two platforms, which :attr:`drm` tells apart. The key is
    the app's, not that row's: an older release still running can delete the row, and doesn't
    know this table.
    """

    __tablename__ = "itad_shop_price"
    __table_args__ = STRICT

    appid: Mapped[int] = mapped_column(ForeignKey(App.appid), primary_key=True)
    """The app."""
    position: Mapped[int] = mapped_column(primary_key=True)
    """The price's place in IsThereAnyDeal's list, from 0."""
    shop: Mapped[str]
    """The shop."""
    drm: Mapped[str | None]
    """
    The DRMs the game comes with there, such as Steam for a key, as a JSON array of their names;
    blank when IsThereAnyDeal names none, as for Steam itself.
    """
    price_amount_int: Mapped[int]
    """Its price now."""
    regular_amount_int: Mapped[int]
    """Its price without a cut."""
    cut: Mapped[int]
    """Its cut, in percent."""
    low_amount_int: Mapped[int | None]
    """The lowest price IsThereAnyDeal recorded there, blank when it recorded none."""
    url: Mapped[str]
    """The link to the price, as IsThereAnyDeal sent it."""
