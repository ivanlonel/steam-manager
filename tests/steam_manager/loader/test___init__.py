"""Tests for loading the archive into the database: choosing answers and replacing apps."""

# pylint: disable=too-many-lines  # one test module per source module, and the loader is one

import json
import shutil
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import fields
from datetime import timedelta
from typing import TYPE_CHECKING, Final, override

import pytest
from sqlalchemy import event, func, insert, select

from steam_manager import loader
from steam_manager.answers import Kind
from steam_manager.archive import Archive, Stamp
from steam_manager.augmented_steam import AUGMENTED_STEAM
from steam_manager.db.reports import create_views
from steam_manager.db.schema.account import (
    AppliedTag,
    FollowedApp,
    IgnoredApp,
    LibraryCollectionApp,
    WishlistCategory,
    WishlistItem,
    WishlistItemCategory,
)
from steam_manager.db.schema.app_info import AppInfo
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.augmented import AugmentedApp
from steam_manager.db.schema.classification import AppTag
from steam_manager.db.schema.igdb import IgdbApp
from steam_manager.db.schema.itad import ItadApp, ItadShopPrice
from steam_manager.db.schema.library import (
    AchievementProgress,
    GameNote,
    OwnedGame,
    Playtime,
    PrivateApp,
)
from steam_manager.db.schema.licenses import License, Package, PackageApp
from steam_manager.db.schema.lookups import Genre, Language, StoreCategory, Tag
from steam_manager.db.schema.offers import OfferApp, OfferPrice
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.db.schema.reviews import (
    AppReviewHistogram,
    AppReviewTotal,
    ReviewEvent,
    ReviewHistory,
)
from steam_manager.db.user_tables import SteamWrite, TrackedApp
from steam_manager.igdb import IGDB
from steam_manager.itad import ITAD
from steam_manager.kaggle import KAGGLE
from steam_manager.loader import (
    ForeignKeyViolationError,
    LoadReport,
    Malformed,
    load,
    rebuild,
    store_item,
)
from steam_manager.loader import write as writing
from steam_manager.steam._client_pb2 import CMsgClientLicenseList
from steam_manager.steam.packages import licenses_answer
from tests.steam_manager._locks import write_locked
from tests.steam_manager._packages import app_text, archived, archived_app, contents
from tests.steam_manager.loader._archive import AT, changed, damage, put, recorded

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence
    from datetime import datetime
    from pathlib import Path

    from sqlalchemy import Engine
    from sqlalchemy.engine.interfaces import DBAPIConnection
    from sqlalchemy.orm import InstrumentedAttribute
    from sqlalchemy.pool import ConnectionPoolEntry

    from steam_manager.loader.store_item import Described
    from steam_manager.steam.models.store_item import StoreItem

COUNTRIES = ("BR", "US")
"""A profile in Brazil with the US as its fallback."""


def named(engine: Engine) -> dict[int, tuple[str | None, str | None, int | None]]:
    """
    Read the apps that have a name.

    :param engine: The profile database.
    :return: Each named app's name, describing store and Steam's result code.
    """
    with engine.connect() as connection:
        rows = connection.execute(
            select(App.appid, App.name, App.store_country, App.success).where(
                App.name.is_not(None)
            )
        )
        return {row.appid: (row.name, row.store_country, row.success) for row in rows}


def count(engine: Engine, column: InstrumentedAttribute[object]) -> int:
    """
    Count a table's rows.

    :param engine: The profile database.
    :param column: A column of the table.
    :return: How many rows it has.
    """
    with engine.connect() as connection:
        return int(connection.scalar(select(func.count(column))) or 0)


def test_a_load_fills_the_tables(archive: Archive, engine: Engine) -> None:
    """Full and light entries become rows, and a healthy load reports nothing."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.STORE_ITEM, "570", "BR", recorded("store_item/570-BR.json"))
    put(archive, Kind.STORE_ITEM_LIGHT, "10", "BR", recorded("store_item_light/10-BR.json"))

    report = load(archive, engine, countries=COUNTRIES)

    apps = named(engine)
    assert apps[620] == ("Portal 2", "BR", 1)
    assert apps[570] == ("Dota 2", "BR", 1)
    assert apps[10] == ("Counter-Strike", "BR", 1)
    assert report.unknown == Counter()
    assert not +report.mismatches
    assert not report.malformed
    assert report.loaded["app"] >= 3
    assert report.blank_parents["tag"] > 0
    assert count(engine, LoadedAnswer.key) == 3


def test_countries_are_needed(archive: Archive, engine: Engine) -> None:
    """A load without a home country can't rank answers."""
    with pytest.raises(ValueError, match="home country"):
        load(archive, engine, countries=())


@pytest.fixture(name="described")
def described_fixture(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """
    Note every app a load describes.

    :param monkeypatch: Pytest's patcher.
    :return: Their appids, in order, as the test's loads add them.
    """
    appids: list[int] = []
    describe = store_item.describe

    def noted(
        item: StoreItem, *, country: str, category_types: Mapping[int, int], path: str = ""
    ) -> Described:
        appids.append(item.id)
        return describe(item, country=country, category_types=category_types, path=path)

    monkeypatch.setattr(loader, "describe", noted)
    return appids


def test_a_second_load_parses_nothing(
    archive: Archive, engine: Engine, described: list[int]
) -> None:
    """With nothing new in the archive, a load leaves every app as it is."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)
    assert 620 in described
    described.clear()

    load(archive, engine, countries=COUNTRIES)

    assert not described


class _WriteDuringLoad(Archive):
    """An archive another process writes to while a load reads its stamps."""

    def __init__(self, path: Path) -> None:
        """
        Open the archive.

        :param path: The archive file.
        """
        super().__init__(path)
        self.writing: bool = False
        """Whether the next read of the stamps is followed by a write, once."""

    @override
    def stamps(self) -> Generator[Stamp]:
        """
        List the stamps, then archive a new answer when :attr:`writing` is set.

        :yield: The stamps, as they were before the write.
        """
        yield from super().stamps()
        if self.writing:
            self.writing = False
            put(self, Kind.STORE_ITEM, "570", "BR", recorded("store_item/570-BR.json"))


def test_a_load_with_nothing_new_reads_no_stamp(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When the archive's marker is the one the tables were loaded from, a load returns at once."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)

    def unread(**_kwargs: object) -> Generator[Stamp]:
        pytest.fail("a load with nothing new read the stamps")

    monkeypatch.setattr(archive, "stamps", unread)

    assert load(archive, engine, countries=COUNTRIES) == loader.LoadReport()


def test_a_write_after_a_load_is_loaded(archive: Archive, engine: Engine) -> None:
    """Any answer archived since the last load changes the marker, so the next load runs."""
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))

    load(archive, engine, countries=COUNTRIES)

    assert 620 in named(engine)


def test_another_archive_is_loaded_in_full(
    archive: Archive, engine: Engine, tmp_path: Path
) -> None:
    """An archive with another id is another archive, whatever its writes."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)

    with Archive(tmp_path / "other.sqlite") as other:
        put(other, Kind.STORE_ITEM, "570", "BR", recorded("store_item/570-BR.json"))
        load(other, engine, countries=COUNTRIES)

    assert 570 in named(engine)


def test_a_copy_written_as_often_is_still_loaded(
    archive: Archive, engine: Engine, tmp_path: Path
) -> None:
    """A copy of the archive that wrote as often as the original, other answers, is loaded."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    archive.close()
    copy = tmp_path / "copy.sqlite"
    shutil.copyfile(tmp_path / "archive.sqlite", copy)
    put(archive, Kind.STORE_ITEM, "570", "BR", recorded("store_item/570-BR.json"))
    load(archive, engine, countries=COUNTRIES)

    with Archive(copy) as other:
        put(other, Kind.STORE_ITEM, "2778580", "BR", recorded("store_item/2778580-BR.json"))
        load(other, engine, countries=COUNTRIES)

    assert 2778580 in named(engine)


def test_a_failed_load_records_no_marker(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load that rolls back leaves the next one to do its work."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    with monkeypatch.context() as patched:
        patched.setattr(writing, "FILLED_PARENTS", writing.FILLED_PARENTS - {"tag"})
        with pytest.raises(ForeignKeyViolationError):
            load(archive, engine, countries=COUNTRIES)

    load(archive, engine, countries=COUNTRIES)

    assert 620 in named(engine)


def test_a_write_during_a_load_is_loaded_next(tmp_path: Path, engine: Engine) -> None:
    """An answer archived after a load read the stamps is loaded by the next load, not skipped."""
    with _WriteDuringLoad(tmp_path / "busy.sqlite") as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
        archive.writing = True
        load(archive, engine, countries=COUNTRIES)
        assert 570 not in named(engine)

        load(archive, engine, countries=COUNTRIES)

    assert 570 in named(engine)


def test_full_beats_light_and_home_beats_fallback(archive: Archive, engine: Engine) -> None:
    """A fallback store's full entry beats the home store's light one, and home beats both."""
    put(archive, Kind.STORE_ITEM_LIGHT, "620", "BR", light("Light Portal"))
    put(archive, Kind.STORE_ITEM, "620", "US", recorded("store_item/620-US.json"))
    load(archive, engine, countries=COUNTRIES)
    assert named(engine)[620] == ("Portal 2", "US", 1)

    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)

    assert named(engine)[620] == ("Portal 2", "BR", 1)


def light(name: str) -> str:
    """
    Write a light entry of app 620.

    :param name: The app's name in it.
    :return: Its text.
    """
    return json.dumps({"id": 620, "success": 1, "visible": True, "name": name, "type": 0})


def nameless_developer(answer: dict[str, object]) -> None:
    """
    Leave out a developer's name, so that describing the app fails.

    :param answer: The app's full entry, changed in place.
    """
    basic = answer["basic_info"]
    assert isinstance(basic, dict)
    basic["developers"] = [{"creator_clan_account_id": 4}]


def test_a_light_entry_describes_no_app_a_full_entry_describes(
    archive: Archive, engine: Engine, described: list[int]
) -> None:
    """A catalog sync's light entries cost nothing for the apps full entries describe."""
    put(archive, Kind.STORE_ITEM, "620", "US", recorded("store_item/620-US.json"))
    load(archive, engine, countries=COUNTRIES)
    described.clear()
    put(archive, Kind.STORE_ITEM_LIGHT, "620", "BR", light("Light Portal"), at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert not described
    assert named(engine)[620] == ("Portal 2", "US", 1)


@pytest.mark.parametrize(
    "full",
    [
        pytest.param('{"id": 620, "success": 15}', id="failed"),
        pytest.param('{"id": "oops"}', id="malformed"),
        pytest.param(changed("store_item/620-BR.json", nameless_developer), id="refused"),
    ],
)
@pytest.mark.parametrize("first", [None, "store_item/620-BR.json"], ids=["never", "before"])
def test_a_light_entry_describes_an_app_its_full_entry_doesnt(
    archive: Archive, engine: Engine, full: str, first: str | None
) -> None:
    """A full entry that describes nothing, or no longer does, leaves newer light ones to."""
    if first is not None:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded(first))
        load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.STORE_ITEM, "620", "BR", full, at=LATER)
    put(archive, Kind.STORE_ITEM_LIGHT, "620", "BR", light("Old Portal"))
    load(archive, engine, countries=COUNTRIES)
    assert named(engine)[620] == ("Old Portal", "BR", 1)
    put(archive, Kind.STORE_ITEM_LIGHT, "620", "BR", light("New Portal"), at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert named(engine)[620] == ("New Portal", "BR", 1)


def test_a_fallback_entry_describes_an_app_once_the_home_one_fails(
    archive: Archive, engine: Engine, described: list[int]
) -> None:
    """The fallback store's entry takes over, and light entries leave the app alone again."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.STORE_ITEM, "620", "US", recorded("store_item/620-US.json"))
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.STORE_ITEM, "620", "BR", '{"id": 620, "success": 15}', at=LATER)
    put(archive, Kind.STORE_ITEM_LIGHT, "620", "BR", light("Light Portal"))
    load(archive, engine, countries=COUNTRIES)
    assert named(engine)[620] == ("Portal 2", "US", 1)
    described.clear()
    put(archive, Kind.STORE_ITEM_LIGHT, "620", "BR", light("New Portal"), at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert not described
    assert named(engine)[620] == ("Portal 2", "US", 1)


def test_a_restored_copy_describes_its_apps_from_what_it_holds(
    archive: Archive, engine: Engine, tmp_path: Path
) -> None:
    """An older copy put back in place of the archive describes an app from its own answers."""
    put(archive, Kind.STORE_ITEM, "620", "US", recorded("store_item/620-US.json"))
    load(archive, engine, countries=COUNTRIES)
    archive.close()
    copy = tmp_path / "copy.sqlite"
    shutil.copyfile(tmp_path / "archive.sqlite", copy)
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"), at=LATER)
    load(archive, engine, countries=COUNTRIES)
    assert named(engine)[620] == ("Portal 2", "BR", 1)

    with Archive(copy) as restored:
        put(restored, Kind.STORE_ITEM_LIGHT, "620", "BR", light("New Portal"), at=LATER)
        load(restored, engine, countries=COUNTRIES)

    assert named(engine)[620] == ("Portal 2", "US", 1)


def test_a_newer_answer_from_another_source_wins(archive: Archive, engine: Engine) -> None:
    """Within one rank and country, the latest answer wins, whichever source sent it."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    renamed = changed("store_item/620-BR.json", lambda answer: answer.update(name="Portal Two"))
    later = AT + timedelta(hours=1)
    put(archive, Kind.STORE_ITEM, "620", "BR", renamed, at=later, source="kaggle")

    load(archive, engine, countries=COUNTRIES)

    assert named(engine)[620] == ("Portal Two", "BR", 1)


def test_an_app_the_home_store_doesnt_sell_comes_from_the_fallback(
    archive: Archive, engine: Engine
) -> None:
    """The home store's empty answer ranks below a fallback store's full entry."""
    put(archive, Kind.STORE_ITEM, "19500", "BR", recorded("store_item/19500-BR.json"))
    put(archive, Kind.STORE_ITEM, "19500", "US", recorded("store_item/19500-US.json"))

    load(archive, engine, countries=COUNTRIES)

    assert named(engine)[19500] == ("Eternity's Child", "US", 1)


def test_an_app_only_failed_answers_describe_keeps_its_bare_row(
    archive: Archive, engine: Engine
) -> None:
    """With nothing better, the home store's empty answer is the app's row."""
    put(archive, Kind.STORE_ITEM, "12170", "BR", recorded("store_item/12170-BR.json"))

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        row = connection.execute(
            select(App.success, App.store_country).where(App.appid == 12170)
        ).one()
    assert tuple(row) == (15, "BR")


def test_a_removed_tag_disappears_and_shared_prices_stay(archive: Archive, engine: Engine) -> None:
    """Loading an app again replaces its own rows, and leaves what other apps share."""

    def as_621(answer: dict[str, object]) -> None:
        answer.update(id=621, appid=621)

    def without_first_tag(answer: dict[str, object]) -> None:
        tags, tagids = answer["tags"], answer["tagids"]
        assert isinstance(tags, list)
        assert isinstance(tagids, list)
        answer.update(tags=tags[1:], tagids=tagids[1:])

    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.STORE_ITEM, "621", "BR", changed("store_item/620-BR.json", as_621))
    load(archive, engine, countries=COUNTRIES)
    first = count(engine, AppTag.tagid)
    newer = changed("store_item/620-BR.json", without_first_tag)
    put(archive, Kind.STORE_ITEM, "620", "BR", newer, at=AT + timedelta(days=1))

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        tagged = connection.scalars(select(AppTag.appid).where(AppTag.tagid == 4182)).all()
        bundle = connection.scalar(
            select(func.count()).where(
                OfferPrice.kind == "bundle", OfferPrice.id == 234, OfferPrice.country == "BR"
            )
        )
    assert tagged == [621]
    assert count(engine, AppTag.tagid) == first - 1
    assert bundle == 1


