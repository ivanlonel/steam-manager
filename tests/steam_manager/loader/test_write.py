"""Tests for writing a load's rows, each table by its rule."""

from collections import Counter
from typing import TYPE_CHECKING, Final

import pytest
from sqlalchemy import insert, select

from steam_manager.db.engine import open_database
from steam_manager.db.schema import SteamBase
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.classification import AppTag
from steam_manager.db.schema.creators import AppCredit, Creator, Credit
from steam_manager.db.schema.lookups import ReviewScore, Tag
from steam_manager.db.schema.media import Trailer
from steam_manager.db.schema.offers import (
    Offer,
    OfferApp,
    OfferCategory,
    OfferContentDescriptor,
    OfferDiscount,
    OfferPrice,
)
from steam_manager.loader.rows import Rows
from steam_manager.loader.store_item import CreditRef, Described
from steam_manager.loader.write import ForeignKeyViolationError, Writer, check_foreign_keys
from steam_manager.steam.models.store_item import StoreItem

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy import Connection

OLD: Final = "2026-11-01T00:00:00.000000+00:00"
"""When the older of two answers arrived, as the load's stamps write it."""
NEW: Final = "2026-11-28T00:00:00.000000+00:00"
"""When the newer one arrived."""


@pytest.fixture(name="connection")
def connection_fixture(tmp_path: Path) -> Iterator[Connection]:
    """
    Open a profile database with every Steam table, foreign keys off, in a transaction.

    :param tmp_path: Where the file goes.
    :yield: The connection, as a load holds it.
    """
    engine = open_database(tmp_path / "steam.sqlite")
    SteamBase.metadata.create_all(engine)
    with engine.connect() as connection, connection.begin():
        # First in the transaction: SQLite ignores the pragma once a write has begun one.
        connection.exec_driver_sql("PRAGMA foreign_keys = OFF")
        yield connection
    engine.dispose()


def app(appid: int, *tags: tuple[int, int], credited: list[CreditRef] | None = None) -> Described:
    r"""
    Describe an app with a few tags.

    :param appid: The app.
    :param \*tags: Its tags, as id and weight.
    :param credited: Its credits.
    :return: What the loader makes of it.
    """
    described = Described(StoreItem(id=appid), credits=credited or [])
    described.rows.add(App, appid=appid, name=f"App {appid}")
    for tagid, weight in tags:
        described.rows.add(AppTag, appid=appid, tagid=tagid, weight=weight)
    return described


def test_references_get_blank_parents(connection: Connection) -> None:
    """A reference to an app or tag nothing describes gets a blank row to point at."""
    rows = Rows()
    rows.add(AppTag, appid=999, tagid=5, weight=1)
    writer = Writer(connection, home="BR")

    writer.write(rows, home=True)

    assert connection.scalars(select(App.appid)).all() == [999]
    assert connection.scalars(select(Tag.tagid)).all() == [5]
    assert writer.blank_parents == Counter({"app": 1, "tag": 1})
    assert writer.loaded == Counter({"app_tag": 1})


def test_a_first_franchise_gets_a_blank_creator(connection: Connection) -> None:
    """An app's first franchise nothing describes gets a blank creator page to point at."""
    rows = Rows()
    rows.add(App, appid=1, first_franchise_creator_id=77)
    writer = Writer(connection, home="BR")

    writer.write(rows, home=True)

    assert connection.scalars(select(Creator.creator_id)).all() == [77]
    assert writer.blank_parents == Counter({"creator": 1})


def test_a_repeat_within_an_answer_keeps_the_first(connection: Connection) -> None:
    """A row Steam repeats in one answer is stored once, as the notebook stored it."""
    writer = Writer(connection, home="BR")

    writer.apps([(app(1, (5, 10), (5, 20)), "BR", NEW)])

    assert connection.scalars(select(AppTag.weight)).all() == [10]


def test_an_app_is_replaced_in_place(connection: Connection) -> None:
    """A tag Steam removed disappears when the app is loaded again."""
    writer = Writer(connection, home="BR")
    writer.apps([(app(1, (5, 10), (6, 10)), "BR", NEW), (app(2, (6, 10)), "BR", NEW)])

    writer.apps([(app(1, (5, 10)), "BR", NEW)])

    stored = connection.execute(select(AppTag.appid, AppTag.tagid).order_by(AppTag.appid))
    assert [tuple(row) for row in stored] == [(1, 5), (2, 6)]


