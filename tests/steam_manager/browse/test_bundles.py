"""Tests for the bundles worth a look: what the page offers, what it is asked, what it finds."""

# pylint: disable=too-many-lines  # one test module per source module; the search has many cases

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager.answers import Kind
from steam_manager.browse.bundles import (
    AppCost,
    Bundle,
    BundleAsk,
    BundleSort,
    Choice,
    Choices,
    Found,
    LeftOut,
    Past,
    Separately,
    bundle_ask,
    discounted,
    find_bundles,
    read_choices,
)
from steam_manager.browse.grid import open_reader
from steam_manager.browse.sql import QueryError
from steam_manager.organize.common import UserDataError
from tests.steam_manager.db.reports._parity import report_database

if TYPE_CHECKING:
    from collections.abc import Collection, Generator, Iterable, Mapping, Sequence
    from pathlib import Path

    from sqlalchemy import Connection

    from tests.steam_manager.db.reports._parity import Sample

NAMES: Final = {
    70: "Half-Life",
    280: "Half-Life: Source",
    360: "Half-Life Deathmatch: Source",
    400: "Portal",
    620: "Portal 2",
    104600: "Portal 2 - The Final Hours",
}
"""The names of the apps the tests sell; any other app has none."""
FETCHED: Final = "2026-12-27T10:00:00.250000+00:00"
"""When every answer was fetched."""
NOW: Final = datetime(2026, 12, 28, 12, tzinfo=UTC)
"""When the page is asked for."""


# One field per part of the rows a test changes.
@dataclass(frozen=True, slots=True)
class Sold:  # pylint: disable=too-many-instance-attributes
    """A package, or a bundle, as a store sells it."""

    id: int
    """Its id."""
    apps: tuple[int, ...]
    """The apps a short record says it holds."""
    price: int
    """What it costs, in hundredths."""
    kind: str = "package"
    """``package`` or ``bundle``."""
    pages: tuple[int, ...] | None = None
    """The apps whose page sells it; those it holds when ``None``."""
    country: str = "BR"
    """Where."""
    ends: str | None = None
    """When its discount ends; ``None`` without one."""
    offer: Mapping[str, object] = field(default_factory=dict)
    """Its other columns, such as its name."""
    priced: Mapping[str, object] = field(default_factory=dict)
    """Its price's other columns, such as the bundle's discount."""


PORTAL: Final = Sold(515, (400,), 3399)
"""*Portal* alone, as Steam sold it in Brazil."""
PORTAL_2: Final = Sold(7877, (620,), 3399)
"""*Portal 2* alone."""
BUNDLE: Final = Sold(
    234,
    (400, 620),
    5098,
    kind="bundle",
    offer={"name": "Portal Bundle"},
    priced={"bundle_discount_pct": 25},
)
"""The *Portal Bundle* of the two."""
PORTAL_BUNDLE: Final = (PORTAL, PORTAL_2, BUNDLE)
"""It with the package of each of its apps."""
FINAL_HOURS: Final = Sold(8187, (104600,), 449, pages=(104600, 620))
"""*The Final Hours* alone, which the page of *Portal 2* sells too."""


