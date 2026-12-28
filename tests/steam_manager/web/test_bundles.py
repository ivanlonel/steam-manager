"""Tests for the Bundles page: the bundles that cost less than the apps cared about in them."""

import html
import re
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import delete, event, insert, select

from steam_manager.answers import Kind
from steam_manager.db.schema.base import SteamBase
from tests.steam_manager.web.conftest import STEAMID

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from fastapi.testclient import TestClient

    from steam_manager.web.common import WebProfile

    type Rows = Mapping[str, Sequence[Mapping[str, object]]]

BUNDLES: Final = f"/p/{STEAMID}/bundles"
"""The page."""
_REFUSAL: Final = re.compile(r'<p class="refusal">(.*?)</p>', re.DOTALL)
"""Where the page says why it finds nothing."""
_HEADING: Final = re.compile(
    r'<th scope="col"(?: aria-sort="(\w+)")?><a href="\?(.*?)">(.*?)</a></th>'
)
"""A heading: which way it sorts now, the query of its link, and its words."""


def _mark(
    kind: Kind, key: str = "1", country: str = "", *, source: str = "steam"
) -> dict[str, object]:
    """
    Mark an answer as loaded, on the day before the server's.

    :param kind: Its kind.
    :param key: What it is about.
    :param country: The store that gave it.
    :param source: Where it came from.
    :return: The row.
    """
    return {
        "source": source,
        "kind": str(kind),
        "key": key,
        "country": country,
        "fetched_at": "2026-12-12T10:00:00.000000+00:00",
        "describes": kind is Kind.STORE_ITEM,
    }


WISHED: Final[Rows] = {
    "wishlist_item": [{"appid": 400, "position": 1}, {"appid": 620, "position": 2}],
    "loaded_answer": [
        _mark(Kind.WISHLIST),
        _mark(Kind.OWNED_GAMES),
        _mark(Kind.PACKAGE_INFO),
        _mark(Kind.STORE_ITEM, "400", "BR"),
    ],
}
"""Portal and Portal 2 wished, everything the page asks for fetched, and Portal without DLC."""
PAIR: Final[Rows] = {
    "wishlist_item": [{"appid": 280, "position": 3}, {"appid": 360, "position": 4}],
    "offer": [{"kind": "bundle", "id": 900}],
    "offer_app": [
        {"kind": "bundle", "id": 900, "country": "BR", "appid": 280},
        {"kind": "bundle", "id": 900, "country": "BR", "appid": 360},
    ],
    "app_offer": [{"kind": "bundle", "id": 900, "appid": 280, "is_best": False}],
    "offer_price": [
        {
            "kind": "bundle",
            "id": 900,
            "country": "BR",
            "final_price_in_cents": 3059,
            "bundle_discount_pct": 10,
            "fetched_at": "2026-12-01T12:00:00.000000+00:00",
        }
    ],
}
"""A bundle without a name, of two more wished apps that one package sells together."""
LEVELS: Final[Rows] = {
    "app": [{"appid": 1001, "name": "Extra levels", "type": 4}],
    "app_dlc": [{"appid": 620, "dlc_appid": 1001, "position": 1}],
    "offer": [{"kind": "package", "id": 9001}],
    "app_offer": [{"kind": "package", "id": 9001, "appid": 1001, "is_best": True}],
    "offer_price": [
        {"kind": "package", "id": 9001, "country": "BR", "final_price_in_cents": 1099}
    ],
}
"""Playable DLC of Portal 2."""


def _load(profile: WebProfile, rows: Rows) -> None:
    """
    Fill tables of the profile's database, as a sync's load would.

    :param profile: The profile.
    :param rows: Their rows, by table, in an order the foreign keys allow.
    """
    with profile.writer.begin() as connection:
        for table, values in rows.items():
            for row in values:
                connection.execute(insert(SteamBase.metadata.tables[table]).values(row))


def _run(profile: WebProfile, *statements: str) -> None:
    r"""
    Change the profile's database.

    :param profile: The profile.
    :param \*statements: The SQL.
    """
    with profile.writer.begin() as connection:
        for statement in statements:
            connection.exec_driver_sql(statement)


