"""Tests for the bundles worth a look: what the page offers, what it is asked, what it finds."""

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager.answers import Kind
from steam_manager.browse.bundles import (
    BundleAsk,
    BundleSort,
    Choice,
    Choices,
    bundle_ask,
    read_choices,
)
from steam_manager.browse.grid import open_reader
from steam_manager.browse.sql import QueryError
from tests.steam_manager.db.reports._parity import report_database

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable, Mapping, Sequence
    from pathlib import Path

    from sqlalchemy import Connection

    from tests.steam_manager.db.reports._parity import Sample

NAMES: Final = {70: "Half-Life", 400: "Portal", 620: "Portal 2"}
"""The names of the apps the tests sell; any other app has none."""
FETCHED: Final = "2026-12-27 10:00:00"
"""When every answer was fetched."""


@dataclass(frozen=True, slots=True)
class Sold:
    """A package, or a bundle, as a store sells it."""

    id: int
    """Its id."""
    apps: tuple[int, ...]
    """The apps it holds."""
    price: int
    """What it costs, in hundredths."""
    kind: str = "package"
    """``package`` or ``bundle``."""
    offer: Mapping[str, object] = field(default_factory=dict)
    """Its other columns, such as its name."""
    priced: Mapping[str, object] = field(default_factory=dict)
    """Its price's other columns, such as the bundle's discount."""


PORTAL_BUNDLE: Final = (
    Sold(515, (400,), 3399),
    Sold(7877, (620,), 3399),
    Sold(
        234,
        (400, 620),
        5098,
        kind="bundle",
        offer={"name": "Portal Bundle"},
        priced={"bundle_discount_pct": 25},
    ),
)
"""The *Portal Bundle* as Steam sold it in Brazil, and the package of each of its apps."""


def _rows(
    sold: Iterable[Sold], *, wished: Iterable[int] = (400, 620), owned: Iterable[int] = ()
) -> dict[str, list[dict[str, object]]]:
    """
    Fill the tables of a database.

    :param sold: What the home store sells, each on the page of every app it holds.
    :param wished: The apps on the wishlist.
    :param owned: The apps in the library.
    :return: The rows by table, in an order the foreign keys allow.
    """
    offers = [(offer, {"kind": offer.kind, "id": offer.id}) for offer in sold]
    held = [(offer, key, appid) for offer, key in offers for appid in offer.apps]
    apps = {*wished, *owned, *(appid for *_, appid in held)}
    marks = (Kind.WISHLIST, Kind.OWNED_GAMES, Kind.LICENSES)
    return {
        "app": [{"appid": appid, "name": NAMES.get(appid), "type": 0} for appid in apps],
        "offer": [{**key, **offer.offer} for offer, key in offers],
        "offer_app": [{**key, "country": "BR", "appid": appid} for _, key, appid in held],
        "app_offer": [
            {**key, "appid": appid, "is_best": int(offer.apps == (appid,))}
            for offer, key, appid in held
        ],
        "offer_price": [
            {
                **key,
                "country": "BR",
                "final_price_in_cents": offer.price,
                "fetched_at": FETCHED,
                **offer.priced,
            }
            for offer, key in offers
        ],
        "wishlist_item": [{"appid": appid, "position": appid} for appid in wished],
        "owned_game": [{"appid": appid} for appid in owned],
        "loaded_answer": [
            {
                "source": "steam",
                "kind": str(kind),
                "key": "76561197960287930",
                "country": "",
                "fetched_at": FETCHED,
                "describes": 0,
            }
            for kind in marks
        ],
    }


@contextmanager
def _opened(folder: Path, sample: Sample) -> Generator[Connection]:
    """
    Open a database that holds some rows, as the web interface reads one.

    :param folder: Where it goes.
    :param sample: The rows.
    :yield: A connection that can only read it.
    """
    report_database(folder, sample, home_country="BR").close()
    engine = open_reader(folder / "steam.sqlite")
    with engine.connect() as connection:
        yield connection
    engine.dispose()


def _choices(folder: Path, sample: Sample) -> Choices:
    """
    Read what the page offers over some rows.

    :param folder: Where the database goes.
    :param sample: The rows.
    :return: The choices, at home in Brazil.
    """
    with _opened(folder, sample) as connection:
        return read_choices(connection, "BR")