def test_an_app_another_in_its_batch_points_at_keeps_its_row(connection: Connection) -> None:
    """A reference from an answer abroad never leaves a blank row where the app's own goes."""
    writer = Writer(connection, home="BR")
    abroad = app(2)
    abroad.rows.tables["app"][0]["parent_appid"] = 1

    writer.apps([(abroad, "US", NEW), (app(1), "BR", NEW)])

    assert connection.scalar(select(App.name).where(App.appid == 1)) == "App 1"


def test_home_offer_fields_overwrite_and_others_fill_blanks(connection: Connection) -> None:
    """The home store's word on an offer's country-dependent fields stands; others fill gaps."""
    writer = Writer(connection, home="BR")

    def offer(*, home: bool, **values: object) -> None:
        rows = Rows()
        rows.add(Offer, kind="package", id=7, **values)
        writer.write(rows, home=home)

    def stored() -> tuple[object, ...]:
        return tuple(connection.execute(select(Offer.success, Offer.name)).one())

    offer(home=False, success=15)
    assert stored() == (15, None)
    offer(home=True, success=1, name="Home")
    assert stored() == (1, "Home")
    offer(home=False, success=15, name="Abroad")
    assert stored() == (1, "Abroad")


def shared(appid: int, first: str, second: str | None) -> Described:
    """
    Describe an app whose answer names a trailer, a creator and a bundle's price in Brazil.

    :param appid: The app.
    :param first: The value of each shared row's first column: a name, a formatted price.
    :param second: The value of its second column, which an answer can leave blank.
    :return: What the loader makes of it.
    """
    described = app(appid)
    rows = described.rows
    rows.add(Trailer, trailer_base_id=9, name=first, screenshot_small=second)
    rows.add(Creator, creator_id=8, name=first, store_url_path=second)
    rows.add(
        OfferPrice,
        kind="bundle",
        id=7,
        country="BR",
        formatted_final_price=first,
        formatted_original_price=second,
    )
    return described


def shared_rows(connection: Connection) -> list[tuple[object, ...]]:
    """
    Read the trailer, the creator and the price that :func:`shared` describes.

    :param connection: The connection.
    :return: Each row's two columns and its time.
    """
    queries = (
        select(Trailer.name, Trailer.screenshot_small, Trailer.fetched_at),
        select(Creator.name, Creator.store_url_path, Creator.fetched_at),
        select(
            OfferPrice.formatted_final_price,
            OfferPrice.formatted_original_price,
            OfferPrice.fetched_at,
        ),
    )
    return [tuple(connection.execute(query).one()) for query in queries]


FILLED: Final = [("new", "old", NEW), ("new", "old", NEW), ("new", None, NEW)]
"""A trailer and a creator with an older answer's blanks filled, and a price left whole."""


def test_an_older_answer_only_fills_a_shared_rows_blanks(connection: Connection) -> None:
    """
    An older answer, loaded after a newer one, fills a trailer's and a creator's gaps only.

    A price it leaves whole: an answer sends all of it, and a blank original price means no
    discount, which an older answer's would turn into a discount no answer gave.
    """
    writer = Writer(connection, home="BR")

    writer.apps([(shared(1, "new", None), "BR", NEW)])
    writer.apps([(shared(2, "old", "old"), "BR", OLD)])

    assert shared_rows(connection) == FILLED


def test_a_newer_answer_replaces_a_shared_row(connection: Connection) -> None:
    """A newer answer replaces a shared row whole, clearing what it no longer sends."""
    writer = Writer(connection, home="BR")

    writer.apps([(shared(1, "old", "old"), "BR", OLD)])
    writer.apps([(shared(2, "new", None), "BR", NEW)])

    assert shared_rows(connection) == [("new", None, NEW)] * 3


def test_the_newest_in_a_batch_wins_a_shared_row(connection: Connection) -> None:
    """Within one batch, the newest answer's values stand, whatever its place in the batch."""
    writer = Writer(connection, home="BR")

    writer.apps([(shared(1, "new", None), "BR", NEW), (shared(2, "old", "old"), "BR", OLD)])

    assert shared_rows(connection) == FILLED