def test_an_older_imported_answer_keeps_a_fresh_price(archive: Archive, engine: Engine) -> None:
    """An imported answer older than Steam's, loaded after it, leaves the bundle's price."""

    def cheaper(part: object) -> None:
        if isinstance(part, dict):
            if part.get("bundleid") == 234:
                part["final_price_in_cents"] = "1"
            for value in part.values():
                cheaper(value)
        elif isinstance(part, list):
            for value in part:
                cheaper(value)

    def as_621_cheaper(answer: dict[str, object]) -> None:
        answer.update(id=621, appid=621)
        cheaper(answer)  # the bundle's price, wherever the answer quotes it

    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)
    older = changed("store_item/620-BR.json", as_621_cheaper)
    month_ago = AT - timedelta(days=30)
    put(archive, Kind.STORE_ITEM, "621", "BR", older, at=month_ago, source="kaggle")

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        price = connection.scalar(
            select(OfferPrice.final_price_in_cents).where(
                OfferPrice.kind == "bundle", OfferPrice.id == 234, OfferPrice.country == "BR"
            )
        )
    assert price == 5098


def test_a_newer_answer_from_abroad_leaves_the_home_stores_bundle_apps(
    archive: Archive, engine: Engine
) -> None:
    """Loaded together, a newer answer from abroad keeps the apps the home store's bundle holds."""

    def as_621(answer: dict[str, object]) -> None:
        answer.update(id=621, appid=621)

    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    abroad = changed("store_item/620-US.json", as_621)
    put(archive, Kind.STORE_ITEM, "621", "US", abroad, at=AT + timedelta(days=1))

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        countries = connection.scalars(
            select(OfferApp.country)
            .distinct()
            .where(OfferApp.kind == "bundle", OfferApp.id == 234)
            .order_by(OfferApp.country)
        ).all()
    assert countries == ["BR", "US"]