def _deals(
    appid: int, prices: Sequence[tuple[str, str | None, int]], *, country: str = "BR"
) -> Sample:
    """
    Give an app's prices at IsThereAnyDeal's shops.

    :param appid: The app.
    :param prices: Each shop, the DRMs of its copy, as a JSON array, and its price without a cut.
    :param country: The country they were asked for.
    :return: The rows.
    """
    return {
        "itad_app": [{"appid": appid, "country": country, "itad_game_id": f"game-{appid}"}],
        "itad_shop_price": [
            {
                "appid": appid,
                "position": position,
                "shop": shop,
                "drm": drm,
                "price_amount_int": regular,
                "regular_amount_int": regular,
                "cut": 0,
                "url": f"https://itad.link/{position}",
            }
            for position, (shop, drm, regular) in enumerate(prices)
        ],
    }


def _together(*samples: Sample) -> Sample:
    r"""
    Put the rows of several samples in one.

    :param \*samples: The samples.
    :return: Every row, by table.
    """
    tables = dict.fromkeys(table for sample in samples for table in sample)
    return {
        table: [row for sample in samples for row in sample.get(table, ())] for table in tables
    }


def test_the_menu_counts_what_each_choice_leaves(tmp_path: Path) -> None:
    """Each choice says how many of its apps the account lacks; one without a name, its number."""
    organized: Sample = {
        "wishlist_category": [{"categoryid": 2}, {"categoryid": 1, "name": "Later"}],
        "wishlist_item_category": [
            {"appid": 70, "categoryid": 1},
            {"appid": 400, "categoryid": 1},
        ],
        "custom_list": [{"name": "Co-op"}],
        "custom_list_app": [
            {"custom_list": "Co-op", "appid": 70},
            {"custom_list": "Co-op", "appid": 620},
        ],
    }
    rows = _rows(PORTAL_BUNDLE, wished=(70, 400, 620), owned=(70,))

    choices = _choices(tmp_path, {**rows, **organized})

    assert choices.apps == (
        Choice("wishlist", "Wishlist", 2),
        Choice("category:1", "Wishlist category: Later", 1),
        Choice("category:2", "Wishlist category 2", 0),
        Choice("list:Co-op", "Custom list: Co-op", 1),
    )


def test_the_shops_are_those_with_copies_for_steam(tmp_path: Path) -> None:
    """Only a shop whose copy at home is known to activate on Steam can be chosen."""
    steam = '["Steam"]'
    deals = _deals(
        620,
        [
            ("Steam", steam, 3399),
            ("GreenManGaming", steam, 3399),
            ("Fanatical", '["Drm Free", "Steam"]', 3399),
            ("GOG", '["GOG"]', 100),
            ("Untold", None, 100),
        ],
    )
    abroad = _deals(400, [("Abroad", steam, 100)], country="US")

    choices = _choices(tmp_path, _together(_rows(PORTAL_BUNDLE), deals, abroad))

    assert (choices.shops, choices.unit) == (("Fanatical", "GreenManGaming"), 1)