def grouped(appid: int, *, filled: bool) -> Described:
    """
    Describe an app whose answer names a bundle's discounts, apps, categories and descriptors.

    :param appid: The app.
    :param filled: Whether each group holds a row, or the answer empties it.
    :return: What the loader makes of it.
    """
    described = app(appid)
    rows = described.rows
    rows.add(Offer, kind="bundle", id=7)
    rows.add(OfferPrice, kind="bundle", id=7, country="BR")
    rows.replace(OfferDiscount, "bundle", 7, "BR")
    rows.replace(OfferApp, "bundle", 7, "BR")
    rows.replace(OfferCategory, "bundle", 7)
    rows.replace(OfferContentDescriptor, "bundle", 7)
    if filled:
        rows.add(OfferDiscount, kind="bundle", id=7, country="BR", position=0)
        rows.add(OfferApp, kind="bundle", id=7, country="BR", appid=appid)
        rows.add(OfferCategory, kind="bundle", id=7, categoryid=2)
        rows.add(OfferContentDescriptor, kind="bundle", id=7, descriptorid=5)
    return described


def groups(connection: Connection) -> list[list[int]]:
    """
    Read the groups that :func:`grouped` describes.

    :param connection: The connection.
    :return: The discounts' positions, the apps, the categories and the descriptors.
    """
    columns = (
        OfferDiscount.position,
        OfferApp.appid,
        OfferCategory.categoryid,
        OfferContentDescriptor.descriptorid,
    )
    return [list(connection.scalars(select(column))) for column in columns]


def test_an_older_answer_keeps_an_offers_groups(connection: Connection) -> None:
    """An older answer that empties an offer's groups, loaded after a newer one, leaves them."""
    writer = Writer(connection, home="BR")

    writer.apps([(grouped(1, filled=True), "BR", NEW)])
    writer.apps([(grouped(2, filled=False), "BR", OLD)])

    assert groups(connection) == [[0], [1], [2], [5]]


def test_the_newest_in_a_batch_wins_an_offers_groups(connection: Connection) -> None:
    """Within one batch, an older answer that empties an offer's groups leaves the newer's."""
    writer = Writer(connection, home="BR")

    writer.apps([(grouped(1, filled=True), "BR", NEW), (grouped(2, filled=False), "BR", OLD)])

    assert groups(connection) == [[0], [1], [2], [5]]


@pytest.mark.parametrize("together", [True, False], ids=["one batch", "two batches"])
def test_an_older_answer_gives_an_offer_the_groups_nothing_stored(
    connection: Connection, *, together: bool
) -> None:
    """A newer answer that names an offer only as a way to buy leaves its groups to an older."""
    writer = Writer(connection, home="BR")
    named = app(2)
    named.rows.add(Offer, kind="bundle", id=7, name="Bundle")
    batch = [(named, "BR", NEW), (grouped(1, filled=True), "BR", OLD)]

    if together:
        writer.apps(batch)
    else:
        for answer in batch:
            writer.apps([answer])

    assert groups(connection)[1:] == [[1], [2], [5]]


def test_an_older_home_answer_only_fills_an_offers_blanks(connection: Connection) -> None:
    """An older answer from the home store, loaded after a newer one, fills an offer's gaps."""
    writer = Writer(connection, home="BR")

    def offer(name: str, kind: int | None, at: str) -> None:
        described = app(1)
        described.rows.add(Offer, kind="package", id=7, name=name, type=kind)
        writer.apps([(described, "BR", at)])

    offer("A", None, NEW)
    offer("B", 5, OLD)

    stored = connection.execute(select(Offer.name, Offer.type, Offer.fetched_at)).one()
    assert tuple(stored) == ("A", 5, NEW)


def offer_from(appid: int, success: int, best_id: int) -> Described:
    """
    Describe an app whose answer names bundle 7, with the fields that depend on the country.

    :param appid: The app.
    :param success: The bundle's result code in the answer's country.
    :param best_id: The id of the cheapest way to buy it there.
    :return: What the loader makes of it.
    """
    described = app(appid)
    described.rows.add(
        Offer, kind="bundle", id=7, success=success, best_kind="bundle", best_id=best_id
    )
    return described