def _deals(
    appid: int,
    shops: Mapping[str, tuple[int, str]] | None = None,
    *,
    regular: int = 3399,
    past: Mapping[str, object] | None = None,
) -> Rows:
    """
    Give what IsThereAnyDeal says of an app.

    :param appid: The app.
    :param shops: Its price at each shop but Steam, and where that shop sells it.
    :param regular: Its price at Steam, in IsThereAnyDeal's units.
    :param past: What it cost before.
    :return: The rows.
    """
    told = {"appid": appid, "country": "BR", "itad_game_id": f"game-{appid}", **(past or {})}
    sold = {"Steam": (regular, "https://itad.link/0"), **(shops or {})}
    return {
        "itad_app": [told],
        "itad_shop_price": [
            {
                "appid": appid,
                "position": position,
                "shop": shop,
                "drm": '["Steam"]',
                "price_amount_int": price,
                "regular_amount_int": regular,
                "cut": 0,
                "url": url,
            }
            for position, (shop, (price, url)) in enumerate(sold.items())
        ],
        "loaded_answer": [_mark(Kind.ITAD_APP, str(appid), "BR", source="itad")],
    }


def _words(page: str) -> str:
    """
    Read what a page says, without its markup and with single spaces.

    :param page: The page's HTML.
    :return: Its words, from the heading on.
    """
    return " ".join(html.unescape(re.sub(r"<[^>]*>", "", page.partition("<h1>")[2])).split())


@pytest.fixture(name="wished")
def wished_fixture(profile: WebProfile) -> WebProfile:
    """
    Put Portal and Portal 2 on the wishlist of the profile served.

    :param profile: The profile.
    :return: The profile.
    """
    _load(profile, WISHED)
    return profile


@pytest.mark.usefixtures("wished")
def test_the_page_shows_a_bundle(client: TestClient) -> None:
    """Its prices, then each app cared about with its price in the bundle and without it."""
    answer = client.get(BUNDLES)

    assert answer.status_code == 200
    assert answer.headers["cache-control"] == "no-store"
    assert '<a href="https://store.steampowered.com/bundle/234/">Portal Bundle</a>' in answer.text
    assert f'<a href="/p/{STEAMID}/app/620">Portal 2</a>: 25.49' in answer.text
    assert f'<a href="/p/{STEAMID}/bundles" aria-current="page">Bundles</a>' in answer.text
    assert " data-fresh>" in answer.text  # so forms.js loads it again when Back brings it
    assert ' src="/static/forms.js"></script>' in answer.text
    words = _words(answer.text)
    assert "1 bundle. Steam's prices are of 2026-11-28." in words
    assert (
        "Portal Bundle 50.98 67.98 17.00 25%"
        " Portal: 25.49, or 33.99 at Steam Portal 2: 25.49, or 33.99 at Steam 0.00 0 0"
    ) in words


@pytest.mark.parametrize(
    ("low", "year", "said"),
    [
        (2600, 2600, "below its historical low, 26.00"),
        (2549, 2549, "historical low 25.49, in 2019-06"),
        (369, 2498, "24.98 in the last year"),
        (369, 2499, "historical low 3.69, in 2019-06"),
        (369, None, "historical low 3.69, in 2019-06"),
    ],
)
def test_a_past_price_is_told_in_words(
    client: TestClient, wished: WebProfile, low: int, year: int | None, said: str
) -> None:
    """Below the low; else the last year's, when at least 2% lower; else the low and its month."""
    past = {
        "itad_low_price_amount_int": low,
        "itad_low_at": "2019-06-25T17:00:00+00:00",
        "itad_low_1y_amount_int": year,
    }
    _load(wished, _deals(620, past=past))

    words = _words(client.get(BUNDLES).text)

    assert f"Portal 2: 25.49, or 33.99 at Steam; {said} 0.00" in words
    assert "prices are of 2026-11-28, IsThereAnyDeal's of 2026-12-12." in words