@pytest.mark.parametrize(
    ("steam", "itad", "unit", "mismatched"),
    [(3399, 3399, 1, False), (198000, 1980, 100, False), (3399, 680, None, True)],
)
def test_steams_own_price_tells_itads_unit(
    tmp_path: Path, steam: int, itad: int, unit: int | None, *, mismatched: bool
) -> None:
    """Most apps decide what an amount is worth: not an odd one, a sale or those now free."""
    appids = (400, 620, 70, 280, 360)
    sold = [
        Sold(appid, (appid,), steam // 2, priced={"original_price_in_cents": steam})
        for appid in appids
    ]
    regulars = (itad, itad, itad + 1, 0, 0)
    deals = [
        _deals(appid, [("Steam", None, regular), ("Fanatical", '["Steam"]', regular)])
        for appid, regular in zip(appids, regulars, strict=True)
    ]

    choices = _choices(tmp_path, _together(_rows(sold), *deals))

    assert (choices.unit, choices.mismatched) == (unit, mismatched)
    assert choices.shops == (("Fanatical",) if unit else ())


def test_without_itads_prices_there_is_no_unit(tmp_path: Path) -> None:
    """No price to compare isn't a mismatch: the source may be off, or not synced yet."""
    choices = _choices(tmp_path, _rows(PORTAL_BUNDLE))

    assert (choices.unit, choices.mismatched, choices.shops) == (None, False, ())


@pytest.mark.parametrize("missing", [(), (Kind.OWNED_GAMES,), (Kind.OWNED_GAMES, Kind.LICENSES)])
def test_the_page_knows_what_no_sync_fetched(tmp_path: Path, missing: tuple[Kind, ...]) -> None:
    """Without the library or the licenses, what only they would tell counts as new."""
    rows = _rows(PORTAL_BUNDLE)
    rows["loaded_answer"] = [row for row in rows["loaded_answer"] if row["kind"] not in missing]

    assert _choices(tmp_path, rows).unfetched == missing


CHOICES: Final = Choices(
    apps=(
        Choice("wishlist", "Wishlist", 2),
        Choice("category:1", "Wishlist category: Later", 1),
        Choice("list:Co-op", "Custom list: Co-op", 1),
    ),
    shops=("Fanatical", "GreenManGaming"),
    unit=1,
    mismatched=False,
    unfetched=(),
)
"""What a page offers."""


@pytest.mark.parametrize(
    ("params", "shops", "ask"),
    [
        ({}, [], BundleAsk()),
        ({"apps": "", "pay": "", "dlc": " ", "name": " ", "sort": ""}, [], BundleAsk()),
        ({}, ["any"], BundleAsk(shops=frozenset(CHOICES.shops))),
        (
            {
                "apps": "list:Co-op",
                "pay": "49.90",
                "dlc": " .5 ",
                "name": " portal ",
                "beaten": "1",
                "sort": "-ends",
            },
            ["Fanatical"],
            BundleAsk(
                apps="list:Co-op",
                shops=frozenset({"Fanatical"}),
                pay=Decimal(4990),
                dlc=Decimal(50),
                name="portal",
                beaten=True,
                sort=BundleSort.ENDS,
                descending=True,
            ),
        ),
        ({"sort": "name"}, [], BundleAsk(sort=BundleSort.NAME, descending=False)),
    ],
)
def test_the_address_is_read(
    params: Mapping[str, str], shops: Sequence[str], ask: BundleAsk
) -> None:
    """Every choice is in the address, and one left out, or empty, takes its default."""
    assert bundle_ask(params, shops, CHOICES) == ask


@pytest.mark.parametrize("shop", ["Fanatical", "any"])
def test_a_shop_passes_unused_without_itads_prices(shop: str) -> None:
    """A bookmark of a shop still opens the page while it does without IsThereAnyDeal's prices."""
    assert bundle_ask({}, [shop], replace(CHOICES, shops=(), unit=None)) == BundleAsk()


@pytest.mark.parametrize(
    ("params", "shops", "refusal"),
    [
        ({"apps": "category:9"}, [], "Apps you care about has no choice 'category:9'"),
        ({}, ["Fanatical", "Nope"], "Separately at has no shop 'Nope'"),
        *(
            (
                {"pay": amount},
                [],
                f"You pay up to takes an amount such as 50 or 49.90, not {amount!r}",
            )
            for amount in ("x", "-1", "nan", "49,90", ".", "1e999999999")
        ),
        ({"dlc": "x"}, [], "Missing DLC up to takes an amount such as 50 or 49.90, not 'x'"),
        ({"beaten": "yes"}, [], "Also those another beats takes 1 or nothing, not 'yes'"),
        (
            {"sort": "price"},
            [],
            (
                "the page sorts by name, pay, separately, saved, dlc, other, have or ends,"
                " not 'price'"
            ),
        ),
    ],
)
def test_a_value_the_page_doesnt_offer_is_refused(
    params: Mapping[str, str], shops: Sequence[str], refusal: str
) -> None:
    """The refusal names the field as the page does, and what the address holds."""
    with pytest.raises(QueryError) as refused:
        bundle_ask(params, shops, CHOICES)

    assert str(refused.value) == refusal