@pytest.mark.parametrize("order", ["home first", "abroad first", "abroad loaded first"])
def test_a_newer_answer_from_abroad_leaves_the_home_stores_word(
    connection: Connection, order: str
) -> None:
    """The home store's word on an offer's country-dependent fields stands against newer ones."""
    writer = Writer(connection, home="BR")
    home = (offer_from(1, 1, 1), "BR", OLD)
    abroad = (offer_from(2, 15, 2), "US", NEW)

    if order == "home first":
        writer.apps([home, abroad])
    elif order == "abroad first":
        writer.apps([abroad, home])
    else:
        writer.apps([abroad])
        writer.apps([home])

    stored = connection.execute(select(Offer.success, Offer.best_id).where(Offer.id == 7)).one()
    assert tuple(stored) == (1, 1)


def test_an_older_home_answer_leaves_a_newer_ones_word(connection: Connection) -> None:
    """Between two home answers, the newer's country-dependent fields stand."""
    writer = Writer(connection, home="BR")

    writer.apps([(offer_from(1, 1, 1), "BR", NEW)])
    writer.apps([(offer_from(2, 15, 2), "BR", OLD)])

    stored = connection.execute(select(Offer.success, Offer.best_id).where(Offer.id == 7)).one()
    assert tuple(stored) == (1, 1)


def test_a_lookup_conflict_is_a_mismatch(connection: Connection) -> None:
    """Two labels for one review score are reported, and the newer one is kept."""
    writer = Writer(connection, home="BR")
    for label in ("Positive", "Positive", "Very Positive"):
        rows = Rows()
        rows.add(ReviewScore, review_score=6, label=label)
        writer.write(rows, home=True)

    assert writer.findings.mismatches == Counter({"review_score.label": 1})
    assert connection.scalar(select(ReviewScore.label)) == "Very Positive"


def test_a_stored_lookup_is_compared_too(connection: Connection) -> None:
    """A label already in the database counts as known when a load begins."""
    connection.execute(insert(ReviewScore), [{"review_score": 6, "label": "Positive"}])
    writer = Writer(connection, home="BR")
    rows = Rows()
    rows.add(ReviewScore, review_score=6, label="Mostly Positive")

    writer.write(rows, home=True)

    assert writer.findings.mismatches == Counter({"review_score.label": 1})


def test_credits_get_ids_once(connection: Connection) -> None:
    """A credit is numbered the first time it appears, and every app after shares it."""
    valve = CreditRef("developer", 0, "Valve", None)
    writer = Writer(connection, home="BR")

    writer.apps([(app(1, credited=[valve]), "BR", NEW)])
    writer.apps([(app(2, credited=[valve, CreditRef("publisher", 0, "Valve", 4)]), "BR", NEW)])

    names = connection.execute(select(Credit.name, Credit.creator_id).order_by(Credit.credit_id))
    assert [tuple(row) for row in names] == [("Valve", None), ("Valve", 4)]
    ids = connection.execute(select(AppCredit.appid, AppCredit.role, AppCredit.credit_id))
    assert sorted(tuple(row) for row in ids) == [
        (1, "developer", 1),
        (2, "developer", 1),
        (2, "publisher", 2),
    ]
    assert writer.blank_parents["creator"] == 1


def test_a_broken_reference_is_refused(connection: Connection) -> None:
    """A load that would leave a reference dangling fails, naming the table, before its commit."""
    connection.execute(insert(AppTag), [{"appid": 999, "tagid": 5}])

    with pytest.raises(ForeignKeyViolationError, match=r"app_tag \(2\)") as raised:
        check_foreign_keys(connection)

    assert raised.value.violations == {"app_tag": 2}


def test_intact_references_pass(connection: Connection) -> None:
    """A load whose every reference resolves passes the check."""
    rows = Rows()
    rows.add(AppTag, appid=1, tagid=5)
    Writer(connection, home="BR").write(rows, home=True)

    check_foreign_keys(connection)


def test_an_ended_discount_disappears(connection: Connection) -> None:
    """A newer answer without a running discount ends the one an earlier answer gave."""
    writer = Writer(connection, home="BR")

    def priced(*, discounted: bool) -> Described:
        described = app(1)
        rows = described.rows
        rows.add(OfferPrice, kind="package", id=7, country="BR", final_price_in_cents=999)
        rows.replace(OfferDiscount, "package", 7, "BR")
        if discounted:
            rows.add(OfferDiscount, kind="package", id=7, country="BR", position=0)
        return described

    writer.apps([(priced(discounted=True), "BR", OLD)])
    writer.apps([(priced(discounted=False), "BR", NEW)])

    assert connection.scalars(select(OfferDiscount.position)).all() == []