def test_an_interrupted_load_commits_nothing(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load that stops halfway leaves nothing behind, and the next one does it all."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.STORE_ITEM, "570", "BR", recorded("store_item/570-BR.json"))
    calls: list[int] = []
    describe = store_item.describe

    def failing(
        item: StoreItem, *, country: str, category_types: Mapping[int, int], path: str = ""
    ) -> Described:
        calls.append(1)
        if len(calls) == 2:
            message = "a simulated crash"
            raise RuntimeError(message)
        return describe(item, country=country, category_types=category_types, path=path)

    monkeypatch.setattr(loader, "LOAD_BATCH", 1)
    monkeypatch.setattr(loader, "describe", failing)
    with pytest.raises(RuntimeError, match="a simulated crash"):
        load(archive, engine, countries=COUNTRIES)
    assert count(engine, App.appid) == 0
    assert count(engine, LoadedAnswer.key) == 0
    monkeypatch.setattr(loader, "describe", store_item.describe)

    load(archive, engine, countries=COUNTRIES)

    assert {620, 570} <= named(engine).keys()


def test_malformed_answers_are_reported_and_skipped(
    archive: Archive, engine: Engine, tmp_path: Path
) -> None:
    """A truncated answer and a damaged row are named, never shown; the next candidate loads."""
    put(archive, Kind.STORE_ITEM, "620", "BR", '{"id": 620, "name": "Secret Por')
    put(archive, Kind.STORE_ITEM, "620", "US", recorded("store_item/620-US.json"))
    put(archive, Kind.STORE_ITEM_LIGHT, "10", "BR", recorded("store_item_light/10-BR.json"))
    damage(tmp_path / "archive.sqlite", "10")

    report = load(archive, engine, countries=COUNTRIES)

    assert named(engine)[620] == ("Portal 2", "US", 1)
    by_key = {(problem.kind, problem.key): problem for problem in report.malformed}
    assert by_key["store_item", "620"].country == "BR"
    assert "json_invalid" in by_key["store_item", "620"].reason
    assert by_key["store_item_light", "10"] == Malformed(
        "steam", "store_item_light", "10", "BR", "damaged"
    )
    assert all("Secret" not in problem.reason for problem in report.malformed)


def test_a_nested_record_fills_a_gap(archive: Archive, engine: Engine) -> None:
    """An app only a short record describes gets that record, until its own entry arrives."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)
    assert named(engine)[104600] == ("Portal 2 - The Final Hours", "BR", 1)

    own = '{"id":104600,"item_type":0,"success":1,"visible":true,"name":"Own Name","type":0}'
    put(archive, Kind.STORE_ITEM_LIGHT, "104600", "BR", own)
    load(archive, engine, countries=COUNTRIES)

    assert named(engine)[104600] == ("Own Name", "BR", 1)


def test_a_failed_answer_after_a_short_record_matches_a_rebuild(
    archive: Archive, engine: Engine
) -> None:
    """An app's failed answer after a short record filled it still yields to that short record."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.STORE_ITEM, "104600", "BR", '{"id": 104600, "success": 15}', at=LATER)
    load(archive, engine, countries=COUNTRIES)
    query = select(*App.__table__.c).where(App.appid == 104600)
    with engine.connect() as connection:
        loaded = connection.execute(query).one()

    rebuild(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        assert connection.execute(query).one() == loaded
    assert named(engine)[104600] == ("Portal 2 - The Final Hours", "BR", 1)


def test_a_failed_answer_takes_the_best_placed_short_record(
    archive: Archive, engine: Engine
) -> None:
    """Of the short records a holder's entries hold, the home country's fills the failed app."""
    put(archive, Kind.STORE_ITEM, "620", "US", recorded("store_item/620-US.json"))
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.STORE_ITEM, "104600", "BR", '{"id": 104600, "success": 15}', at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert named(engine)[104600] == ("Portal 2 - The Final Hours", "BR", 1)


def test_a_failed_answer_takes_the_best_placed_short_record_of_every_holder(
    archive: Archive, engine: Engine
) -> None:
    """A holder's answer in the same load as the failed one doesn't hide a better holder."""

    def as_621(answer: dict[str, object]) -> None:
        answer.update(id=621, appid=621)

    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.STORE_ITEM, "621", "US", changed("store_item/620-US.json", as_621), at=LATER)
    put(archive, Kind.STORE_ITEM, "104600", "BR", '{"id": 104600, "success": 15}', at=LATER)

    load(archive, engine, countries=COUNTRIES)

    loaded = named(engine)[104600]
    rebuild(archive, engine, countries=COUNTRIES)
    assert loaded == named(engine)[104600] == ("Portal 2 - The Final Hours", "BR", 1)


def test_a_nameless_full_entry_leaves_its_app_to_a_better_holder(
    archive: Archive, engine: Engine
) -> None:
    """A full entry with no name describes nothing itself: a later light entry lets one in."""

    def as_621(answer: dict[str, object]) -> None:
        answer.update(id=621, appid=621)

    put(archive, Kind.STORE_ITEM, "621", "US", changed("store_item/620-US.json", as_621))
    put(archive, Kind.STORE_ITEM, "104600", "BR", '{"id": 104600, "success": 1}')
    load(archive, engine, countries=COUNTRIES)
    assert named(engine)[104600][1] == "US"
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"), at=LATER)
    hours = {"id": 104600, "success": 1, "visible": True, "name": "Hours", "type": 4}
    put(archive, Kind.STORE_ITEM_LIGHT, "104600", "BR", json.dumps(hours), at=LATER)

    load(archive, engine, countries=COUNTRIES)

    loaded = named(engine)[104600]
    rebuild(archive, engine, countries=COUNTRIES)
    assert loaded == named(engine)[104600] == ("Portal 2 - The Final Hours", "BR", 1)


def test_a_failed_apps_holder_rewritten_by_a_short_record_still_fills_it(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed app's nameless holder, which a short record rewrites in the same load, fills it."""

    def as_nameless_621(answer: dict[str, object]) -> None:
        answer.update(id=621, appid=621)
        del answer["name"]

    def as_1621_holding_621(answer: dict[str, object]) -> None:
        included = answer["included_items"]
        assert isinstance(included, dict)
        short_record = dict(included["included_apps"][0], id=621, appid=621, name="Holder")
        answer.update(id=1621, appid=1621, included_items={"included_apps": [short_record]})

    put(archive, Kind.STORE_ITEM, "621", "BR", changed("store_item/620-BR.json", as_nameless_621))
    load(archive, engine, countries=COUNTRIES)
    holding = changed("store_item/620-BR.json", as_1621_holding_621)
    put(archive, Kind.STORE_ITEM, "1621", "BR", holding, at=LATER)
    put(archive, Kind.STORE_ITEM, "104600", "BR", '{"id": 104600, "success": 15}', at=LATER)
    monkeypatch.setattr(loader, "LOAD_BATCH", 1)  # the short record is written at once

    load(archive, engine, countries=COUNTRIES)

    loaded = named(engine).get(104600)
    rebuild(archive, engine, countries=COUNTRIES)
    assert loaded == named(engine).get(104600)
    assert loaded is not None
    assert loaded[0] == "Portal 2 - The Final Hours"


def test_short_records_of_one_place_tie_the_same_way_in_any_batch(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Between two holders fetched at once, as an import's are, the batches decide nothing."""

    def as_1621(answer: dict[str, object]) -> None:
        answer.update(id=1621, appid=1621)

    entry = changed("store_item/620-BR.json", as_1621)
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.STORE_ITEM, "1621", "BR", entry.replace("The Final Hours", "Other Hours"))
    put(archive, Kind.STORE_ITEM, "104600", "BR", '{"id": 104600, "success": 15}', at=LATER)
    load(archive, engine, countries=COUNTRIES)
    loaded = named(engine)[104600]
    monkeypatch.setattr(loader, "LOAD_BATCH", 1)

    rebuild(archive, engine, countries=COUNTRIES)

    assert named(engine)[104600] == loaded


def test_a_foreign_key_violation_rolls_back(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A load that would leave a reference dangling fails before its commit, writing nothing."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    monkeypatch.setattr(writing, "FILLED_PARENTS", writing.FILLED_PARENTS - {"tag"})

    with pytest.raises(ForeignKeyViolationError, match="app_tag"):
        load(archive, engine, countries=COUNTRIES)

    assert count(engine, App.appid) == 0


def test_a_load_waits_for_another_write(archive: Archive, engine: Engine, tmp_path: Path) -> None:
    """A load that finds another process writing waits its turn instead of failing at once."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))

    with write_locked(tmp_path / "steam.sqlite", seconds=0.5):
        load(archive, engine, countries=COUNTRIES)

    assert 620 in named(engine)


def test_foreign_keys_are_on_again_after_a_load(archive: Archive, engine: Engine) -> None:
    """Every other use of the database keeps its foreign keys enforced."""
    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1


def test_rebuild_forgets_what_the_archive_lost(
    archive: Archive, engine: Engine, tmp_path: Path
) -> None:
    """Replaying an emptied archive leaves the Steam tables empty."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)

    with Archive(tmp_path / "empty.sqlite") as empty:
        rebuild(empty, engine, countries=COUNTRIES)

    assert count(engine, App.appid) == 0
    assert count(engine, LoadedAnswer.key) == 0


def test_an_answer_whose_id_isnt_its_key_is_malformed(archive: Archive, engine: Engine) -> None:
    """An answer archived under one appid but describing another is skipped, not misfiled."""
    put(archive, Kind.STORE_ITEM, "621", "BR", recorded("store_item/620-BR.json"))

    report = load(archive, engine, countries=COUNTRIES)

    assert report.malformed == [
        Malformed("steam", "store_item", "621", "BR", "its id isn't its key")
    ]
    assert 621 not in named(engine)


def test_an_answer_describe_refuses_is_malformed(archive: Archive, engine: Engine) -> None:
    """An answer missing a value a row needs is skipped, and the next candidate loads."""
    put(
        archive,
        Kind.STORE_ITEM,
        "620",
        "BR",
        changed("store_item/620-BR.json", nameless_developer),
    )
    put(archive, Kind.STORE_ITEM, "620", "US", recorded("store_item/620-US.json"))

    report = load(archive, engine, countries=COUNTRIES)

    assert [problem.reason for problem in report.malformed] == [
        "basic_info.developers[] has no name"
    ]
    assert named(engine)[620] == ("Portal 2", "US", 1)


def _open_a_transaction(connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
    """
    Leave a new connection inside a transaction, where SQLite ignores ``PRAGMA foreign_keys``.

    :param connection: The SQLite connection.
    :param _record: Its pool entry, unused.
    """
    cursor = connection.cursor()
    cursor.execute("UPDATE loaded_answer SET key = key")
    cursor.close()


def test_a_load_refuses_to_run_with_foreign_keys_on(archive: Archive, engine: Engine) -> None:
    """With foreign keys on, rows couldn't load in any order: the load stops before writing."""
    engine.dispose()
    event.listen(engine, "connect", _open_a_transaction)

    with pytest.raises(RuntimeError, match="foreign keys are still on"):
        load(archive, engine, countries=COUNTRIES)


def test_lookups_come_from_the_latest_answer(archive: Archive, engine: Engine) -> None:
    """Names come from the newest list of each kind, whatever language it was asked in."""

    def renamed(answer: dict[str, object]) -> None:
        response = answer["response"]
        assert isinstance(response, dict)
        response["tags"] = [{"tagid": 9, "name": "Estrategia"}]

    later = AT + timedelta(hours=1)
    put(archive, Kind.TAGS, "english", "", recorded("tags.json"))
    put(archive, Kind.TAGS, "portuguese", "", changed("tags.json", renamed), at=later)
    put(archive, Kind.STORE_CATEGORIES, "0", "", recorded("store_categories.json"))
    put(archive, Kind.APP_GENRES, "620", "", recorded("app_genres-620.json"))

    report = load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        assert connection.scalar(select(Tag.name).where(Tag.tagid == 9)) == "Estrategia"
        assert (connection.scalar(select(func.count(StoreCategory.categoryid))) or 0) > 0
        assert connection.scalar(select(Genre.name).where(Genre.genreid == 25)) == "Adventure"
        language = connection.scalar(select(Language.name).where(Language.elanguage == 22))
    assert language == "Portuguese - Brazil"
    assert report.unknown == Counter()


def listing(*appids: int) -> str:
    r"""
    Write a listing answer, as list_apps archives one.

    :param \*appids: The apps it lists.
    :return: Its text.
    """
    return json.dumps({"total_matching_records": len(appids), "appids": list(appids)})


def listed(engine: Engine) -> dict[int, bool | None]:
    """
    Read whether each app is listed.

    :param engine: The profile database.
    :return: Each app's ``is_listed``.
    """
    with engine.connect() as connection:
        return {
            row.appid: row.is_listed
            for row in connection.execute(select(App.appid, App.is_listed))
        }


def test_is_listed_follows_the_profiles_listings(archive: Archive, engine: Engine) -> None:
    """Listed is 1, a game no listing holds is 0, a DLC is blank; without a listing, blank."""
    apps = (620, 570, 2778580)
    for appid in apps:
        put(archive, Kind.STORE_ITEM, str(appid), "BR", recorded(f"store_item/{appid}-BR.json"))
    load(archive, engine, countries=COUNTRIES)
    assert [listed(engine)[appid] for appid in apps] == [None, None, None]

    put(archive, Kind.LISTING, "", "BR", listing(620))
    load(archive, engine, countries=COUNTRIES)
    assert [listed(engine)[appid] for appid in apps] == [True, False, None]

    put(archive, Kind.LISTING, "", "US", listing(570))
    load(archive, engine, countries=COUNTRIES)
    assert [listed(engine)[appid] for appid in apps] == [True, True, None]


def test_a_listings_unknown_field_is_reported_once(archive: Archive, engine: Engine) -> None:
    """A listing's new field is reported by the load that reads it, not by every later load."""
    body = {"total_matching_records": 1, "appids": [570], "new": 1}
    put(archive, Kind.LISTING, "", "BR", json.dumps(body))
    first = load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.CURRENT_PLAYERS, "570", "", recorded("current_players-570.json"))

    second = load(archive, engine, countries=COUNTRIES)

    assert first.unknown == Counter({"listing.new": 1})
    assert second.unknown == Counter()


def test_a_blank_parent_gets_is_listed(archive: Archive, engine: Engine) -> None:
    """An app a wishlist names before anything describes it is listed as its listing says."""
    put(archive, Kind.LISTING, "", "BR", listing(400))
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.WISHLIST, STEAMID, "", '{"response": {"items": [{"appid": 400}]}}')

    load(archive, engine, countries=COUNTRIES)

    assert listed(engine) == {400: True}


def test_a_player_only_row_gets_is_listed(archive: Archive, engine: Engine) -> None:
    """An app known only by its player count is listed as its listing says."""
    put(archive, Kind.LISTING, "", "BR", listing(570))
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.CURRENT_PLAYERS, "570", "", recorded("current_players-570.json"))

    load(archive, engine, countries=COUNTRIES)

    assert listed(engine) == {570: True}


def test_current_players_survive_a_reload(archive: Archive, engine: Engine) -> None:
    """The player count is the app's, and a newer store item keeps it."""
    dota = recorded("store_item/570-BR.json")
    put(archive, Kind.CURRENT_PLAYERS, "570", "", recorded("current_players-570.json"))
    put(archive, Kind.STORE_ITEM, "570", "BR", dota)
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.STORE_ITEM, "570", "BR", dota, at=AT + timedelta(hours=1))

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        assert connection.scalar(select(App.current_players).where(App.appid == 570)) == 820992