def test_another_shops_price_names_and_links_it(client: TestClient, wished: WebProfile) -> None:
    """The shop is named, and linked only when its link is a web page's."""
    shops = {
        "Fanatical": (3000, "https://itad.link/1"),
        "GreenManGaming": (2900, "javascript:x()"),
    }
    _load(wished, _deals(620, shops))

    one = client.get(BUNDLES, params={"shop": "Fanatical"}).text
    both = client.get(BUNDLES, params={"shop": ["Fanatical", "GreenManGaming"]}).text

    assert ': 25.49, or 30.00 at <a href="https://itad.link/1">Fanatical</a></li>' in one
    assert ": 25.49, or 29.00 at GreenManGaming</li>" in both
    assert "javascript:" not in both


def test_a_row_ends_with_what_the_account_has_and_the_sales_day(
    client: TestClient, wished: WebProfile
) -> None:
    """How many of the bundle's apps it has, then the day in UTC when the sale ends."""
    _run(
        wished,
        "INSERT INTO owned_game (appid) VALUES (400)",
        "INSERT INTO offer_discount (kind, id, country, position, discount_end_date)"
        " VALUES ('bundle', 234, 'BR', 0, '2027-01-04 18:00:00')",
    )

    words = _words(client.get(BUNDLES).text)

    assert (
        "Portal Bundle 25.49 33.99 8.50 25% Portal 2: 25.49, or 33.99 at Steam 0.00 0 1 2027-01-04"
    ) in words


def test_what_is_sold_together_is_named(client: TestClient, wished: WebProfile) -> None:
    """The apps that come only with others, the package that sells them, and what has no name."""
    _load(wished, PAIR)
    _run(wished, "UPDATE app SET name = NULL WHERE appid = 360")

    words = _words(client.get(BUNDLES, params={"name": "half-life: source"}).text)

    assert "Steam's prices are of 2026-11-28 to 2026-12-01." in words
    assert (
        "bundle 900 30.59 33.99 3.40 10%"
        " Half-Life: Source: 30.59 with app 360, or 33.99 at Steam in Half-Life 1: Source"
        " app 360: 30.59 with Half-Life: Source, or 33.99 at Steam in Half-Life 1: Source"
    ) in words


def test_missing_dlc_and_other_apps_open_into_lists(
    client: TestClient, wished: WebProfile
) -> None:
    """The amount and the count open into what each costs; no full entry makes it at least that."""
    _load(wished, LEVELS)
    _run(
        wished,
        "DELETE FROM loaded_answer WHERE kind = 'store_item'",
        "DELETE FROM wishlist_item WHERE appid = 400",
        "UPDATE offer_price SET final_price_in_cents = 400 WHERE kind = 'package' AND id = 515",
        "UPDATE offer_price SET final_price_in_cents = 2849 WHERE kind = 'bundle' AND id = 234",
    )

    page = client.get(BUNDLES).text

    assert "Portal Bundle 28.49 33.99 5.50 16% Portal 2: 25.49, or 33.99 at Steam" in _words(page)
    assert "<summary>at least 10.99</summary>" in page
    assert f'<li><a href="/p/{STEAMID}/app/1001">Extra levels</a>: 10.99</li>' in page
    assert "<summary>1</summary>" in page
    assert f'<li><a href="/p/{STEAMID}/app/400">Portal</a>: 3.00</li>' in page


def _shops_and_category(profile: WebProfile) -> None:
    """
    Sell Portal at two other shops, and put Portal 2 in a wishlist category.

    :param profile: The profile.
    """
    shops = {
        "Fanatical": (3000, "https://itad.link/1"),
        "GreenManGaming": (3000, "https://itad.link/2"),
    }
    _load(
        profile,
        {
            **_deals(400, shops),
            "wishlist_category": [{"categoryid": 1, "name": "Later"}],
            "wishlist_item_category": [{"appid": 620, "categoryid": 1}],
        },
    )