def _rows(
    sold: Iterable[Sold],
    *,
    wished: Iterable[int] = (400, 620),
    owned: Iterable[int] = (),
    free: Collection[int] = (),
    dlc: Mapping[int, Sequence[int]] | None = None,
) -> dict[str, list[dict[str, object]]]:
    """
    Fill the tables of a database.

    :param sold: What the store sells.
    :param wished: The apps on the wishlist.
    :param owned: The apps in the library.
    :param free: The apps that cost nothing.
    :param dlc: The DLC each game's full entry lists; every other app is a game too.
    :return: The rows by table, in an order the foreign keys allow.
    """
    listed = [(game, appid) for game, extras in (dlc or {}).items() for appid in extras]
    extras = {appid for _, appid in listed}
    offers = [(offer, {"kind": offer.kind, "id": offer.id}) for offer in sold]
    held = [(offer, key, appid) for offer, key in offers for appid in offer.apps]
    paged = [
        (offer.kind == "package", key, appid)
        for offer, key in offers
        for appid in (offer.apps if offer.pages is None else offer.pages)
    ]
    best = {appid: key for package, key, appid in reversed(paged) if package}
    apps = {*wished, *owned, *extras, *(appid for *_, appid in (*held, *paged))}
    marks = (Kind.WISHLIST, Kind.OWNED_GAMES, Kind.PACKAGE_INFO)
    return {
        "app": [
            {
                "appid": appid,
                "name": NAMES.get(appid),
                "type": 4 if appid in extras else 0,
                "is_free": int(appid in free),
            }
            for appid in apps
        ],
        "app_dlc": [
            {"appid": game, "dlc_appid": appid, "position": position}
            for position, (game, appid) in enumerate(listed)
        ],
        "offer": [{**key, **offer.offer} for offer, key in offers],
        "offer_app": [
            {**key, "country": offer.country, "appid": appid} for offer, key, appid in held
        ],
        "app_offer": [
            {**key, "appid": appid, "is_best": int(best.get(appid) is key)}
            for _, key, appid in paged
        ],
        "offer_price": [
            {
                **key,
                "country": offer.country,
                "final_price_in_cents": offer.price,
                "fetched_at": FETCHED,
                **offer.priced,
            }
            for offer, key in offers
        ],
        "offer_discount": [
            {**key, "country": offer.country, "position": 0, "discount_end_date": offer.ends}
            for offer, key in offers
            if offer.ends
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
    appid: int,
    prices: Sequence[tuple[str, str | None, int]] = (),
    *,
    country: str = "BR",
    fetched_at: str = FETCHED,
    before: Mapping[str, object] | None = None,
) -> Sample:
    """
    Give an app's prices at IsThereAnyDeal's shops.

    :param appid: The app.
    :param prices: Each shop, the DRMs of its copy, as a JSON array, and its price without a cut.
    :param country: The country they were asked for.
    :param fetched_at: When.
    :param before: The other columns of its row, such as its historical low.
    :return: The rows.
    """
    return {
        "loaded_answer": [
            {
                "source": "itad",
                "kind": str(Kind.ITAD_APP),
                "key": str(appid),
                "country": country,
                "fetched_at": fetched_at,
                "describes": 0,
            }
        ],
        "itad_app": [
            {"appid": appid, "country": country, "itad_game_id": f"game-{appid}", **(before or {})}
        ],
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


@pytest.mark.parametrize(
    "missing", [(), (Kind.OWNED_GAMES,), (Kind.OWNED_GAMES, Kind.PACKAGE_INFO)]
)
def test_the_page_knows_what_no_sync_fetched(tmp_path: Path, missing: tuple[Kind, ...]) -> None:
    """Without the library, or what the licenses' packages hold, what they tell counts as new."""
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


ASK: Final = BundleAsk()
"""The whole wishlist, at Steam alone, without a limit."""


def _found(
    folder: Path, sample: Sample, ask: BundleAsk = ASK, choices: Choices = CHOICES
) -> Found:
    """
    Look for bundles over some rows.

    :param folder: Where the database goes.
    :param sample: The rows.
    :param ask: The search.
    :param choices: What the page offers.
    :return: What it finds at home in Brazil, at :data:`NOW`.
    """
    with _opened(folder, sample) as connection:
        return find_bundles(connection, ask, choices, home_country="BR", now=NOW)


def _only(found: Found) -> Bundle:
    """
    Take the one bundle a search finds.

    :param found: What it found.
    :return: The bundle.
    """
    assert found.left_out == {}
    (bundle,) = found.bundles
    return bundle


@pytest.mark.parametrize(
    ("price", "percent", "step", "left"),
    [
        (3399, 25, 1, 2549),
        (1990, 25, 1, 1492),
        (99800, 25, 100, 74800),
        (550000, 15, 1000, 467000),
        (3399, 0, 1, 3399),
        (3399, 100, 1, 0),
    ],
)
def test_a_discount_rounds_half_up_to_the_currencys_step(
    price: int, percent: int, step: int, left: int
) -> None:
    """Steam rounds what it takes off, not what is left."""
    assert discounted(price, percent, step) == left


@pytest.mark.parametrize(
    ("owned", "figures", "wanted"),
    [((), (5098, 6798, 0), [400, 620]), ((400,), (2549, 3399, 1), [620])],
)
def test_a_bundle_costs_only_what_the_account_lacks(
    tmp_path: Path, owned: tuple[int, ...], figures: tuple[int, int, int], wanted: list[int]
) -> None:
    """Steam leaves out of a bundle's price what the account has, and so does the comparison."""
    bundle = _only(_found(tmp_path, _rows(PORTAL_BUNDLE, owned=owned)))

    assert (bundle.bundleid, bundle.name) == (234, "Portal Bundle")
    assert (bundle.pay, bundle.separately, bundle.have) == figures
    assert [(app.cost, app.separately) for app in bundle.wanted] == [
        (AppCost(appid, NAMES[appid], 2549), Separately(3399)) for appid in wanted
    ]
    assert bundle.other == ()


def test_a_bundle_names_what_else_it_brings(tmp_path: Path) -> None:
    """A new app nobody asked for costs money, and never counts in the bundle's favour."""
    bundle = replace(BUNDLE, apps=(400, 620, 104600), price=5435)

    found = _only(_found(tmp_path, _rows([PORTAL, PORTAL_2, FINAL_HOURS, bundle])))

    assert (found.pay, found.separately) == (5435, 6798)
    assert found.other == (AppCost(104600, "Portal 2 - The Final Hours", 337),)


@pytest.mark.parametrize(
    ("apps", "wanted"), [("category:1", [620]), ("list:Co-op", [400]), ("wishlist", [400, 620])]
)
def test_the_apps_cared_about_are_those_chosen(
    tmp_path: Path, apps: str, wanted: list[int]
) -> None:
    """The bundle is weighed by the apps of the set chosen, and the rest are other new apps."""
    organized: Sample = {
        "wishlist_category": [{"categoryid": 1, "name": "Later"}],
        "wishlist_item_category": [{"appid": 620, "categoryid": 1}],
        "custom_list": [{"name": "Co-op"}],
        "custom_list_app": [{"custom_list": "Co-op", "appid": 400}],
    }
    bundle = replace(BUNDLE, price=1700, priced={"bundle_discount_pct": 75})
    rows = _rows([PORTAL, PORTAL_2, bundle])

    found = _only(_found(tmp_path, {**rows, **organized}, replace(ASK, apps=apps)))

    assert [app.cost.appid for app in found.wanted] == wanted
    assert [cost.appid for cost in found.other] == [
        appid for appid in (400, 620) if appid not in wanted
    ]
    assert (found.pay, found.separately) == (1700, 3399 * len(wanted))


def test_the_step_is_the_one_most_bundles_fit(tmp_path: Path) -> None:
    """Steam rounds to a step that depends on the currency, which no answer names."""
    tens = [
        Sold(1, (400,), 198000),
        Sold(2, (620,), 99800),
        replace(BUNDLE, price=223300),
        replace(BUNDLE, id=235, price=223300),
        replace(BUNDLE, id=236, price=223350),
    ]

    found = _found(tmp_path, _rows(tens), replace(ASK, beaten=True))

    assert {bundle.bundleid for bundle in found.bundles} == {234, 235}
    assert (found.left_out, found.whole) == ({LeftOut.UNMATCHED: 1}, True)


def test_an_amount_in_cents_isnt_whole(tmp_path: Path) -> None:
    """A step of a cent shows decimals."""
    assert not _found(tmp_path, _rows(PORTAL_BUNDLE)).whole


def test_apps_sold_only_together_count_once(tmp_path: Path) -> None:
    """The package that holds both costs its price once, and each says what it comes with."""
    pack = Sold(38, (280, 360), 3399, offer={"name": "Half-Life: Source Pack"})
    outside = Sold(39, (70, 280, 360), 999, pages=())
    bundle = Sold(5, (280, 360), 3059, kind="bundle", priced={"bundle_discount_pct": 10})

    found = _only(_found(tmp_path, _rows([pack, outside, bundle], wished=(280, 360))))

    assert (found.pay, found.separately) == (3059, 3399)
    names = (NAMES[280], NAMES[360])
    assert [app.cost for app in found.wanted] == [
        AppCost(280, names[0], 3059, beside=(names[1],)),
        AppCost(360, names[1], 3059, beside=(names[0],)),
    ]
    assert {app.separately for app in found.wanted} == {
        Separately(3399, package="Half-Life: Source Pack")
    }


def test_a_package_of_two_takes_the_place_of_ones_own(tmp_path: Path) -> None:
    """The account wouldn't pay for an app alone and again in the package the other needs."""
    alone = Sold(6, (280,), 2000)
    pack = Sold(38, (280, 360), 3399)
    bundle = Sold(5, (280, 360), 3059, kind="bundle", priced={"bundle_discount_pct": 10})

    found = _only(_found(tmp_path, _rows([alone, pack, bundle], wished=(280, 360))))

    assert (found.pay, [app.cost.price for app in found.wanted]) == (3059, [3059, 3059])


COMPLETE: Final = Sold(9, (70, 620), 1900, offer={"name": "Portal 2 and more"})
"""A package that brings more than *Portal 2*, for less."""


@pytest.mark.parametrize(
    ("packages", "free", "cost", "separately"),
    [
        pytest.param([PORTAL_2, Sold(8, (620,), 1999)], (), 1499, Separately(1999), id="cheapest"),
        pytest.param([Sold(8, (), 1999, pages=(620,))], (), 1499, Separately(1999), id="untold"),
        pytest.param(
            [PORTAL_2, Sold(8, (620,), 100, offer={"renewal_time_period": 1})],
            (),
            2549,
            Separately(3399),
            id="never one that renews",
        ),
        pytest.param(
            [Sold(8, (620,), 1999, pages=())], (), 1499, Separately(1999), id="a short record's"
        ),
        pytest.param(
            [PORTAL_2, Sold(8, (620,), 100, pages=())],
            (),
            2549,
            Separately(3399),
            id="its page's first",
        ),
        pytest.param(
            [PORTAL_2, COMPLETE],
            (),
            2549,
            Separately(1900, package="Portal 2 and more"),
            id="one that brings more, only separately",
        ),
        pytest.param(
            [Sold(8, (620,), 1999, pages=()), replace(COMPLETE, pages=())],
            (),
            1499,
            Separately(1900, package="Portal 2 and more"),
            id="short records', one of them its own",
        ),
        pytest.param([], (620,), 0, Separately(0), id="free"),
        pytest.param(
            [Sold(8, (620,), 100)], (620,), 75, Separately(0), id="free, though one sells it"
        ),
    ],
)
def test_an_app_takes_its_cheapest_package(
    tmp_path: Path,
    packages: list[Sold],
    free: tuple[int, ...],
    cost: int,
    separately: Separately,
) -> None:
    """In the bundle, its cheapest that holds nothing else; separately, its cheapest of all."""
    bundle = replace(BUNDLE, price=2549 + cost)

    found = _only(_found(tmp_path, _rows([PORTAL, *packages, bundle], free=free)))

    portal_2 = found.wanted[1]
    assert (portal_2.cost, portal_2.separately) == (AppCost(620, "Portal 2", cost), separately)
    assert found.separately == 3399 + separately.price


def test_a_package_without_the_app_is_no_way_to_buy_it(tmp_path: Path) -> None:
    """An app's page can sell a package that a short record gives to another app alone."""
    found = _only(_found(tmp_path, _rows([PORTAL, PORTAL_2, FINAL_HOURS, BUNDLE])))

    assert found.separately == 6798


def test_a_cheaper_package_that_brings_more_counts_once(tmp_path: Path) -> None:
    """One package that serves both apps is bought once, and named beside each."""
    both = Sold(9, (400, 620), 2000, offer={"name": "Portal Complete"})
    bundle = replace(BUNDLE, price=1700, priced={"bundle_discount_pct": 75})

    found = _only(_found(tmp_path, _rows([PORTAL, PORTAL_2, both, bundle])))

    assert (found.pay, found.separately) == (1700, 2000)
    assert {app.separately for app in found.wanted} == {
        Separately(2000, package="Portal Complete")
    }


@pytest.mark.parametrize(
    ("bundle", "package", "ends"),
    [
        (None, None, None),
        ("2027-01-04 18:00:00", None, "2027-01-04"),
        ("2027-01-04 18:00:00", "2026-12-31 18:00:00", "2026-12-31"),
        ("2026-12-28 12:00:01", "2027-01-04 18:00:00", "2026-12-28"),
        ("2026-12-27 10:00:00", "2027-01-04 18:00:00", "2027-01-04"),
    ],
)
def test_a_sale_ends_with_its_first_discount(
    tmp_path: Path, bundle: str | None, package: str | None, ends: str | None
) -> None:
    """The bundle's or a package's, of those still to end: one over before the fetch is no news."""
    sold = [PORTAL, replace(PORTAL_2, ends=package), replace(BUNDLE, ends=bundle)]

    assert _only(_found(tmp_path, _rows(sold))).ends == ends


def test_a_sale_of_what_the_account_has_is_no_news(tmp_path: Path) -> None:
    """The account doesn't pay for it, so its price can change without a loss."""
    sold = [replace(PORTAL, ends="2026-12-31 18:00:00"), PORTAL_2, BUNDLE]

    assert _only(_found(tmp_path, _rows(sold, owned=(400,)))).ends is None


@pytest.mark.parametrize("price", [1699, 1698])
def test_a_bundle_that_saves_nothing_isnt_shown(tmp_path: Path, price: int) -> None:
    """At the same price as its apps apart, or dearer; it isn't counted as left out either."""
    found = _found(tmp_path, _rows([*PORTAL_BUNDLE, replace(COMPLETE, price=price)]))

    assert (found.bundles, found.total, found.left_out) == ((), 0, {})


PACK: Final = Sold(38, (280, 360), 3399)
"""Two apps sold only together."""
PACK_BUNDLE: Final = Sold(5, (280, 360, 620), 6798, kind="bundle")
"""A bundle that holds them."""


@pytest.mark.parametrize(
    ("sold", "owned", "reason"),
    [
        pytest.param([PORTAL, BUNDLE], (), LeftOut.UNPRICED, id="a new app without a price"),
        pytest.param([PORTAL_2, BUNDLE], (400,), LeftOut.UNMATCHED, id="one the account has"),
        pytest.param(
            [PORTAL, PORTAL_2, replace(BUNDLE, offer={"must_purchase_as_set": 1})],
            (400,),
            LeftOut.IN_PART,
            id="sold only whole",
        ),
        pytest.param(
            [PACK, PORTAL_2, PACK_BUNDLE], (280,), LeftOut.IN_PART, id="a package's half"
        ),
        pytest.param(
            [PORTAL, PORTAL_2, replace(BUNDLE, price=5099)], (), LeftOut.UNMATCHED, id="a cent off"
        ),
        pytest.param(
            [PORTAL, PORTAL_2, replace(BUNDLE, ends="2026-12-28 12:00:00")],
            (),
            LeftOut.ENDED,
            id="the bundle's discount is over",
        ),
        pytest.param(
            [PORTAL, replace(PORTAL_2, ends="2026-12-27 10:00:01"), BUNDLE],
            (),
            LeftOut.ENDED,
            id="a package's discount is over",
        ),
    ],
)
def test_a_bundle_that_cant_be_judged_is_left_out(
    tmp_path: Path, sold: list[Sold], owned: tuple[int, ...], reason: LeftOut
) -> None:
    """It is counted under the first reason that applies, never shown with a wrong price."""
    found = _found(tmp_path, _rows(sold, owned=owned))

    assert (found.bundles, found.left_out) == ((), {reason: 1})


@pytest.mark.parametrize(
    ("bundle", "owned"),
    [
        pytest.param(replace(BUNDLE, pages=(70,)), (), id="on another app's page alone"),
        pytest.param(replace(BUNDLE, country="US"), (), id="sold only abroad"),
        pytest.param(
            replace(BUNDLE, offer={"unavailable_for_country_restriction": 1}),
            (),
            id="refused at home",
        ),
        pytest.param(
            replace(BUNDLE, apps=(70,), pages=(400, 620)), (), id="without an app cared about"
        ),
        pytest.param(BUNDLE, (400, 620), id="of apps the account has"),
    ],
)
def test_only_bundles_on_a_cared_about_page_are_looked_at(
    tmp_path: Path, bundle: Sold, owned: tuple[int, ...]
) -> None:
    """A bundle Steam ended lives on in older answers, but not on its apps' pages."""
    found = _found(tmp_path, _rows([PORTAL, PORTAL_2, bundle], owned=owned))

    assert (found.bundles, found.left_out) == ((), {})


def test_a_bundle_holds_what_the_home_store_says(tmp_path: Path) -> None:
    """The same bundle can hold other apps in another country."""
    rows = _rows([PORTAL, PORTAL_2, replace(BUNDLE, apps=(400,), pages=(400, 620), price=2549)])
    rows["offer_app"].append({"kind": "bundle", "id": 234, "country": "US", "appid": 620})

    assert [app.cost.appid for app in _only(_found(tmp_path, rows)).wanted] == [400]


OVER: Final = "2026-12-28 11:00:00"
"""When a sale ended, after every fetch and before :data:`NOW`."""


@pytest.mark.parametrize(
    "more",
    [
        pytest.param([replace(PORTAL, price=999, country="US")], id="a price abroad"),
        pytest.param([replace(BUNDLE, country="US", ends=OVER)], id="a sale over abroad"),
        pytest.param([Sold(234, (70,), 9999, ends=OVER)], id="a package with the bundle's id"),
    ],
)
def test_only_what_the_home_store_says_of_an_offer_counts(
    tmp_path: Path, more: list[Sold]
) -> None:
    """Another country, or the other kind of offer, can give the same id a price and a sale."""
    rows = _rows(PORTAL_BUNDLE)
    known = {(row["kind"], row["id"]) for row in rows["offer"]}
    added = _rows(more, wished=())
    offers = [row for row in added["offer"] if (row["kind"], row["id"]) not in known]
    said = {"offer_price": added["offer_price"], "offer_discount": added["offer_discount"]}

    bundle = _only(_found(tmp_path, _together(rows, {"offer": offers, **said})))

    assert (bundle.pay, bundle.separately, bundle.ends) == (5098, 6798, None)


def test_a_discount_can_leave_its_end_out(tmp_path: Path) -> None:
    """Steam doesn't always say when one ends: the bundle then shows without a day."""
    rows = _rows([PORTAL, PORTAL_2, replace(BUNDLE, ends=OVER)])
    rows["offer_discount"][0]["discount_end_date"] = None

    assert _only(_found(tmp_path, rows)).ends is None


def test_a_wishlist_never_fetched_is_refused(tmp_path: Path) -> None:
    """An empty page would say that no bundle is worth a look; a custom list needs no wishlist."""
    rows = _rows(PORTAL_BUNDLE, wished=())
    rows["loaded_answer"] = [row for row in rows["loaded_answer"] if row["kind"] != "wishlist"]
    listed: Sample = {
        **rows,
        "custom_list": [{"name": "Co-op"}],
        "custom_list_app": [{"custom_list": "Co-op", "appid": appid} for appid in (400, 620)],
    }

    with _opened(tmp_path, listed) as connection:
        with pytest.raises(
            UserDataError, match=r"^no sync has fetched the wishlist yet$"
        ) as asked:
            find_bundles(connection, ASK, CHOICES, home_country="BR", now=NOW)
        found = find_bundles(
            connection, replace(ASK, apps="list:Co-op"), CHOICES, home_country="BR", now=NOW
        )

    assert asked.value.advice == "run steam-manager sync wishlist"
    assert _only(found).pay == 5098


STEAM_KEY: Final = '["Steam"]'
"""The DRMs of a copy that activates on Steam."""


@pytest.mark.parametrize(
    ("ticked", "separately"),
    [
        ((), Separately(3399)),
        (("Fanatical",), Separately(2750, "Fanatical", "https://itad.link/1")),
        (("GreenManGaming",), Separately(3399)),
        (("Fanatical", "GreenManGaming"), Separately(2750, "Fanatical", "https://itad.link/1")),
        (("Fanatical", "Gamesplanet"), Separately(2750, "Fanatical", "https://itad.link/1")),
    ],
)
def test_a_ticked_shops_cheaper_copy_counts(
    tmp_path: Path, ticked: tuple[str, ...], separately: Separately
) -> None:
    """Only a copy for Steam counts, as a bundle's do; a tie goes to Steam, or the first listed."""
    deals = _deals(
        620,
        [
            ("Steam", None, 3399),
            ("Fanatical", STEAM_KEY, 2750),
            ("Fanatical", STEAM_KEY, 2800),
            ("GreenManGaming", STEAM_KEY, 3399),
            ("Fanatical", '["GOG"]', 100),
            ("GreenManGaming", None, 100),
            ("Gamesplanet", STEAM_KEY, 2750),
        ],
    )
    ask = replace(ASK, shops=frozenset(ticked))

    bundle = _only(_found(tmp_path, _together(_rows(PORTAL_BUNDLE), deals), ask))

    assert [app.separately for app in bundle.wanted] == [Separately(3399), separately]
    assert bundle.separately == 3399 + separately.price


@pytest.mark.parametrize(
    ("copies", "separately", "ways"),
    [
        ((1500, 1500), 2000, {Separately(2000, package="Portal Complete")}),
        ((900, 900), 1800, {Separately(900, "Fanatical", "https://itad.link/0")}),
        ((900,), 2000, {Separately(2000, package="Portal Complete")}),
    ],
)
def test_a_package_that_serves_two_is_compared_with_two_copies(
    tmp_path: Path, copies: tuple[int, ...], separately: int, ways: set[Separately]
) -> None:
    """Ticking a shop never makes the apps dearer: one package can cost less than two copies."""
    both = Sold(9, (400, 620), 2000, offer={"name": "Portal Complete"})
    bundle = replace(BUNDLE, price=1700, priced={"bundle_discount_pct": 75})
    deals = [
        _deals(appid, [("Fanatical", STEAM_KEY, price)])
        for appid, price in zip((400, 620), copies, strict=False)
    ]
    rows = _together(_rows([PORTAL, PORTAL_2, both, bundle]), *deals)

    found = _only(_found(tmp_path, rows, replace(ASK, shops=frozenset({"Fanatical"}))))

    assert (found.separately, {app.separately for app in found.wanted}) == (separately, ways)


@pytest.mark.parametrize(
    ("alone", "copies", "separately", "ways"),
    [
        pytest.param((3399, 1500), {}, 2000, [None, None], id="for less"),
        pytest.param((2000, 3399), {}, 2000, [None, None], id="for as much as one alone"),
        pytest.param((3399, 1500), {400: 1900}, 2000, [None, None], id="than with a dear copy"),
        pytest.param((3399, 1500), {400: 400}, 1900, [400, 1500], id="but not than with a cheap"),
        pytest.param((3399, 1500), {620: 100}, 2000, [None, None], id="with a copy in vain"),
        pytest.param((3399, 1500), {400: 400, 620: 100}, 500, [400, 100], id="but not than two"),
    ],
)
def test_a_package_bought_for_one_app_brings_the_others_it_holds(
    tmp_path: Path,
    alone: tuple[int, int],
    copies: dict[int, int],
    separately: int,
    ways: list[int | None],
) -> None:
    """An app that costs less alone isn't bought again beside the package another one needs."""
    sold = [
        replace(PORTAL, price=alone[0]),
        replace(PORTAL_2, price=alone[1]),
        Sold(9999, (400, 620), 2000, offer={"name": "Portal Complete"}),
        replace(
            BUNDLE,
            price=sum(discounted(price, 92, 1) for price in alone),
            priced={"bundle_discount_pct": 92},
        ),
    ]
    deals = [_deals(appid, [("Fanatical", STEAM_KEY, price)]) for appid, price in copies.items()]
    ask = replace(ASK, shops=frozenset({"Fanatical"}))

    found = _only(_found(tmp_path, _together(_rows(sold), *deals), ask))

    assert found.separately == separately
    assert [
        None if app.separately.package == "Portal Complete" else app.separately.price
        for app in found.wanted
    ] == ways


def test_a_package_bought_for_the_rest_anyway_is_no_saving(tmp_path: Path) -> None:
    """One app of it comes with a dearer package too, which a copy of its other app replaces."""
    sold = [
        Sold(1, (70,), 3399),
        PORTAL,
        PORTAL_2,
        Sold(9998, (70, 620), 1500),
        Sold(9999, (400, 620), 2000),
        replace(BUNDLE, apps=(70, 400, 620), price=3 * 272, priced={"bundle_discount_pct": 92}),
    ]
    deals = _deals(400, [("Fanatical", STEAM_KEY, 600)])
    rows = _together(_rows(sold, wished=(70, 400, 620)), deals)

    found = _only(_found(tmp_path, rows, replace(ASK, shops=frozenset({"Fanatical"}))))

    assert found.separately == 600 + 1500


@pytest.mark.parametrize("url", ["javascript:alert(1)", "http://itad.link/1", ""])
def test_only_a_secure_link_is_kept(tmp_path: Path, url: str) -> None:
    """IsThereAnyDeal's link goes on a page: anything but https is left out, not the price."""
    deals = _deals(620, [("Fanatical", STEAM_KEY, 2750)])
    prices: Sample = {"itad_shop_price": [{**deals["itad_shop_price"][0], "url": url}]}
    rows = _together(_rows(PORTAL_BUNDLE), {**deals, **prices})

    bundle = _only(_found(tmp_path, rows, replace(ASK, shops=frozenset({"Fanatical"}))))

    assert bundle.wanted[1].separately == Separately(2750, "Fanatical")


LOW: Final[Mapping[str, object]] = {
    "itad_low_price_amount_int": 369,
    "itad_low_at": "2019-06-25T19:04:12+02:00",
    "itad_low_1y_amount_int": 739,
}
"""What *Portal 2* cost before, in IsThereAnyDeal's columns."""


@pytest.mark.parametrize(
    ("deals", "unit", "past"),
    [
        pytest.param(_deals(620, before=LOW), 1, Past(369, "2019-06", 739), id="known"),
        pytest.param(
            _deals(620, before={**LOW, "itad_low_1y_amount_int": None}),
            1,
            Past(369, "2019-06", None),
            id="not sold in a year",
        ),
        pytest.param(_deals(620), 1, None, id="without a low"),
        pytest.param(
            _deals(620, before={**LOW, "itad_low_at": None}), 1, None, id="without the low's date"
        ),
        pytest.param(_deals(400, before=LOW), 1, None, id="another app's"),
        pytest.param(_deals(620, country="US", before=LOW), 1, None, id="asked abroad"),
        pytest.param(_deals(620, before=LOW), None, None, id="without a unit"),
    ],
)
def test_past_prices_stand_beside_an_app_sold_alone(
    tmp_path: Path, deals: Sample, unit: int | None, past: Past | None
) -> None:
    """They are IsThereAnyDeal's, of a single copy at any shop, whichever are ticked."""
    found = _found(
        tmp_path, _together(_rows(PORTAL_BUNDLE), deals), choices=replace(CHOICES, unit=unit)
    )

    assert _only(found).wanted[1].past == past


def test_an_app_sold_only_with_others_has_no_past_price(tmp_path: Path) -> None:
    """The price beside it is the package's, which a single copy's isn't to be compared with."""
    bundle = Sold(5, (280, 360), 3059, kind="bundle", priced={"bundle_discount_pct": 10})
    rows = _together(_rows([PACK, bundle], wished=(280, 360)), _deals(280, before=LOW))

    assert [app.past for app in _only(_found(tmp_path, rows)).wanted] == [None, None]


def test_itads_whole_units_become_hundredths(tmp_path: Path) -> None:
    """In yen, IsThereAnyDeal's 700 is Steam's 70000, and so are its past prices."""
    yen = [Sold(1, (400,), 198000), Sold(2, (620,), 99800), replace(BUNDLE, price=223300)]
    deals = _deals(620, [("Fanatical", STEAM_KEY, 900)], before=LOW)
    ask = replace(ASK, shops=frozenset({"Fanatical"}))

    found = _found(tmp_path, _together(_rows(yen), deals), ask, replace(CHOICES, unit=100))

    portal_2 = _only(found).wanted[1]
    assert portal_2.separately == Separately(90000, "Fanatical", "https://itad.link/0")
    assert portal_2.past == Past(36900, "2019-06", 73900)


def test_the_days_of_the_prices_shown_are_told(tmp_path: Path) -> None:
    """The oldest and the newest of each source, of the bundles shown alone."""
    sold = [
        replace(PORTAL, priced={"fetched_at": "2026-12-25T00:00:00+00:00"}),
        PORTAL_2,
        replace(COMPLETE, priced={"fetched_at": "2026-12-20T23:59:59+00:00"}),
        replace(BUNDLE, priced={**BUNDLE.priced, "fetched_at": "2026-12-26T00:00:00+00:00"}),
        Sold(1, (70,), 100, priced={"fetched_at": "2026-12-01T00:00:00+00:00"}),
        Sold(2, (70,), 100, "bundle", priced={"fetched_at": "2026-12-02T00:00:00+00:00"}),
    ]
    deals = [
        _deals(appid, fetched_at=f"2026-12-{day}T10:00:00+00:00", before=LOW)
        for appid, day in ((400, 25), (620, 22), (70, 11))
    ]
    entry: Sample = {
        "loaded_answer": [
            {
                **_deals(620, fetched_at="2026-12-03T10:00:00+00:00")["loaded_answer"][0],
                "source": "steam",
                "kind": str(Kind.STORE_ITEM),
            }
        ]
    }
    rows = _together(_rows(sold, wished=(70, 400, 620)), *deals, entry)

    found = _found(tmp_path, rows)

    assert [bundle.bundleid for bundle in found.bundles] == [234]
    assert found.steam_days == ("2026-12-20", "2026-12-27")
    assert found.itad_days == ("2026-12-22", "2026-12-25")


def test_without_a_bundle_no_day_is_told(tmp_path: Path) -> None:
    """There is no price to date."""
    found = _found(tmp_path, _together(_rows([PORTAL, PORTAL_2]), _deals(620, before=LOW)))

    assert (found.steam_days, found.itad_days) == (None, None)


def _entries(*games: int) -> Sample:
    r"""
    Mark the full entry of some games as read from the home store, which lists all of their DLC.

    :param \*games: The games.
    :return: The rows.
    """
    return {
        "loaded_answer": [
            {
                "source": "steam",
                "kind": str(Kind.STORE_ITEM),
                "key": str(appid),
                "country": "BR",
                "fetched_at": FETCHED,
                "describes": 1,
            }
            for appid in games
        ]
    }


@pytest.mark.parametrize(
    ("asked", "change", "unasked"),
    [
        pytest.param((), {}, 2, id="none"),
        pytest.param((620,), {}, 1, id="one"),
        pytest.param((400, 620), {"country": "US"}, 2, id="abroad alone"),
        pytest.param((400, 620), {"kind": str(Kind.STORE_ITEM_LIGHT)}, 2, id="in short alone"),
        pytest.param((400, 620), {"describes": 0}, 0, id="though the store knows neither"),
        pytest.param((400, 620), {"source": "kaggle"}, 0, id="by the imported catalog"),
    ],
)
def test_the_apps_the_home_store_was_never_asked_about_are_counted(
    tmp_path: Path, asked: tuple[int, ...], change: dict[str, object], unasked: int
) -> None:
    """Bundles of theirs can be missing; what the account has costs it nothing either way."""
    marks: Sample = {
        "loaded_answer": [{**row, **change} for row in _entries(*asked)["loaded_answer"]]
    }
    rows = _rows(PORTAL_BUNDLE, wished=(70, 400, 620), owned=(70,))

    assert _found(tmp_path, _together(rows, marks)).unasked == unasked


def test_missing_dlc_is_that_of_the_games_cared_about(tmp_path: Path) -> None:
    """Each once, the dearest first: none unsold, free, in the bundle or of an owned game."""
    sold = [
        PORTAL,
        PORTAL_2,
        Sold(70, (70,), 1000),
        *(
            Sold(appid, (appid,), price)
            for appid, price in ((1001, 1099), (1002, 2000), (1003, 500), (1004, 300), (1006, 0))
        ),
        replace(BUNDLE, apps=(70, 400, 620, 1003), price=5098 + 750 + 375),
    ]
    dlc = {400: [1001, 1005], 620: [1001, 1002, 1003, 1006], 70: [1004]}

    bundle = _only(_found(tmp_path, _rows(sold, owned=(70,), dlc=dlc)))

    assert [(cost.appid, cost.price) for cost in bundle.dlc] == [(1002, 2000), (1001, 1099)]


def test_an_app_that_isnt_a_game_lacks_no_dlc(tmp_path: Path) -> None:
    """As in the reports, what the store lists for software isn't content to play."""
    rows = _rows([*PORTAL_BUNDLE, Sold(1001, (1001,), 1099)], dlc={620: [1001]})
    for app in rows["app"]:
        app["type"] = {400: 0, 620: 6, 1001: 4}[int(str(app["appid"]))]

    assert _only(_found(tmp_path, rows)).dlc == ()


@pytest.mark.parametrize(
    ("described", "kinds", "at_least"),
    [
        ((400, 620), (0, 0), False),
        ((400,), (0, 0), True),
        ((400,), (0, 6), False),
        ((400,), (0, None), True),
    ],
)
def test_missing_dlc_is_at_least_that_without_a_full_entry(
    tmp_path: Path, described: tuple[int, ...], kinds: tuple[int | None, ...], *, at_least: bool
) -> None:
    """A game the home store hasn't described in full can have DLC that no answer lists."""
    rows = _rows(PORTAL_BUNDLE)
    for app in rows["app"]:
        app["type"] = dict(zip((400, 620), kinds, strict=True))[int(str(app["appid"]))]

    bundle = _only(_found(tmp_path, _together(rows, _entries(*described))))

    assert (bundle.dlc, bundle.dlc_at_least) == ((), at_least)


@pytest.mark.parametrize(
    ("ask", "ids"),
    [
        (replace(ASK, pay=Decimal(5435)), [234]),
        (replace(ASK, pay=Decimal(5434)), []),
        (replace(ASK, dlc=Decimal(1099)), [234]),
        (replace(ASK, dlc=Decimal(1098)), []),
        (replace(ASK, name="PORTAL b"), [234]),
        (replace(ASK, name="portal 2"), [234]),
        (replace(ASK, name="half"), []),
        (replace(ASK, name="final hours"), []),
    ],
)
def test_a_limit_leaves_out_what_is_over_it(
    tmp_path: Path, ask: BundleAsk, ids: list[int]
) -> None:
    """A name is looked for in the bundle's and in those of the apps cared about, in any case."""
    bundle = replace(BUNDLE, apps=(400, 620, 104600), price=5435)
    sold = [PORTAL, PORTAL_2, FINAL_HOURS, Sold(1001, (1001,), 1099), bundle]

    found = _found(tmp_path, _rows(sold, dlc={620: [1001]}), ask)

    assert ([bundle.bundleid for bundle in found.bundles], found.total) == (ids, len(ids))
    assert found.left_out == {}


A: Final = 1
"""An app sold alone at 20.00."""
B: Final = 2
"""Another, at 80.00."""
PERCENT: Final = {("A", 10): 50, ("A", 9): 55, ("B", 8): 90, ("AB", 10): 90, ("AB", 9): 91}
"""The discount that makes a bundle of them cost that much."""


@pytest.mark.parametrize(
    ("bundles", "kept"),
    [
        ([(10, "A", 0), (9, "A", 0)], [2]),
        ([(10, "A", 0), (10, "AB", 0)], [2]),
        ([(10, "A", 0), (10, "A", 0)], [1]),
        ([(10, "AB", 0), (9, "A", 0)], [1, 2]),
        ([(10, "AB", 0), (9, "A", 0), (8, "B", 0)], [1, 2, 3]),
        ([(10, "A", 0), (9, "AB", 5)], [1, 2]),
        ([(10, "A", 0), (9, "AB", 0), (9, "A", 0)], [2]),
        ([(10, "A", 0), (9, "AB", 5), (9, "A", 0)], [2, 3]),
    ],
)
def test_a_bundle_another_beats_is_hidden(
    tmp_path: Path, bundles: list[tuple[int, str, int]], kept: list[int]
) -> None:
    """Another holds its apps for less, or more apps for the same, and leaves no dearer DLC."""
    sold = [Sold(A, (A,), 2000), Sold(B, (B,), 8000), Sold(3, (3,), 500)]
    for bundleid, (price, apps, _) in enumerate(bundles, start=1):
        held = tuple({"A": A, "B": B}[name] for name in apps)
        priced = {"bundle_discount_pct": PERCENT[apps, price]}
        sold.append(Sold(bundleid, held, price * 100, "bundle", priced=priced))
    dlc = {B: [3]} if any(missing for *_, missing in bundles) else {}
    with _opened(tmp_path, _rows(sold, wished=(A, B), dlc=dlc)) as connection:
        found, whole = (
            find_bundles(connection, ask, CHOICES, home_country="BR", now=NOW)
            for ask in (ASK, replace(ASK, beaten=True))
        )

    assert sorted(bundle.bundleid for bundle in found.bundles) == kept
    assert found.total == len(kept)
    assert {bundle.bundleid for bundle in whole.bundles} == set(range(1, len(bundles) + 1))


def test_only_bundles_within_the_limits_beat_others(tmp_path: Path) -> None:
    """A limit that hides the better bundle doesn't leave the other hidden too."""
    better = replace(
        BUNDLE, id=235, price=1700, offer={"name": "Better"}, priced={"bundle_discount_pct": 75}
    )

    found = _found(tmp_path, _rows([*PORTAL_BUNDLE, better]), replace(ASK, name="portal bundle"))

    assert [bundle.bundleid for bundle in found.bundles] == [234]


ORDERED: Final = {
    BundleSort.NAME: ([3, 1, 2], [1, 3, 2]),
    BundleSort.PAY: ([2, 1, 3], [1, 3, 2]),
    BundleSort.SEPARATELY: ([1, 2, 3], [3, 2, 1]),
    BundleSort.SAVED: ([1, 2, 3], [3, 2, 1]),
    BundleSort.DLC: ([1, 3, 2], [2, 1, 3]),
    BundleSort.OTHER: ([3, 2, 1], [1, 2, 3]),
    BundleSort.HAVE: ([1, 2, 3], [3, 1, 2]),
    BundleSort.ENDS: ([3, 2, 1], [2, 3, 1]),
}
"""Three bundles by each column, ascending, then descending."""


def _three() -> Sample:
    """
    Sell three bundles that no other beats, two of which cost the same.

    :return: The rows.
    """
    sold = [
        *(
            Sold(appid, (appid,), price)
            for appid, price in (
                (11, 1800),
                (12, 2500),
                (13, 4000),
                (20, 2500),
                (21, 500),
                (22, 100),
                (23, 100),
                (30, 1000),
            )
        ),
        Sold(
            1,
            (11, 22, 23),
            1000,
            "bundle",
            offer={"name": "Beta"},
            priced={"bundle_discount_pct": 50, "fetched_at": "2026-12-20T10:00:00+00:00"},
        ),
        Sold(
            2,
            (12, 20),
            500,
            "bundle",
            ends="2027-01-04 18:00:00",
            priced={"bundle_discount_pct": 90},
        ),
        Sold(
            3,
            (13, 30),
            1250,
            "bundle",
            ends="2026-12-31 18:00:00",
            offer={"name": "alpha"},
            priced={"bundle_discount_pct": 75},
        ),
    ]
    return _rows(sold, wished=(11, 12, 13), owned=(30,), dlc={12: [21]})


@pytest.mark.parametrize("descending", [False, True])
@pytest.mark.parametrize("column", BundleSort)
def test_the_bundles_come_in_the_order_asked(
    tmp_path: Path, column: BundleSort, *, descending: bool
) -> None:
    """By any column, both ways: blanks come last either way, and of two alike the lower id."""
    found = _found(tmp_path, _three(), replace(ASK, sort=column, descending=descending))

    assert [bundle.bundleid for bundle in found.bundles] == ORDERED[column][descending]


def test_only_the_first_bundles_are_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The page says how many there are, and the days of the prices it shows."""
    monkeypatch.setattr("steam_manager.browse.bundles.MOST_BUNDLES", 2)

    found = _found(tmp_path, _three(), replace(ASK, sort=BundleSort.SAVED, descending=True))

    assert ([bundle.bundleid for bundle in found.bundles], found.total) == ([3, 2], 3)
    assert found.steam_days == ("2026-12-27", "2026-12-27")