def totals(engine: Engine, appid: int) -> tuple[int, int, bool] | None:
    """
    Read an app's review totals.

    :param engine: The profile database.
    :param appid: The app.
    :return: Its positive and negative counts and whether they are exact, or ``None``.
    """
    query = select(
        AppReviewTotal.positive, AppReviewTotal.negative, AppReviewTotal.counts_exact
    ).where(AppReviewTotal.appid == appid)
    with engine.connect() as connection:
        row = connection.execute(query).one_or_none()
    return None if row is None else (row.positive, row.negative, row.counts_exact)


def test_exact_counts_replace_the_estimate(archive: Archive, engine: Engine) -> None:
    """Archived exact counts replace the estimate, even when the app itself didn't change."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)
    estimate = totals(engine, 620)
    assert estimate is not None
    assert estimate[2] is False

    put(archive, Kind.APP_REVIEWS, "620:0", "", recorded("app_reviews-620-0.json"))
    report = load(archive, engine, countries=COUNTRIES)

    assert totals(engine, 620) == (387851, 5009, True)
    assert report.unknown == Counter()


def test_every_app_with_reviews_gets_totals(archive: Archive, engine: Engine) -> None:
    """A DLC with reviews gets totals too, so its scores show (the owner's choice)."""
    put(archive, Kind.STORE_ITEM, "2778580", "BR", recorded("store_item/2778580-BR.json"))

    load(archive, engine, countries=COUNTRIES)

    assert totals(engine, 2778580) is not None


IMPORTED: Final = '{"positive": "300000", "negative": "4000"}'
"""An import's exact review totals for 620, as the CSV row gives them."""
MONTH: Final = timedelta(days=30)
"""How much older one answer is than the other."""


def test_imported_totals_newer_than_steams_win(archive: Archive, engine: Engine) -> None:
    """An import's exact totals replace the exact totals of Steam's older answer."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    steams = recorded("app_reviews-620-0.json")
    put(archive, Kind.APP_REVIEWS, "620:0", "", steams, at=AT - MONTH)
    put(archive, Kind.REVIEW_TOTALS, "620", "", IMPORTED, source=KAGGLE)

    load(archive, engine, countries=COUNTRIES)

    assert totals(engine, 620) == (300000, 4000, True)


def test_steams_newer_totals_stand(archive: Archive, engine: Engine) -> None:
    """Steam's newer exact totals stand against an import's older ones."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.APP_REVIEWS, "620:0", "", recorded("app_reviews-620-0.json"))
    put(archive, Kind.REVIEW_TOTALS, "620", "", IMPORTED, at=AT - MONTH, source=KAGGLE)

    load(archive, engine, countries=COUNTRIES)

    assert totals(engine, 620) == (387851, 5009, True)


def test_imported_totals_alone_replace_the_estimate(archive: Archive, engine: Engine) -> None:
    """An import's totals replace the estimate, even when the app itself didn't change."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    load(archive, engine, countries=COUNTRIES)

    put(archive, Kind.REVIEW_TOTALS, "620", "", IMPORTED, source=KAGGLE)
    load(archive, engine, countries=COUNTRIES)

    assert totals(engine, 620) == (300000, 4000, True)


def test_an_imported_totals_field_nothing_declares_is_reported(
    archive: Archive, engine: Engine
) -> None:
    """A field an import's totals hold that nothing stores is counted."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    sent = '{"positive": "5", "negative": "1", "x": 1}'
    put(archive, Kind.REVIEW_TOTALS, "620", "", sent, source=KAGGLE)

    report = load(archive, engine, countries=COUNTRIES)

    assert report.unknown == Counter({"review_totals.x": 1})


def test_a_histogram_is_loaded(archive: Archive, engine: Engine) -> None:
    """The review histogram gets its span and its periods."""
    put(archive, Kind.REVIEW_HISTOGRAM, "620", "", recorded("review_histogram-620.json"))

    load(archive, engine, countries=COUNTRIES)

    assert count(engine, AppReviewHistogram.appid) == 1
    assert count(engine, ReviewHistory.date) == 218


def test_a_newer_histogram_replaces_its_events(archive: Archive, engine: Engine) -> None:
    """A later histogram without events leaves none of the earlier one's."""

    def marked(answer: dict[str, object]) -> None:
        answer["past_events"] = [{"type": 0, "start_date": 1739491200, "end_date": 1743379200}]

    put(archive, Kind.REVIEW_HISTOGRAM, "620", "", changed("review_histogram-620.json", marked))
    load(archive, engine, countries=COUNTRIES)
    assert count(engine, ReviewEvent.position) == 1
    newer = recorded("review_histogram-620.json")
    put(archive, Kind.REVIEW_HISTOGRAM, "620", "", newer, at=AT + timedelta(hours=1))

    load(archive, engine, countries=COUNTRIES)

    assert count(engine, ReviewEvent.position) == 0


def test_a_histogram_takes_the_latest_of_all_its_answers(archive: Archive, engine: Engine) -> None:
    """An older histogram archived after a newer one, as an import can, never replaces it."""

    def marked(answer: dict[str, object]) -> None:
        answer["past_events"] = [{"type": 0, "start_date": 1739491200, "end_date": 1743379200}]

    newer = changed("review_histogram-620.json", marked)
    put(archive, Kind.REVIEW_HISTOGRAM, "620", "", newer, at=AT + timedelta(hours=1))
    load(archive, engine, countries=COUNTRIES)
    older = recorded("review_histogram-620.json")
    put(archive, Kind.REVIEW_HISTOGRAM, "620", "", older, source=KAGGLE)

    load(archive, engine, countries=COUNTRIES)

    assert count(engine, ReviewEvent.position) == 1


def test_a_load_rewrites_only_the_histograms_that_changed(
    archive: Archive, engine: Engine
) -> None:
    """A load that finds one app's histogram changed leaves the other apps' rows alone."""
    put(archive, Kind.REVIEW_HISTOGRAM, "620", "", recorded("review_histogram-620.json"))
    put(archive, Kind.REVIEW_HISTOGRAM, "570", "", recorded("review_histogram-620.json"))
    load(archive, engine, countries=COUNTRIES)
    newer = recorded("review_histogram-620.json")
    put(archive, Kind.REVIEW_HISTOGRAM, "620", "", newer, at=AT + timedelta(hours=1))

    report = load(archive, engine, countries=COUNTRIES)

    assert report.loaded["review_history"] == 218


def test_the_latest_augmented_answer_fills_the_row(archive: Archive, engine: Engine) -> None:
    """A later Augmented Steam answer replaces the app's row; a load with nothing new keeps it."""

    def longer(answer: dict[str, object]) -> None:
        hltb = answer["hltb"]
        assert isinstance(hltb, dict)
        hltb["story"] = 600

    name = "../augmented_steam/augmented_app-620.json"
    put(archive, Kind.AUGMENTED_APP, "620", "", recorded(name), source=AUGMENTED_STEAM)
    load(archive, engine, countries=COUNTRIES)
    later = changed(name, longer)
    put(
        archive,
        Kind.AUGMENTED_APP,
        "620",
        "",
        later,
        at=AT + timedelta(hours=1),
        source=AUGMENTED_STEAM,
    )

    load(archive, engine, countries=COUNTRIES)
    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        stored = connection.execute(
            select(AugmentedApp.appid, AugmentedApp.hltb_story_minutes)
        ).all()
    assert [tuple(row) for row in stored] == [(620, 600)]


def test_an_apps_tags_replace_its_own_alone(archive: Archive, engine: Engine) -> None:
    """An app whose last tag was withdrawn loses its rows, and another app keeps its own."""
    votes = recorded("account/applied_tags.json")
    put(archive, Kind.APPLIED_TAGS, "620", "", votes)
    put(archive, Kind.APPLIED_TAGS, "400", "", votes)
    load(archive, engine, countries=COUNTRIES)
    later = AT + timedelta(hours=1)
    put(archive, Kind.APPLIED_TAGS, "620", "", '{"user_tags": []}', at=later)

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        query = select(AppliedTag.appid, AppliedTag.tagid, AppliedTag.vote)
        stored = connection.execute(query.order_by(AppliedTag.tagid)).all()
    assert [tuple(row) for row in stored] == [(400, 21, "reported"), (400, 1664, "applied")]


def test_an_empty_augmented_answer_keeps_the_previous_row(
    archive: Archive, engine: Engine
) -> None:
    """An answer of ``{}`` is reported as malformed, and the app keeps its last good row."""
    name = "../augmented_steam/augmented_app-620.json"
    put(archive, Kind.AUGMENTED_APP, "620", "", recorded(name), source=AUGMENTED_STEAM)
    load(archive, engine, countries=COUNTRIES)
    later = AT + timedelta(hours=1)
    put(archive, Kind.AUGMENTED_APP, "620", "", "{}", at=later, source=AUGMENTED_STEAM)

    report = load(archive, engine, countries=COUNTRIES)

    assert [(problem.kind, problem.key) for problem in report.malformed] == [
        ("augmented_app", "620")
    ]
    with engine.connect() as connection:
        stored = connection.execute(
            select(AugmentedApp.appid, AugmentedApp.hltb_story_minutes)
        ).all()
    assert [tuple(row) for row in stored] == [(620, 514)]


def test_a_newer_igdb_answer_replaces_the_row(archive: Archive, engine: Engine) -> None:
    """A later IGDB answer replaces the app's row; a load with nothing new keeps it."""

    def longer(answer: dict[str, object]) -> None:
        times = answer["game_time_to_beats"]
        assert isinstance(times, list)
        times[0]["normally"] = 36000

    name = "../igdb/igdb_app-620.json"
    put(archive, Kind.IGDB_APP, "620", "", recorded(name), source=IGDB)
    load(archive, engine, countries=COUNTRIES)
    later = changed(name, longer)
    put(archive, Kind.IGDB_APP, "620", "", later, at=AT + timedelta(hours=1), source=IGDB)

    load(archive, engine, countries=COUNTRIES)
    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        stored = connection.execute(select(IgdbApp.appid, IgdbApp.igdb_normally_minutes)).all()
    assert [tuple(row) for row in stored] == [(620, 600)]


def test_a_newer_igdb_answer_naming_no_game_deletes_the_row(
    archive: Archive, engine: Engine
) -> None:
    """Once IGDB no longer names a game for the app, the app's row goes."""
    put(archive, Kind.IGDB_APP, "620", "", recorded("../igdb/igdb_app-620.json"), source=IGDB)
    load(archive, engine, countries=COUNTRIES)
    later = AT + timedelta(hours=1)
    empty = '{"external_games": [], "game_time_to_beats": []}'
    put(archive, Kind.IGDB_APP, "620", "", empty, at=later, source=IGDB)

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        assert connection.execute(select(IgdbApp.appid)).all() == []


def test_a_malformed_igdb_answer_keeps_the_row(archive: Archive, engine: Engine) -> None:
    """An answer missing a list is reported as malformed, and the app keeps its last good row."""
    name = "../igdb/igdb_app-620.json"
    put(archive, Kind.IGDB_APP, "620", "", recorded(name), source=IGDB)
    load(archive, engine, countries=COUNTRIES)
    later = AT + timedelta(hours=1)
    put(archive, Kind.IGDB_APP, "620", "", '{"external_games": []}', at=later, source=IGDB)

    report = load(archive, engine, countries=COUNTRIES)

    assert [(problem.kind, problem.key) for problem in report.malformed] == [("igdb_app", "620")]
    with engine.connect() as connection:
        stored = connection.execute(select(IgdbApp.appid, IgdbApp.igdb_normally_minutes)).all()
    assert [tuple(row) for row in stored] == [(620, 621)]


def itad_prices(engine: Engine) -> list[tuple[object, ...]]:
    """
    Read the stored IsThereAnyDeal rows.

    :param engine: The profile's database.
    :return: Each row's appid, country and best price.
    """
    with engine.connect() as connection:
        stored = connection.execute(
            select(ItadApp.appid, ItadApp.country, ItadApp.itad_best_price_amount_int)
        ).all()
    return [tuple(row) for row in stored]


def shop_prices(engine: Engine) -> list[tuple[object, ...]]:
    """
    Read what the shops ask, as stored.

    :param engine: The profile's database.
    :return: Each price's appid, shop and amount.
    """
    with engine.connect() as connection:
        stored = connection.execute(
            select(ItadShopPrice.appid, ItadShopPrice.shop, ItadShopPrice.price_amount_int)
        ).all()
    return [tuple(row) for row in stored]


def test_a_newer_itad_answer_replaces_the_row(archive: Archive, engine: Engine) -> None:
    """A later IsThereAnyDeal answer replaces the app's row; a load with nothing new keeps it."""

    def cheaper(answer: dict[str, object]) -> None:
        found = answer["prices"]
        assert isinstance(found, dict)
        found["deals"][0]["price"]["amountInt"] = 499

    name = "../itad/itad_app-620.json"
    put(archive, Kind.ITAD_APP, "620", "BR", recorded(name), source=ITAD)
    load(archive, engine, countries=COUNTRIES)
    later = changed(name, cheaper)
    put(archive, Kind.ITAD_APP, "620", "BR", later, at=AT + timedelta(hours=1), source=ITAD)

    load(archive, engine, countries=COUNTRIES)
    load(archive, engine, countries=COUNTRIES)

    assert itad_prices(engine) == [(620, "BR", 499)]


def test_a_shop_that_stops_selling_an_app_loses_its_price(
    archive: Archive, engine: Engine
) -> None:
    """A later answer replaces every shop's price of its app, and none of another app's."""

    def sold_no_more(answer: dict[str, object]) -> None:
        found = answer["prices"]
        assert isinstance(found, dict)
        found["deals"] = []

    name = "../itad/itad_app-620.json"
    for appid in ("620", "621"):
        put(archive, Kind.ITAD_APP, appid, "BR", recorded(name), source=ITAD)
    load(archive, engine, countries=COUNTRIES)
    later = changed(name, sold_no_more)
    put(archive, Kind.ITAD_APP, "620", "BR", later, at=AT + timedelta(hours=1), source=ITAD)

    load(archive, engine, countries=COUNTRIES)

    assert shop_prices(engine) == [(621, "Steam", 999)]
    assert itad_prices(engine) == [(620, "BR", None), (621, "BR", 999)]


def test_an_older_release_that_deletes_an_apps_row_stops_no_load(
    archive: Archive, engine: Engine
) -> None:
    """One still running doesn't know the shops' prices, and leaves them without the app's row."""
    name = "../itad/itad_app-620.json"
    put(archive, Kind.ITAD_APP, "620", "BR", recorded(name), source=ITAD)
    load(archive, engine, countries=COUNTRIES)
    assert engine.url.database is not None
    with closing(sqlite3.connect(engine.url.database)) as older:  # it checks no reference
        older.execute("DELETE FROM itad_app")
        older.commit()
    put(archive, Kind.ITAD_APP, "621", "BR", recorded(name), source=ITAD)

    load(archive, engine, countries=COUNTRIES)

    assert itad_prices(engine) == [(621, "BR", 999)]


def test_a_newer_itad_answer_naming_no_game_deletes_the_row(
    archive: Archive, engine: Engine
) -> None:
    """Once IsThereAnyDeal no longer names a game for the app, the app's row goes."""
    put(archive, Kind.ITAD_APP, "620", "BR", recorded("../itad/itad_app-620.json"), source=ITAD)
    load(archive, engine, countries=COUNTRIES)
    later = AT + timedelta(hours=1)
    empty = '{"game": null, "prices": null, "history_low": null}'
    put(archive, Kind.ITAD_APP, "620", "BR", empty, at=later, source=ITAD)

    load(archive, engine, countries=COUNTRIES)

    assert itad_prices(engine) == []


def test_a_malformed_itad_answer_keeps_the_rows(archive: Archive, engine: Engine) -> None:
    """An answer missing a key is reported as malformed, and the app keeps its last good rows."""
    put(archive, Kind.ITAD_APP, "620", "BR", recorded("../itad/itad_app-620.json"), source=ITAD)
    load(archive, engine, countries=COUNTRIES)
    later = AT + timedelta(hours=1)
    put(
        archive,
        Kind.ITAD_APP,
        "620",
        "BR",
        '{"game": null, "prices": null}',
        at=later,
        source=ITAD,
    )

    report = load(archive, engine, countries=COUNTRIES)

    assert [(problem.kind, problem.key) for problem in report.malformed] == [("itad_app", "620")]
    assert itad_prices(engine) == [(620, "BR", 999)]
    assert shop_prices(engine) == [(620, "Steam", 999)]


def test_an_itad_answer_in_two_currencies_keeps_the_rows(archive: Archive, engine: Engine) -> None:
    """Prices in two currencies make the answer malformed, and the app keeps its last good rows."""

    def euros(answer: dict[str, object]) -> None:
        found = answer["prices"]
        assert isinstance(found, dict)
        found["deals"][0]["price"]["currency"] = "EUR"

    name = "../itad/itad_app-620.json"
    put(archive, Kind.ITAD_APP, "620", "BR", recorded(name), source=ITAD)
    load(archive, engine, countries=COUNTRIES)
    later = changed(name, euros)
    put(archive, Kind.ITAD_APP, "620", "BR", later, at=AT + timedelta(hours=1), source=ITAD)

    report = load(archive, engine, countries=COUNTRIES)

    assert [(problem.kind, problem.key) for problem in report.malformed] == [("itad_app", "620")]
    assert itad_prices(engine) == [(620, "BR", 999)]
    assert shop_prices(engine) == [(620, "Steam", 999)]


def test_two_apps_naming_one_game_each_get_a_row(archive: Archive, engine: Engine) -> None:
    """Two appids IsThereAnyDeal names one game for, as a game sold twice, each get a row."""
    for appid in ("620", "621"):
        put(
            archive, Kind.ITAD_APP, appid, "BR", recorded("../itad/itad_app-620.json"), source=ITAD
        )

    load(archive, engine, countries=COUNTRIES)

    assert itad_prices(engine) == [(620, "BR", 999), (621, "BR", 999)]


def wishlisted(engine: Engine) -> list[tuple[int, int]]:
    """
    Read the wishlist in its order.

    :param engine: The profile database.
    :return: Each app with its position.
    """
    query = select(WishlistItem.appid, WishlistItem.position).order_by(WishlistItem.position)
    with engine.connect() as connection:
        return [(row.appid, row.position) for row in connection.execute(query)]


def test_a_reordered_wishlist_replaces_the_old_one(archive: Archive, engine: Engine) -> None:
    """Two apps swapping places on Steam swap places here, with no clash of positions."""

    def swapped(answer: dict[str, object]) -> None:
        response = answer["response"]
        assert isinstance(response, dict)
        items = response["items"]
        assert isinstance(items, list)
        items[0], items[1] = items[1], items[0]

    steamid = "76561197960287930"
    put(archive, Kind.WISHLIST, steamid, "", recorded("wishlist.json"))
    load(archive, engine, countries=COUNTRIES)
    assert wishlisted(engine) == [(620, 1), (400, 2), (70, 3)]
    newer = changed("wishlist.json", swapped)
    put(archive, Kind.WISHLIST, steamid, "", newer, at=AT + timedelta(hours=1))

    load(archive, engine, countries=COUNTRIES)

    assert wishlisted(engine) == [(400, 1), (620, 2), (70, 3)]


def test_followed_apps_are_replaced(archive: Archive, engine: Engine) -> None:
    """The followed apps are the latest answer's."""
    steamid = "76561197960287930"
    put(archive, Kind.FOLLOWED_APPS, steamid, "", recorded("followed_apps.json"))
    load(archive, engine, countries=COUNTRIES)
    fewer = '{"response":{"appids":[400]}}'
    put(archive, Kind.FOLLOWED_APPS, steamid, "", fewer, at=AT + timedelta(hours=1))

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        assert connection.scalars(select(FollowedApp.appid)).all() == [400]


def test_reports_read_what_was_loaded(archive: Archive, engine: Engine) -> None:
    """v_games shows the home price and exact counts, and no price for a fallback store's app."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.APP_REVIEWS, "620:0", "", recorded("app_reviews-620-0.json"))
    put(archive, Kind.STORE_ITEM, "19500", "BR", recorded("store_item/19500-BR.json"))
    put(archive, Kind.STORE_ITEM, "19500", "US", recorded("store_item/19500-US.json"))
    load(archive, engine, countries=COUNTRIES)

    create_views(engine, home_country="BR")

    best = json.loads(recorded("store_item/620-BR.json"))["best_purchase_option"]
    cents = int(best.get("original_price_in_cents") or best["final_price_in_cents"])
    query = "SELECT appid, price, positive, counts_exact FROM v_games"
    with engine.connect() as connection:
        games = {row.appid: row for row in connection.exec_driver_sql(query)}
    assert (games[620].price, games[620].positive, games[620].counts_exact) == (
        cents / 100,
        387851,
        1,
    )
    assert games[19500].price is None


def test_malformed_answers_of_every_kind_are_skipped(archive: Archive, engine: Engine) -> None:
    """A broken answer of any kind is named and skipped, and the rest of the load goes on."""
    nameless = '{"620": {"success": true, "data": {"genres": [{"description": "Action"}]}}}'
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.LISTING, "", "BR", '{"appids": [620,')
    put(archive, Kind.CURRENT_PLAYERS, "620", "", '{"response":')
    put(archive, Kind.APP_REVIEWS, "620:0", "", "{")
    put(archive, Kind.REVIEW_HISTOGRAM, "620", "", "{")
    put(archive, Kind.WISHLIST, "1", "", '{"response": {"items": [{"appid": "x"}]}}')
    put(archive, Kind.APP_GENRES, "620", "", nameless)
    countless = '{"positive": "5"}'
    put(archive, Kind.REVIEW_TOTALS, "620", "", countless, at=AT + MONTH, source=KAGGLE)
    put(archive, Kind.AUGMENTED_APP, "620", "", '{"hltb":', source=AUGMENTED_STEAM)
    put(archive, Kind.APPLIED_TAGS, "620", "", "{}")
    put(archive, Kind.LICENSES, "1", "", '{"licenses": [{"package_id": "x"}]}')
    put(archive, Kind.PACKAGE_INFO, "5", "", "{}")
    put(archive, Kind.APP_INFO, "620", "", "{}")
    put(archive, Kind.LIBRARY_COLLECTIONS, "1", "", '{"entries": [{}]}')

    report = load(archive, engine, countries=COUNTRIES)

    reasons = {problem.kind: problem.reason for problem in report.malformed}
    assert reasons.keys() == {
        "listing",
        "current_players",
        "app_reviews",
        "review_histogram",
        "wishlist",
        "app_genres",
        "review_totals",
        "augmented_app",
        "applied_tags",
        "licenses",
        "package_info",
        "app_info",
        "library_collections",
    }
    assert reasons["library_collections"] == "entries.0: value_error"
    assert named(engine)[620] == ("Portal 2", "BR", 1)
    assert wishlisted(engine) == []
    estimate = totals(engine, 620)
    assert estimate is not None
    assert estimate[2] is False


@pytest.mark.parametrize(
    ("kind", "key", "country", "body", "reason"),
    [
        (
            Kind.CURRENT_PLAYERS,
            "620",
            "",
            {"response": {"player_count": 2**63, "result": 1}},
            "response.player_count: less_than",
        ),
        (
            Kind.APP_REVIEWS,
            "620:0",
            "",
            {
                "response": {
                    "query_summary": {
                        "review_score": 2**63,
                        "total_positive": 2**63,
                        "total_negative": 2**63,
                    }
                }
            },
            (
                "response.query_summary.review_score: less_than;"
                " response.query_summary.total_positive: less_than;"
                " response.query_summary.total_negative: less_than"
            ),
        ),
        (
            Kind.REVIEW_TOTALS,
            "620",
            "",
            {"positive": 2**63, "negative": 2**63},
            "positive: less_than; negative: less_than",
        ),
        (
            Kind.STORE_ITEM,
            "620",
            "BR",
            {
                "id": 620,
                "basic_info": {
                    "publishers": [{"name": "Valve", "creator_clan_account_id": 2**63}]
                },
            },
            "basic_info.publishers.0.creator_clan_account_id: less_than",
        ),
        (
            Kind.REVIEW_HISTOGRAM,
            "620",
            "",
            {"success": 1, "results": {"start_date": 1_700_000_000_000}},
            "1700000000000 seconds from 1970 is no date",
        ),
    ],
    ids=["players", "review counts", "imported review counts", "a creator", "a date"],
)
def test_a_number_no_row_can_hold_is_its_answers_fault(  # the answer, and what the load says of it
    archive: Archive,
    engine: Engine,
    *,
    kind: Kind,
    key: str,
    country: str,
    body: Mapping[str, object],
    reason: str,
) -> None:
    """The load names the answer and goes on: one that failed would fail again at each opening."""
    put(archive, kind, key, country, json.dumps(body))
    put(archive, Kind.CURRENT_PLAYERS, "570", "", recorded("current_players-570.json"))

    report = load(archive, engine, countries=COUNTRIES)

    assert [(problem.key, problem.reason) for problem in report.malformed] == [(key, reason)]
    assert dict(pairs(engine, App.appid, App.current_players))[570] is not None


def test_an_unchanged_listing_or_figure_writes_nothing_new(
    archive: Archive, engine: Engine
) -> None:
    """A listing fetched again with the same apps, or a figure whose app didn't change, stays."""
    put(archive, Kind.STORE_ITEM, "570", "BR", recorded("store_item/570-BR.json"))
    put(archive, Kind.CURRENT_PLAYERS, "570", "", recorded("current_players-570.json"))
    put(archive, Kind.LISTING, "", "BR", listing(570))
    load(archive, engine, countries=COUNTRIES)
    later = AT + timedelta(hours=1)
    put(archive, Kind.LISTING, "", "BR", listing(570), at=later)
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"), at=later)

    report = load(archive, engine, countries=COUNTRIES)

    assert listed(engine)[570] is True
    assert report.loaded["app"] >= 1
    with engine.connect() as connection:
        assert connection.scalar(select(App.current_players).where(App.appid == 570)) == 820992


def test_a_loader_bug_fails_the_load(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A bug in the loader stops the load instead of passing for Steam's malformed answer."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))

    def broken(*_args: object, **_kwargs: object) -> Described:
        message = "a bug in the loader"
        raise ValueError(message)

    monkeypatch.setattr(loader, "describe", broken)

    with pytest.raises(ValueError, match="a bug in the loader"):
        load(archive, engine, countries=COUNTRIES)


def test_a_malformed_short_record_is_skipped(archive: Archive, engine: Engine) -> None:
    """A short record missing a value its rows need is reported, and the load goes on."""

    def broken_record(answer: dict[str, object]) -> None:
        included = answer["included_items"]
        assert isinstance(included, dict)
        apps = included["included_apps"]
        assert isinstance(apps, list)
        apps[0]["best_purchase_option"] = {"purchase_option_name": "Nothing to buy"}

    put(archive, Kind.STORE_ITEM, "620", "BR", changed("store_item/620-BR.json", broken_record))

    report = load(archive, engine, countries=COUNTRIES)

    assert [problem.key for problem in report.malformed] == ["620"]
    assert "neither a package nor a bundle" in report.malformed[0].reason
    assert named(engine)[620] == ("Portal 2", "BR", 1)
    assert named(engine)[400][0] == "Portal"


def test_a_failure_midway_raises_it_and_leaves_the_engine_clean(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure with apps still to read raises itself; foreign keys are on and loads go on."""
    for appid, name in ((620, "620-BR"), (570, "570-BR"), (546560, "546560-BR")):
        put(archive, Kind.STORE_ITEM, str(appid), "BR", recorded(f"store_item/{name}.json"))

    def crashing(*_args: object, **_kwargs: object) -> Described:
        message = "a crash on the first app"
        raise RuntimeError(message)

    monkeypatch.setattr(loader, "LOAD_BATCH", 1)
    monkeypatch.setattr(loader, "describe", crashing)
    with pytest.raises(RuntimeError, match="a crash on the first app"):
        load(archive, engine, countries=COUNTRIES)
    with engine.connect() as connection:
        assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar() == 1
    monkeypatch.setattr(loader, "describe", store_item.describe)

    load(archive, engine, countries=COUNTRIES)

    assert {620, 570, 546560} <= named(engine).keys()


def test_an_unreadable_listing_changes_no_app(
    archive: Archive, engine: Engine, tmp_path: Path
) -> None:
    """A listing that can't be read says nothing about which apps are listed."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.LISTING, "", "BR", listing(620))
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.LISTING, "", "BR", listing(620), at=AT + timedelta(hours=1))
    damage(tmp_path / "archive.sqlite", "")

    report = load(archive, engine, countries=COUNTRIES)

    assert listed(engine)[620] is True
    assert [problem.kind for problem in report.malformed] == ["listing"]


def test_an_unreadable_listing_is_reported_once(
    archive: Archive, engine: Engine, tmp_path: Path
) -> None:
    """A listing that can't be read is reported by the load that reads it, not by later ones."""
    put(archive, Kind.LISTING, "", "BR", listing(620))
    damage(tmp_path / "archive.sqlite", "")
    first = load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.CURRENT_PLAYERS, "570", "", recorded("current_players-570.json"))

    second = load(archive, engine, countries=COUNTRIES)

    assert [problem.kind for problem in first.malformed] == ["listing"]
    assert not second.malformed


def test_new_countries_rebuild_the_tables(archive: Archive, engine: Engine) -> None:
    """A load that finds other countries than the tables reflect ranks every app again."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    put(archive, Kind.STORE_ITEM, "620", "US", recorded("store_item/620-US.json"))
    load(archive, engine, countries=("BR", "US"))
    assert named(engine)[620] == ("Portal 2", "BR", 1)

    load(archive, engine, countries=("US", "BR"))

    assert named(engine)[620] == ("Portal 2", "US", 1)


def test_gaps_are_written_in_batches(
    archive: Archive, engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Short records are written a batch at a time, never all held at once."""
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    sizes: list[int] = []
    apps = writing.Writer.apps

    def counted(writer: writing.Writer, batch: Sequence[tuple[Described, str, str]]) -> None:
        sizes.append(len(batch))
        apps(writer, batch)

    monkeypatch.setattr(loader, "LOAD_BATCH", 2)
    monkeypatch.setattr(writing.Writer, "apps", counted)

    load(archive, engine, countries=COUNTRIES)

    assert len(sizes) > 2
    assert max(sizes) <= 2


STEAMID: Final = "76561197960287930"
"""The account every recorded answer is sanitized to."""
ACCOUNT_TABLES: Final = (
    OwnedGame,
    Playtime,
    AchievementProgress,
    GameNote,
    PrivateApp,
    IgnoredApp,
    WishlistCategory,
    WishlistItemCategory,
    AppliedTag,
    LibraryCollectionApp,
)
"""The tables only what is the account's own fills: its signed-in answers, and Steam's client."""


def put_items(archive: Archive, kind: Kind, name: str, field: str) -> None:
    """
    Archive a recorded answer one item at a time, keyed by appid, as the sync archives it.

    :param archive: The archive.
    :param kind: What each item is.
    :param name: The recorded answer, under ``account/``.
    :param field: The list in its response object.
    """
    for item in json.loads(recorded(f"account/{name}.json"))["response"][field]:
        put(archive, kind, str(item["appid"]), "", json.dumps(item))


def signed_in(archive: Archive) -> None:
    """
    Archive every recorded answer of a signed-in account, its wishlist and library collections.

    :param archive: The archive.
    """
    put(archive, Kind.WISHLIST, STEAMID, "", recorded("wishlist.json"))
    for kind in (
        Kind.OWNED_GAMES,
        Kind.LAST_PLAYED_TIMES,
        Kind.PRIVATE_APPS,
        Kind.STORE_USERDATA,
        Kind.WISHLIST_CATEGORIES,
        Kind.GAMES_WITH_NOTES,
        Kind.LIBRARY_COLLECTIONS,
    ):
        put(archive, kind, STEAMID, "", recorded(f"account/{kind}.json"))
    put_items(archive, Kind.WISHLIST_ITEM_CATEGORIES, "wishlist_sorted_filtered", "items")
    put_items(archive, Kind.ACHIEVEMENT_PROGRESS, "achievement_progress", "achievement_progress")
    put(archive, Kind.GAME_NOTES, "620", "", recorded("account/game_notes.json"))
    put(archive, Kind.APPLIED_TAGS, "620", "", recorded("account/applied_tags.json"))


def sorted_values(engine: Engine, values: InstrumentedAttribute[object]) -> list[object]:
    """
    Read one column of a table, sorted.

    :param engine: The profile database.
    :param values: The column.
    :return: Its values, in order.
    """
    with engine.connect() as connection:
        return list(connection.scalars(select(values).order_by(values)))


def account_rows(engine: Engine) -> dict[str, list[tuple[object, ...]]]:
    """
    Read every row of the signed-in account's tables.

    :param engine: The profile database.
    :return: Each table's rows, sorted.
    """
    with engine.connect() as connection:
        return {
            table.__tablename__: sorted(
                tuple(row) for row in connection.execute(select(table)).all()
            )
            for table in ACCOUNT_TABLES
        }


def test_a_signed_in_account_loads_with_nothing_unknown(archive: Archive, engine: Engine) -> None:
    """Every recorded answer of a signed-in account loads, and nothing is left unknown."""
    signed_in(archive)

    report = load(archive, engine, countries=COUNTRIES)

    assert report.unknown == Counter()
    assert not +report.mismatches
    assert not report.malformed
    assert {name: len(rows) for name, rows in account_rows(engine).items()} == {
        "owned_game": 3,
        "playtime": 3,
        "achievement_progress": 2,
        "game_note": 1,
        "private_app": 1,
        "ignored_app": 3,
        "wishlist_category": 2,
        "wishlist_item_category": 3,
        "applied_tag": 2,
        "library_collection_app": 3,
    }


def test_a_rebuild_gives_the_same_rows(archive: Archive, engine: Engine) -> None:
    """Loading the signed-in account's answers again from scratch changes nothing."""
    signed_in(archive)
    load(archive, engine, countries=COUNTRIES)
    loaded = account_rows(engine)
    assert all(loaded.values())

    rebuild(archive, engine, countries=COUNTRIES)

    assert account_rows(engine) == loaded


LATER: Final = AT + timedelta(hours=1)
"""When a newer answer arrived."""


def collections(*values: Mapping[str, object]) -> str:
    """
    Write library collections as the archive keeps them.

    :param values: What each one holds.
    :return: The answer's text.
    """
    return json.dumps({"entries": [{"value": json.dumps(value)} for value in values]})


@pytest.mark.parametrize(
    ("kind", "key", "newer", "values", "before", "after"),
    [
        (
            Kind.OWNED_GAMES,
            STEAMID,
            '{"response": {"game_count": 1, "games": [{"appid": 570}]}}',
            OwnedGame.appid,
            [570, 620, 108600],
            [570],
        ),
        (
            Kind.LAST_PLAYED_TIMES,
            STEAMID,
            '{"response": {"games": [{"appid": 1172470, "playtime_forever": 50}]}}',
            Playtime.playtime_forever,
            [30, 45, 1260],
            [30, 50, 1260],
        ),
        (
            Kind.PRIVATE_APPS,
            STEAMID,
            '{"response": {"private_apps": {"appids": [570]}}}',
            PrivateApp.appid,
            [108600],
            [570],
        ),
        (
            Kind.STORE_USERDATA,
            STEAMID,
            '{"rgOwnedApps": [570], "rgIgnoredApps": {"70": 0}}',
            IgnoredApp.appid,
            [492140, 1172470, 2073850],
            [70],
        ),
        (
            Kind.WISHLIST_CATEGORIES,
            STEAMID,
            '{"response": {"categories": [{"categoryid": "100001", "name": "Renamed"}]}}',
            WishlistCategory.name,
            ["Category 1", "Category 2"],
            ["Renamed"],
        ),
        (
            Kind.WISHLIST_ITEM_CATEGORIES,
            "400",
            '{"appid": 400, "category_ids": ["100002"]}',
            WishlistItemCategory.categoryid,
            [100001, 100001, 100002],
            [100001, 100002, 100002],
        ),
        (
            Kind.ACHIEVEMENT_PROGRESS,
            "620",
            '{"appid": 620, "unlocked": 31, "total": 51}',
            AchievementProgress.unlocked,
            [0, 30],
            [0, 31],
        ),
        (
            Kind.GAME_NOTES,
            "620",
            '{"response": {"notes": [{"id": "note-1", "appid": 620, "title": "Renamed"}]}}',
            GameNote.title,
            ["A note"],
            ["Renamed"],
        ),
        (
            Kind.APPLIED_TAGS,
            "620",
            '{"user_tags": []}',
            AppliedTag.tagid,
            [21, 1664],
            [],
        ),
        (
            Kind.LIBRARY_COLLECTIONS,
            STEAMID,
            collections({"id": "uc-AAAAAAAAAAAA", "name": "Together", "added": [620]}),
            LibraryCollectionApp.collection,
            ["Co-op", "Co-op", "Favorites"],
            ["Together"],
        ),
    ],
)
@pytest.mark.parametrize("malformed", [False, True], ids=["replaced", "malformed"])
def test_a_newer_answer_replaces_its_rows_and_a_malformed_one_keeps_them(
    archive: Archive,
    engine: Engine,
    *,
    kind: Kind,
    key: str,
    newer: str,
    values: InstrumentedAttribute[object],
    before: list[object],
    after: list[object],
    malformed: bool,
) -> None:
    """A signed-in list follows its latest answer; one that can't be read changes nothing."""
    signed_in(archive)
    load(archive, engine, countries=COUNTRIES)
    assert sorted_values(engine, values) == before
    put(archive, kind, key, "", "{" if malformed else newer, at=LATER)

    report = load(archive, engine, countries=COUNTRIES)

    assert sorted_values(engine, values) == (before if malformed else after)
    assert [problem.kind for problem in report.malformed] == ([str(kind)] if malformed else [])


def test_a_collection_can_hold_any_id(archive: Archive, engine: Engine) -> None:
    """An app nothing describes gets a blank row, and an id that is no app's gets none."""
    added = [620, 620, 99, 0, -1, 2**31, 2**70]
    body = collections({"id": "favorite", "name": "Favorites", "added": added})
    put(archive, Kind.LIBRARY_COLLECTIONS, STEAMID, "", body)

    report = load(archive, engine, countries=COUNTRIES)

    assert sorted_values(engine, LibraryCollectionApp.appid) == [99, 620]
    assert sorted_values(engine, App.appid) == [99, 620]
    assert not report.malformed


def test_an_app_leaving_the_library_loses_its_achievements(
    archive: Archive, engine: Engine
) -> None:
    """Achievement progress counts only while the latest library lists its app."""
    signed_in(archive)
    load(archive, engine, countries=COUNTRIES)
    fewer = '{"response": {"game_count": 1, "games": [{"appid": 620}]}}'
    put(archive, Kind.OWNED_GAMES, STEAMID, "", fewer, at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert sorted_values(engine, AchievementProgress.appid) == [620]


def test_a_rejected_library_keeps_achievement_progress(archive: Archive, engine: Engine) -> None:
    """A library answer whose rows can't be built leaves the library, and its achievements."""
    signed_in(archive)
    load(archive, engine, countries=COUNTRIES)
    before = sorted_values(engine, AchievementProgress.appid)
    broken = '{"response": {"game_count": 2, "games": [{"appid": 620}, {"name": "no appid"}]}}'
    put(archive, Kind.OWNED_GAMES, STEAMID, "", broken, at=LATER)

    report = load(archive, engine, countries=COUNTRIES)

    assert [problem.kind for problem in report.malformed] == ["owned_games"]
    assert len(before) > 1
    assert sorted_values(engine, AchievementProgress.appid) == before


def test_a_game_whose_notes_were_deleted_loses_them(archive: Archive, engine: Engine) -> None:
    """A game the latest notes list leaves out has no notes, though its old answer stays."""
    signed_in(archive)
    load(archive, engine, countries=COUNTRIES)
    assert sorted_values(engine, GameNote.note_id) == ["note-1"]
    put(archive, Kind.GAMES_WITH_NOTES, STEAMID, "", '{"response": {}}', at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert not sorted_values(engine, GameNote.note_id)


def test_memberships_follow_the_wishlist(archive: Archive, engine: Engine) -> None:
    """
    An app leaving the wishlist leaves its categories too, so no reference dangles.

    Its last membership answer stays in the archive, which contradicts nothing.
    """
    signed_in(archive)
    load(archive, engine, countries=COUNTRIES)
    fewer = '{"response": {"items": [{"appid": 400}, {"appid": 70}]}}'
    counts = (
        '{"response": {"categories": [{"categoryid": "100001", "name": "Category 1",'
        ' "item_count": 1}, {"categoryid": "100002", "name": "Category 2", "item_count": 0}]}}'
    )
    put(archive, Kind.WISHLIST, STEAMID, "", fewer, at=LATER)
    put(archive, Kind.WISHLIST_CATEGORIES, STEAMID, "", counts, at=LATER)
    put(
        archive,
        Kind.WISHLIST_ITEM_CATEGORIES,
        "400",
        "",
        '{"appid": 400, "category_ids": ["100001"]}',
        at=LATER,
    )
    put(archive, Kind.WISHLIST_ITEM_CATEGORIES, "70", "", '{"appid": 70}', at=LATER)

    report = load(archive, engine, countries=COUNTRIES)

    assert sorted_values(engine, WishlistItemCategory.appid) == [400]
    assert not +report.mismatches


def test_a_malformed_category_list_keeps_the_categories_but_follows_the_wishlist(
    archive: Archive, engine: Engine
) -> None:
    """With the categories unreadable, an app leaving the wishlist still leaves its categories."""
    signed_in(archive)
    load(archive, engine, countries=COUNTRIES)
    put(archive, Kind.WISHLIST_CATEGORIES, STEAMID, "", "{", at=LATER)
    put(archive, Kind.WISHLIST, STEAMID, "", '{"response": {"items": [{"appid": 400}]}}', at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert sorted_values(engine, WishlistCategory.categoryid) == [100001, 100002]
    assert sorted_values(engine, WishlistItemCategory.appid) == [400]


def test_a_signed_in_answer_without_its_list_loads_alone(archive: Archive, engine: Engine) -> None:
    """Play dates load without a library; a game's answers without their list load nothing."""
    put(archive, Kind.LAST_PLAYED_TIMES, STEAMID, "", recorded("account/last_played_times.json"))
    put_items(archive, Kind.WISHLIST_ITEM_CATEGORIES, "wishlist_sorted_filtered", "items")
    put_items(archive, Kind.ACHIEVEMENT_PROGRESS, "achievement_progress", "achievement_progress")
    put(archive, Kind.GAME_NOTES, "620", "", recorded("account/game_notes.json"))

    report = load(archive, engine, countries=COUNTRIES)

    assert {name: len(rows) for name, rows in account_rows(engine).items() if rows} == {
        "playtime": 2
    }
    assert not report.malformed


def test_a_library_game_the_loader_cant_store_is_malformed(
    archive: Archive, engine: Engine
) -> None:
    """A game without its appid makes the library malformed, and the tables stay as they were."""
    signed_in(archive)
    load(archive, engine, countries=COUNTRIES)
    nameless = '{"response": {"games": [{"name": "No appid"}]}}'
    put(archive, Kind.OWNED_GAMES, STEAMID, "", nameless, at=LATER)

    report = load(archive, engine, countries=COUNTRIES)

    assert [(problem.kind, problem.reason) for problem in report.malformed] == [
        ("owned_games", "owned_game needs appid")
    ]
    assert sorted_values(engine, OwnedGame.appid) == [570, 620, 108600]


TOKEN: Final = 1234567890123456789
"""A package's access token, which a column of numbers could hold."""


def put_licenses(archive: Archive, *packageids: int, at: datetime = AT) -> None:
    r"""
    Archive the account's licenses, as the run that logs on does.

    :param archive: The archive.
    :param \*packageids: The package each license is for, in Steam's order.
    :param at: When they arrived.
    """
    sent = CMsgClientLicenseList(
        licenses=[
            CMsgClientLicenseList.License(package_id=packageid, access_token=TOKEN)
            for packageid in packageids
        ]
    )
    put(archive, Kind.LICENSES, STEAMID, "", licenses_answer(int(STEAMID), sent).body, at=at)


def put_package(archive: Archive, packageid: int, held: bytes, *, at: datetime = AT) -> None:
    """
    Archive what a package holds.

    :param archive: The archive.
    :param packageid: The package.
    :param held: Its contents, packed as Steam packs them.
    :param at: When they arrived.
    """
    put(archive, Kind.PACKAGE_INFO, str(packageid), "", archived(packageid, held), at=at)


def pairs(
    engine: Engine, first: InstrumentedAttribute[object], second: InstrumentedAttribute[object]
) -> list[tuple[object, object]]:
    """
    Read two columns of a table, sorted.

    :param engine: The profile database.
    :param first: The first column.
    :param second: The second.
    :return: Both values of each row, in order.
    """
    with engine.connect() as connection:
        rows = connection.execute(select(first, second).order_by(first, second))
        return [(row[0], row[1]) for row in rows]


def test_the_licenses_and_their_packages_load(archive: Archive, engine: Engine) -> None:
    """A package licensed twice is one row with its apps, and one not asked about yet is blank."""
    put_licenses(archive, 17906, 17906, 5)
    put_package(archive, 17906, contents(17906, 90, 205))

    report = load(archive, engine, countries=COUNTRIES)

    assert pairs(engine, License.position, License.packageid) == [(0, 17906), (1, 17906), (2, 5)]
    assert pairs(engine, Package.packageid, Package.change_number) == [(5, None), (17906, 7)]
    assert pairs(engine, PackageApp.packageid, PackageApp.appid) == [(17906, 90), (17906, 205)]
    assert report.unknown == Counter()
    assert not +report.mismatches
    assert not report.malformed
    assert report.blank_parents["package"] == 1


def test_a_package_told_of_later_fills_its_blank_row(archive: Archive, engine: Engine) -> None:
    """The licenses load as they come, before Steam is asked what their packages hold."""
    put_licenses(archive, 17906)
    load(archive, engine, countries=COUNTRIES)
    assert pairs(engine, Package.packageid, Package.change_number) == [(17906, None)]
    put_package(archive, 17906, contents(17906, 90), at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert pairs(engine, Package.packageid, Package.change_number) == [(17906, 7)]
    assert pairs(engine, License.position, License.packageid) == [(0, 17906)]


def test_an_app_only_a_package_names_has_a_blank_row(archive: Archive, engine: Engine) -> None:
    """The app of a license is in the database, even when no answer of the store describes it."""
    put_package(archive, 17906, contents(17906, 205))

    load(archive, engine, countries=COUNTRIES)

    assert pairs(engine, App.appid, App.name) == [(205, None)]


def test_a_packages_apps_are_replaced_alone(archive: Archive, engine: Engine) -> None:
    """An app that leaves a package leaves that one alone, whichever others hold it."""
    put_package(archive, 17906, contents(17906, 90, 205))
    put_package(archive, 5, contents(5, 90))
    load(archive, engine, countries=COUNTRIES)
    put_package(archive, 17906, contents(17906, 205), at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert pairs(engine, PackageApp.packageid, PackageApp.appid) == [(5, 90), (17906, 205)]


@pytest.mark.parametrize(
    ("held", "reason"),
    [
        (contents(17906, 205)[:-1], "its KeyValues end early"),
        (contents(17906, 205, status="soon"), "status: int_parsing"),
        (contents(17906, 205, status=2**63), "package.status is too large for SQLite"),
    ],
    ids=["cut short", "a text for a number", "a number too large"],
)
def test_a_package_that_cant_be_read_keeps_its_rows(
    archive: Archive, engine: Engine, held: bytes, reason: str
) -> None:
    """Its answer is named, what it held before stays, and the other packages load."""
    put_package(archive, 17906, contents(17906, 90))
    load(archive, engine, countries=COUNTRIES)
    put_package(archive, 17906, held, at=LATER)
    put_package(archive, 5, contents(5, 205), at=LATER)

    report = load(archive, engine, countries=COUNTRIES)

    assert pairs(engine, PackageApp.packageid, PackageApp.appid) == [(5, 205), (17906, 90)]
    assert [(problem.key, problem.reason) for problem in report.malformed] == [("17906", reason)]


def test_a_license_steam_no_longer_lists_goes(archive: Archive, engine: Engine) -> None:
    """The licenses follow the latest list, and a package without one keeps what it holds."""
    put_licenses(archive, 17906, 5)
    put_package(archive, 17906, contents(17906, 90))
    load(archive, engine, countries=COUNTRIES)
    put_licenses(archive, 5, at=LATER)

    load(archive, engine, countries=COUNTRIES)

    assert pairs(engine, License.position, License.packageid) == [(0, 5)]
    assert pairs(engine, PackageApp.packageid, PackageApp.appid) == [(17906, 90)]


def test_no_table_holds_a_packages_token(archive: Archive, engine: Engine) -> None:
    """A package's access token stays in the archive, so nothing made of the database has it."""
    put_licenses(archive, 17906)
    put_package(archive, 17906, contents(17906, 90))

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        database = connection.connection.driver_connection
        assert database is not None
        dump = "\n".join(database.iterdump())
    assert "17906" in dump
    assert str(TOKEN) not in dump


def put_app_info(
    archive: Archive, appid: int, name: str, size: object, *, at: datetime = AT
) -> None:
    """
    Archive what Steam tells its client of an app, with one depot.

    :param archive: The archive.
    :param appid: The app.
    :param name: Its name.
    :param size: How many bytes the depot installs; it downloads 3.
    :param at: When it arrived.
    """
    depot = {"manifests": {"public": {"size": size, "download": 3}}}
    held = app_text(appid, common={"name": name, "type": "Game"}, depots={"621": depot})
    put(archive, Kind.APP_INFO, str(appid), "", archived_app(appid, held), at=at)


def test_app_info_loads(archive: Archive, engine: Engine) -> None:
    """An app has its row, and a blank one in the app table when nothing else describes it."""
    put_app_info(archive, 620, "Portal 2", 12)

    report = load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        (row,) = connection.execute(select(AppInfo.__table__)).mappings()
    assert {name: held for name, held in row.items() if name != "contents"} == {
        "appid": 620,
        "change_number": 7,
        "name": "Portal 2",
        "type": 0,
        "install_bytes": 12,
        "download_bytes": 3,
        "missing_token": False,
    }
    assert json.loads(row["contents"])["common"] == {"name": "Portal 2", "type": "Game"}
    assert pairs(engine, App.appid, App.name) == [(620, None)]
    assert report.unknown == Counter()
    assert not +report.mismatches
    assert not report.malformed


@pytest.mark.parametrize(
    ("size", "reason"),
    [
        ("big", "depots.621.manifests.public.size: int_parsing"),
        (2**63, "app_info.install_bytes is too large for SQLite"),
    ],
    ids=["a text for a number", "a number too large"],
)
def test_an_app_whose_contents_cant_be_read_keeps_its_row(
    archive: Archive, engine: Engine, size: object, reason: str
) -> None:
    """Its answer is named, what it told before stays, and the others replace theirs."""
    put_app_info(archive, 620, "Portal 2", 12)
    put_app_info(archive, 400, "Portal", 5)
    load(archive, engine, countries=COUNTRIES)
    put_app_info(archive, 620, "Portal 2", size, at=LATER)
    put_app_info(archive, 400, "Portal", 6, at=LATER)

    report = load(archive, engine, countries=COUNTRIES)

    assert pairs(engine, AppInfo.appid, AppInfo.install_bytes) == [(400, 6), (620, 12)]
    assert [(problem.key, problem.reason) for problem in report.malformed] == [("620", reason)]


def test_merge_adds_every_field() -> None:
    """Every field of a load's report, zeros included, is added up: one added later is too."""
    other = LoadReport()
    for each in fields(LoadReport):
        value = getattr(other, each.name)
        if isinstance(value, Counter):
            value.update({"x": 1, "y": 0})
        else:
            value.append(Malformed("steam", "store_item", "620", "BR", "damaged"))
    report = LoadReport()

    report.merge(other)

    assert report == other
    assert dict(report.mismatches) == {"x": 1, "y": 0}  # Counter's == reads a missing key as 0


def test_a_rebuild_keeps_the_write_log(archive: Archive, engine: Engine) -> None:
    """The log of Steam writes is the user's: no answer in the archive could bring it back."""
    with engine.begin() as connection:
        row = {
            "written_at": "2026-12-15 20:11:00",
            "action": "follow",
            "appid": 620,
            "outcome": "done",
        }
        connection.execute(insert(SteamWrite), [row])

    rebuild(archive, engine, countries=COUNTRIES)

    assert sorted_values(engine, SteamWrite.appid) == [620]


def test_a_broken_user_reference_doesnt_stop_a_load(archive: Archive, engine: Engine) -> None:
    """A load checks only the references of the tables it writes; db check checks the user's."""
    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys = OFF")  # as another tool may have it
        row = {"appid": 620, "tracking_status": "gone", "tracking_status_changed": "2026-12-08"}
        connection.execute(insert(TrackedApp), [row])
        connection.commit()
        connection.exec_driver_sql("PRAGMA foreign_keys = ON")
    put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))

    load(archive, engine, countries=COUNTRIES)

    with engine.connect() as connection:
        assert connection.scalars(select(App.name).where(App.appid == 620)).all() == ["Portal 2"]
        with pytest.raises(writing.ForeignKeyViolationError, match="tracked_app"):
            writing.check_foreign_keys(connection)