def test_the_form_keeps_what_the_address_asks(client: TestClient, wished: WebProfile) -> None:
    """A bookmark shows the search it was made of, its order included."""
    _shops_and_category(wished)
    asked = {
        "apps": "category:1",
        "shop": "Fanatical",
        "pay": "60",
        "dlc": "50.5",
        "name": 'a "b"',
        "beaten": "1",
        "sort": "ends",
    }

    page = client.get(BUNDLES, params=asked).text

    assert '<option value="wishlist">Wishlist (2)</option>' in page
    assert '<option value="category:1" selected>Wishlist category: Later (1)</option>' in page
    # Chrome's Back would restore what was chosen since, over the bundles of the search before.
    assert '<form method="get" autocomplete="off">' in page
    assert "<summary>Separately at Steam, Fanatical</summary>" in page
    assert '<input type="checkbox" name="shop" value="any">' in page
    assert '<input type="checkbox" name="shop" value="Fanatical" checked>' in page
    assert '<input type="checkbox" name="shop" value="GreenManGaming">' in page
    assert 'name="pay" min="0" step="any" value="60">' in page
    assert 'name="dlc" min="0" step="any" value="50.5">' in page
    assert 'name="name" value="a &#34;b&#34;"' in page
    assert '<input type="checkbox" name="beaten" value="1" checked>' in page
    assert '<input type="hidden" name="sort" value="ends">' in page


def test_any_shop_stands_for_them_all(client: TestClient, wished: WebProfile) -> None:
    """Its box is the one ticked, and the summary says so."""
    _shops_and_category(wished)

    page = client.get(BUNDLES, params={"shop": "any"}).text

    assert "<summary>Separately at Steam, any shop</summary>" in page
    assert '<input type="checkbox" name="shop" value="any" checked>' in page
    assert '<input type="checkbox" name="shop" value="Fanatical">' in page
    assert ': 25.49, or 30.00 at <a href="https://itad.link/1">Fanatical</a>' in page


def test_a_heading_links_to_its_order(client: TestClient, wished: WebProfile) -> None:
    """The rest of the address stays, and the heading that sorts turns its order round."""
    _shops_and_category(wished)
    kept = "shop=Fanatical&shop=GreenManGaming&name=portal"

    by_pay = client.get(f"{BUNDLES}?sort=pay&{kept}").text
    first = client.get(BUNDLES).text

    assert [
        (words, sorting, html.unescape(query))
        for sorting, query, words in _HEADING.findall(by_pay)
    ] == [
        ("Bundle", "", f"{kept}&sort=name"),
        ("You pay", "ascending", f"{kept}&sort=-pay"),
        ("Separately", "", f"{kept}&sort=separately"),
        ("Saved", "", f"{kept}&sort=-saved"),
        ("Missing DLC", "", f"{kept}&sort=dlc"),
        ("Other new apps", "", f"{kept}&sort=other"),
        ("You have", "", f"{kept}&sort=have"),
        ("Sale ends", "", f"{kept}&sort=ends"),
    ]
    assert '<th scope="col">Apps you care about</th>' in by_pay
    assert ("descending", "sort=saved", "Saved") in _HEADING.findall(first)


@pytest.mark.usefixtures("wished")
def test_a_refused_value_is_told_under_the_form(client: TestClient) -> None:
    """The page says what it can't do, shows no bundle, and still offers its menus."""
    answer = client.get(BUNDLES, params={"apps": "category:9"})

    assert answer.status_code == 400
    refusal = _REFUSAL.search(answer.text)
    assert refusal is not None
    assert html.unescape(refusal[1]) == "Apps you care about has no choice 'category:9'"
    assert "<table>" not in answer.text
    assert '<option value="wishlist">Wishlist (2)</option>' in answer.text
    assert "Sync the wishlist" not in answer.text


def test_a_page_without_a_wishlist_says_to_sync(client: TestClient) -> None:
    """Before any sync has fetched it, there is nothing to look for."""
    answer = client.get(BUNDLES)

    assert answer.status_code == 400
    words = _words(answer.text)
    assert "no sync has fetched the wishlist yet" in words
    assert "Sync the wishlist first." in words
    assert f'<a href="/p/{STEAMID}/sync">Sync the wishlist</a>' in answer.text


@pytest.mark.parametrize(
    ("missing", "told"),
    [
        (("owned_games", "package_info"), "the library or the licenses yet: what only they"),
        (("owned_games",), "the library yet: what only it"),
        (("package_info",), "the licenses yet: what only they"),
    ],
)
def test_a_new_profile_is_told_what_counts_as_new(
    client: TestClient, wished: WebProfile, missing: tuple[str, ...], told: str
) -> None:
    """Without the library or the licenses' packages, the page can't tell what the account has."""
    answers = SteamBase.metadata.tables["loaded_answer"]
    with wished.writer.begin() as connection:
        connection.execute(delete(answers).where(answers.c.kind.in_(missing)))

    answer = client.get(BUNDLES)

    assert answer.status_code == 200
    words = _words(answer.text)
    assert f"No sync has fetched {told} would tell counts as new." in words
    assert "Portal Bundle 50.98" in words


@pytest.mark.parametrize(
    ("changes", "told"),
    [
        (
            (
                (
                    "INSERT INTO offer_discount (kind, id, country, position, discount_end_date)"
                    " VALUES ('bundle', 234, 'BR', 0, '2026-12-01 18:00:00')"
                ),
            ),
            (
                "1 with a discount that has ended since. Sync catalog and apps, with Fetch fresh"
                " answers too ticked, to read the prices again."
            ),
        ),
        (
            ("DELETE FROM offer_price WHERE kind = 'package' AND id = 515",),
            "2 with a new app that has no price at home.",
        ),
        (
            (
                "INSERT INTO owned_game (appid) VALUES (400)",
                "UPDATE offer SET must_purchase_as_set = 1 WHERE kind = 'bundle'",
            ),
            "2 sold only whole, or holding a package, of which you have a part.",
        ),
        (
            ("UPDATE offer_price SET final_price_in_cents = 5000 WHERE id = 234",),
            "1 whose packages don't add up to Steam's price.",
        ),
    ],
)
def test_the_bundles_left_out_are_counted(
    client: TestClient, wished: WebProfile, changes: tuple[str, ...], told: str
) -> None:
    """Each reason is told in words; an ended sale also says to sync."""
    _run(wished, *changes)

    answer = client.get(BUNDLES)

    words = _words(answer.text)
    assert "No bundle costs less than the apps you care about in it." in words
    assert f"Left out: {told}" in words
    assert (f'<a href="/p/{STEAMID}/sync">Sync</a> ' in answer.text) == ("Sync" in told)


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param(
            (
                "DELETE FROM offer_price",
                "DELETE FROM loaded_answer WHERE kind = 'store_item'",
            ),
            id="only the wishlist fetched",
        ),
        pytest.param(
            (
                "UPDATE offer_price SET country = 'AR'",
                "UPDATE loaded_answer SET country = 'AR' WHERE kind = 'store_item'",
            ),
            id="the home country changed since",
        ),
    ],
)
def test_a_profile_without_prices_is_told_to_sync(
    client: TestClient, wished: WebProfile, changes: tuple[str, ...]
) -> None:
    """The page doesn't say that no bundle is cheaper when it has nothing to judge by."""
    _run(wished, *changes)

    answer = client.get(BUNDLES)

    assert answer.status_code == 200
    assert (
        "No sync has fetched 2 of the apps you care about from the BR store yet: their bundles"
        " may be missing here. Sync first."
        " No bundle fetched so far costs less than the apps you care about in it."
    ) in _words(answer.text)
    assert f'<a href="/p/{STEAMID}/sync">Sync</a> first.' in answer.text


def test_an_app_not_fetched_yet_is_told_beside_the_bundles(
    client: TestClient, wished: WebProfile
) -> None:
    """What the page can judge without it still shows."""
    _run(wished, "DELETE FROM loaded_answer WHERE kind = 'store_item' AND key = '400'")

    words = _words(client.get(BUNDLES).text)

    assert "No sync has fetched 1 of the apps you care about from the BR store yet:" in words
    assert "Sync first. 1 bundle. Steam's prices are of" in words


def _copy_of_the_bundle(profile: WebProfile) -> None:
    """
    Sell Portal Bundle a second time, as bundle 235: the first, whose id is lower, beats it.

    :param profile: The profile.
    """
    with profile.writer.begin() as connection:
        for name in ("offer", "app_offer", "offer_app", "offer_price"):
            table = SteamBase.metadata.tables[name]
            kept = [column for column in table.columns if column.computed is None]
            bundle = select(*kept).where(table.c.kind == "bundle", table.c.id == 234)
            rows = connection.execute(bundle).mappings().all()
            connection.execute(insert(table), [{**row, "id": 235} for row in rows])


@pytest.mark.parametrize("limit", [{"pay": "1"}, {"dlc": "10"}, {"name": "x"}])
def test_limits_that_leave_nothing_are_told(
    client: TestClient, wished: WebProfile, limit: dict[str, str]
) -> None:
    """The page says that they are why nothing shows."""
    _load(wished, LEVELS)

    words = _words(client.get(BUNDLES, params=limit).text)

    assert "No bundle within the limits costs less than the apps you care about in it." in words


def test_the_page_says_how_many_bundles_there_are(client: TestClient, wished: WebProfile) -> None:
    """It counts them, with those that another one beats when asked for."""
    _copy_of_the_bundle(wished)

    assert "Show 1 bundle. Steam's" in _words(client.get(BUNDLES).text)
    assert "Show 2 bundles. Steam's" in _words(client.get(BUNDLES, params={"beaten": "1"}).text)


def test_a_long_list_says_it_is_cut(
    client: TestClient, wished: WebProfile, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the first bundles in the order asked show, and the page says of how many."""
    monkeypatch.setattr("steam_manager.browse.bundles.MOST_BUNDLES", 1)
    _copy_of_the_bundle(wished)

    words = _words(client.get(BUNDLES, params={"beaten": "1"}).text)

    assert "The first 1 of 2 bundles." in words


def test_the_page_reads_one_state_of_the_database(client: TestClient, wished: WebProfile) -> None:
    """A sync that loads while the page reads changes nothing in it."""
    loads: list[str] = []

    @event.listens_for(wished.reader, "after_cursor_execute")
    def load(*executed: object) -> None:
        if not loads and str(executed[2]).startswith("SELECT"):
            loads.append(str(executed[2]))
            _run(wished, "DELETE FROM offer_price")

    words = _words(client.get(BUNDLES).text)

    assert loads
    assert "Portal Bundle 50.98" in words


def test_a_page_in_yen_shows_whole_amounts(client: TestClient, wished: WebProfile) -> None:
    """A currency without cents shows none, in Steam's hundredths or a shop's whole units."""
    _load(wished, _deals(400, {"Fanatical": (1500, "https://itad.link/1")}, regular=1980))
    _run(
        wished,
        "UPDATE offer_price SET final_price_in_cents = 198000 WHERE kind = 'package' AND id = 515",
        "UPDATE offer_price SET final_price_in_cents = 99800 WHERE kind = 'package' AND id = 7877",
        "UPDATE offer_price SET final_price_in_cents = 223300 WHERE kind = 'bundle' AND id = 234",
    )

    page = client.get(BUNDLES, params={"shop": "any"}).text

    words = _words(page)
    assert "Portal Bundle 2,233 2,498 265 11%" in words
    assert "Portal: 1,485, or 1,500 at Fanatical Portal 2: 748, or 998 at Steam 0 0 0" in words
    assert ".00" not in words


def test_prices_that_dont_match_are_done_without(client: TestClient, wished: WebProfile) -> None:
    """When IsThereAnyDeal speaks of another currency, the page says so and offers no shop."""
    _load(wished, _deals(620, {"Fanatical": (300, "https://itad.link/1")}, regular=680))

    page = client.get(BUNDLES, params={"shop": "Fanatical"}).text

    said = "IsThereAnyDeal's prices don't match Steam's here, so the page does without them."
    assert said in _words(page)
    assert 'name="shop"' not in page
    assert "Portal 2: 25.49, or 33.99 at Steam 0.00" in _words(page)


def test_store_text_is_never_markup(client: TestClient, wished: WebProfile) -> None:
    """A name that holds markup shows as text, in a list of names too."""
    _load(wished, PAIR)
    _run(
        wished,
        "UPDATE app SET name = '<b>x</b>' WHERE appid = 360",
        "UPDATE offer SET name = '<i>y</i>' WHERE id IN (38, 900)",
    )

    page = client.get(BUNDLES).text

    assert "&lt;i&gt;y&lt;/i&gt;</a>" in page
    assert ": 30.59 with &lt;b&gt;x&lt;/b&gt;, or 33.99 at Steam in &lt;i&gt;y&lt;/i&gt;" in page
    assert "&lt;b&gt;x&lt;/b&gt;</a>: 30.59" in page
    assert "<b>x" not in page
    assert "<i>y" not in page
