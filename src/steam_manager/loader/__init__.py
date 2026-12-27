"""
The loader: the one path from archived answers to database rows (ADR 0002).

A load makes the Steam tables reflect the raw archive in one transaction. It reads every
answer's stamp, finds those fetched since the database last reflected them, and loads only
what they change: each app they describe is replaced in place, from its most complete answer,
and every other kind of answer fills the tables it owns.
"""

# pylint: disable=too-many-lines  # the load's steps share one transaction and what it learned

import itertools
from collections import Counter
from dataclasses import dataclass, field, fields
from datetime import datetime
from functools import partial
from operator import attrgetter
from typing import TYPE_CHECKING, Any, Final, cast

from pydantic import ValidationError
from sqlalchemy import (
    Column,
    MetaData,
    Table,
    Text,
    and_,
    bindparam,
    delete,
    insert,
    literal,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.sqlite import insert as upsert

from steam_manager.answers import Kind
from steam_manager.archive import CorruptAnswerError
from steam_manager.augmented_steam import AugmentedAppAnswer
from steam_manager.db.schema import SteamBase
from steam_manager.db.schema.account import (
    AppliedTag,
    FollowedApp,
    IgnoredApp,
    WishlistCategory,
    WishlistItem,
    WishlistItemCategory,
)
from steam_manager.db.schema.app_info import AppInfo
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.augmented import AugmentedApp
from steam_manager.db.schema.igdb import IgdbApp
from steam_manager.db.schema.itad import ItadApp, ItadShopPrice
from steam_manager.db.schema.library import (
    AchievementProgress,
    GameNote,
    OwnedGame,
    Playtime,
    PrivateApp,
)
from steam_manager.db.schema.licenses import License, PackageApp
from steam_manager.db.schema.lookups import StoreCategory
from steam_manager.db.schema.progress import LoadedAnswer, LoadedArchive, LoadedCountry
from steam_manager.db.schema.relations import AppRelated
from steam_manager.db.schema.reviews import (
    AppReviewHistogram,
    AppReviewSummary,
    AppReviewTotal,
    ReviewEvent,
    ReviewHistory,
)
from steam_manager.igdb import IgdbAppAnswer
from steam_manager.itad import ItadAppAnswer
from steam_manager.loader import (
    account,
    app_info,
    augmented,
    details,
    igdb,
    itad,
    keyvalues,
    library,
    licenses,
    lookups,
    media,
    offers,
    reviews,
    rows,
    store_item,
    write,
)
from steam_manager.loader.account import followed, ignored, wishlist
from steam_manager.loader.library import achievements, noted, notes, private
from steam_manager.loader.lookups import genres, languages, store_categories, tags
from steam_manager.loader.reviews import exact_totals, histogram, players, review_total
from steam_manager.loader.rows import Findings, MalformedAnswerError, Rows
from steam_manager.loader.store_item import describe
from steam_manager.loader.write import ForeignKeyViolationError, Writer, check_foreign_keys
from steam_manager.steam.models.account import (
    AchievementProgressItem,
    AppliedTagsAnswer,
    FollowedAppsAnswer,
    GameNotesAnswer,
    GamesWithNotesAnswer,
    LastPlayedTimesAnswer,
    OwnedGamesAnswer,
    PrivateAppsAnswer,
    StoreUserdataAnswer,
    WishlistAnswer,
    WishlistCategoriesAnswer,
    WishlistMembership,
)
from steam_manager.steam.models.app_info import AppInfoAnswer
from steam_manager.steam.models.licenses import LicensesAnswer, PackageInfo
from steam_manager.steam.models.listing import ListingAnswer
from steam_manager.steam.models.lookups import (
    AppDetailsGenresAnswer,
    StoreCategoriesAnswer,
    TagListAnswer,
)
from steam_manager.steam.models.reviews import (
    AppReviewsAnswer,
    CurrentPlayersAnswer,
    ReviewHistogramAnswer,
)
from steam_manager.steam.models.store_item import ReviewSummary, StoreItem
from steam_manager.steam.webapi import STEAM

# Lazy: kaggle.py imports load from here.
lazy from steam_manager.kaggle import ReviewTotalsAnswer

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Generator, Iterable, Mapping, Sequence
    from collections.abc import Set as AbstractSet

    from pydantic import BaseModel
    from sqlalchemy import ColumnElement, Connection, Engine, Row, Select

    from steam_manager.archive import Archive
    from steam_manager.loader.store_item import Described
    from steam_manager.steam.models.reviews import QuerySummary

# The docs list these, the submodules included; describe stays importable for the tests.
__all__ = [
    "LISTED_TYPES",
    "LOAD_BATCH",
    "ForeignKeyViolationError",
    "LoadReport",
    "Malformed",
    "account",
    "app_info",
    "augmented",
    "details",
    "igdb",
    "itad",
    "keyvalues",
    "library",
    "licenses",
    "load",
    "lookups",
    "media",
    "offers",
    "rebuild",
    "reviews",
    "rows",
    "store_item",
    "write",
]

LOAD_BATCH: Final = 500
"""Apps written at a time, inside the load's one transaction."""
STAMP_CHUNK: Final = 5000
"""Stamps copied into the database at a time."""
LISTED_TYPES: Final = frozenset({0, 2, 6})
"""The app types a listing covers: games, mods and software, what ``list_apps`` asks for."""

_FULL: Final = str(Kind.STORE_ITEM)
_LIGHT: Final = str(Kind.STORE_ITEM_LIGHT)
_NESTED: Final = "included_items.included_apps[]"
_IDENTITY: Final = ("source", "kind", "key", "country")
_LOADED: Final = cast("Table", LoadedAnswer.__table__)
_RANKED: Final = select(LoadedCountry.country).order_by(LoadedCountry.position)
_STAMP: Final = Table(
    "stamp",
    MetaData(),
    Column("source", Text, primary_key=True),
    Column("kind", Text, primary_key=True),
    Column("key", Text, primary_key=True),
    Column("country", Text, primary_key=True),
    Column("fetched_at", Text, nullable=False),
    prefixes=["TEMPORARY"],
    sqlite_with_rowid=False,
)
_SAME: Final = and_(*(_STAMP.c[name] == _LOADED.c[name] for name in _IDENTITY))

type StampRow = Row[*tuple[Any, ...]]
"""An archived answer's stamp, as the load's temporary table holds it."""


@dataclass(frozen=True, slots=True)
class Malformed:
    """An archived answer the load skipped, named without a word of what it holds."""

    source: str
    """Where it came from."""
    kind: str
    """What it is about."""
    key: str
    """What it is about within its kind."""
    country: str
    """The store country it was asked in, or ``""``."""
    reason: str
    """Why it was skipped: ``damaged``, or where and how it failed validation."""


@dataclass
class LoadReport:
    """What a load did, and what a healthy one leaves empty."""

    unknown: Counter[str] = field(default_factory=Counter)
    """
    Fields Steam sent that nothing stores, by path.

    A store item's paths start at its top; every other kind's start with the kind.
    """
    mismatches: Counter[str] = field(default_factory=Counter)
    """Values left out as derivable, with how often they didn't follow."""
    malformed: list[Malformed] = field(default_factory=list)
    """Answers skipped because they couldn't be read or didn't validate."""
    loaded: Counter[str] = field(default_factory=Counter)
    """Rows sent to the database, by table, rows a conflict left as they were included."""
    blank_parents: Counter[str] = field(default_factory=Counter)
    """
    Blank rows added for references to rows nothing describes yet, by table.

    A later batch of the same load may describe one: it is counted all the same.
    """

    def add(self, findings: Findings) -> None:
        """
        Count what one answer left out or contradicted.

        :param findings: Its findings.
        """
        self.unknown.update(findings.unknown)
        self.mismatches.update(findings.mismatches)

    def merge(self, other: LoadReport) -> None:
        """
        Add what another load did and found, as a sync adds up its loads.

        :param other: The other load's report.
        """
        for each in fields(self):
            mine, theirs = getattr(self, each.name), getattr(other, each.name)
            if isinstance(mine, Counter):
                mine.update(theirs)  # unlike +=, keeps a mismatch that always followed: 0
            else:
                mine.extend(theirs)


def load(archive: Archive, engine: Engine, *, countries: Sequence[str]) -> LoadReport:
    """
    Make the Steam tables reflect the archive, loading only what changed since the last load.

    When the archive's marker is the one the tables were loaded from, and the countries are the
    same, nothing changed and the load returns at once, without reading a stamp. A load that
    stops before it commits leaves the tables as they were, and the next one does its work too.
    A load that finds other countries than the tables were ranked for rebuilds them, in the
    same transaction.

    :param archive: The profile's raw archive.
    :param engine: The profile database, its Steam tables current.
    :param countries: The home country, then the fallback countries in order.
    :return: What the load did and found.
    :raise ValueError: When *countries* is empty.
    :raise RuntimeError: When SQLite kept foreign keys on, so rows couldn't load in any order.
    :raise ForeignKeyViolationError: When the load would leave a reference dangling; nothing
        is written.
    """
    return _load(archive, engine, countries, fresh=False)


def rebuild(archive: Archive, engine: Engine, *, countries: Sequence[str]) -> LoadReport:
    """
    Empty the Steam tables and load the whole archive again, in one transaction.

    :param archive: The profile's raw archive.
    :param engine: The profile database, its Steam tables current.
    :param countries: The home country, then the fallback countries in order.
    :return: What the rebuild did and found.
    :raise ValueError: When *countries* is empty.
    :raise RuntimeError: When SQLite kept foreign keys on, so rows couldn't load in any order.
    :raise ForeignKeyViolationError: When the rebuild would leave a reference dangling; nothing
        is written.
    """
    return _load(archive, engine, countries, fresh=True)


def _load(
    archive: Archive, engine: Engine, countries: Sequence[str], *, fresh: bool
) -> LoadReport:
    """
    Run a load, or a rebuild when *fresh*.

    :param archive: The profile's raw archive.
    :param engine: The profile database.
    :param countries: The home country, then the fallback countries in order.
    :param fresh: Whether to empty the Steam tables first; a change of countries implies it.
    :return: What it did and found.
    :raise ValueError: When *countries* is empty.
    :raise RuntimeError: When SQLite kept foreign keys on, or didn't turn them back on.
    :raise ForeignKeyViolationError: When it would leave a reference dangling.
    """
    if not countries:
        message = "a load needs the home country"
        raise ValueError(message)
    report = LoadReport()
    # Read before the stamps: an answer archived while they are copied changes the marker
    # again, so the next load runs and finds it.
    marker = archive.marker()
    with engine.connect() as connection:
        try:
            with connection.begin():
                # Reads begin no SQLite transaction, so foreign keys can still go off after them;
                # returning before they do leaves the connection as it came.
                ranked = list(connection.scalars(_RANKED))
                loaded = connection.execute(
                    select(LoadedArchive.archive_id, LoadedArchive.writes)
                ).one_or_none()
                if not fresh and ranked == list(countries) and loaded == marker:
                    return report
                _foreign_keys_off(connection)
                # The write lock now: a transaction that has read first fails at once, instead
                # of waiting, when another process is writing.
                connection.exec_driver_sql("BEGIN IMMEDIATE")
                if fresh or (ranked and ranked != list(countries)):
                    for table in reversed(SteamBase.metadata.sorted_tables):
                        connection.execute(delete(table))
                _Load(connection, archive, countries, report).run()
                connection.execute(delete(LoadedCountry))
                connection.execute(
                    insert(LoadedCountry),
                    [{"position": place, "country": name} for place, name in enumerate(countries)],
                )
                connection.execute(delete(LoadedArchive))
                connection.execute(insert(LoadedArchive), [marker._asdict()])
        except BaseException:
            # The failure may have left a cursor on the temporary table: the connection goes,
            # and its temporary table and pragma with it.
            connection.invalidate()
            raise
        connection.exec_driver_sql("DROP TABLE temp.stamp")
        connection.exec_driver_sql("PRAGMA foreign_keys = ON")
        connection.commit()
        enforced = connection.exec_driver_sql("PRAGMA foreign_keys").scalar()
        if not enforced:  # pragma: no cover  # SQLite ignores it only inside a transaction
            message = "foreign keys didn't turn back on after the load"
            raise RuntimeError(message)
    return report


def _foreign_keys_off(connection: Connection) -> None:
    """
    Turn foreign keys off for a load, so its rows can load in any order.

    It must come before the transaction's first write: SQLite ignores the pragma once a write
    began one.

    :param connection: The load's connection.
    :raise RuntimeError: When SQLite kept them on.
    """
    connection.exec_driver_sql("PRAGMA foreign_keys = OFF")
    if connection.exec_driver_sql("PRAGMA foreign_keys").scalar():
        message = "foreign keys are still on: rows can't load in any order"
        raise RuntimeError(message)


def _reason(error: ValidationError) -> str:
    """
    Say where and how an answer failed validation, never with a value from it.

    :param error: The validation error.
    :return: Each failure's location and type, such as ``tags.0.tagid: int_parsing``.
    """
    return "; ".join(
        f"{'.'.join(map(str, failure['loc'])) or 'answer'}: {failure['type']}"
        for failure in error.errors(include_url=False, include_context=False, include_input=False)
    )


def _changed() -> Select[*tuple[Any, ...]]:
    """
    Select the stamps fetched since the database last reflected them.

    :return: The query.
    """
    return (
        select(*_STAMP.c)
        .select_from(_STAMP.outerjoin(_LOADED, _SAME))
        .where(_LOADED.c.fetched_at.is_distinct_from(_STAMP.c.fetched_at))
    )


def _latest(stamps: Iterable[StampRow]) -> StampRow | None:
    """
    Pick the stamp fetched last.

    :param stamps: Some stamps.
    :return: The latest, or ``None`` without any; their times are text of a fixed width.
    """
    return max(stamps, key=attrgetter("fetched_at"), default=None)


@dataclass(slots=True)
class _Known:
    """What a load has learned in its earlier steps, for its later ones."""

    category_types: dict[int, int] = field(default_factory=dict)
    """Each store category's list, by id."""
    listed: frozenset[int] | None = None
    """The apps the profile's latest listings hold, or ``None`` before any listing."""
    listing_changed: bool = False
    """Whether one of those listings changed in this load."""
    nested: dict[int, tuple[tuple[int, float], StampRow]] = field(default_factory=dict)
    """The best short record of each app, as its holder's place and stamp."""
    written: dict[int, tuple[ReviewSummary | None, bool | None]] = field(default_factory=dict)
    """Each app this load wrote, with its review summary and whether it is free."""
    describes: dict[tuple[object, ...], bool] = field(default_factory=dict)
    """
    Each full entry of the apps this load described, by identity, and whether it described its
    app: one with a name that was chosen. The others lose any mark an earlier load gave them.
    """


class _Load:
    """One load's work, inside its transaction."""

    def __init__(
        self,
        connection: Connection,
        archive: Archive,
        countries: Sequence[str],
        report: LoadReport,
    ) -> None:
        """
        Prepare a load.

        :param connection: Its connection, inside its transaction, foreign keys off.
        :param archive: The raw archive.
        :param countries: The home country, then the fallback countries in order.
        :param report: Where what it does and finds goes.
        """
        self._connection = connection
        self._archive = archive
        self._countries = list(countries)
        self._report = report
        self._writer = Writer(connection, home=countries[0])
        self._known = _Known()
        self._skipped: set[Malformed] = set(report.malformed)

    def run(self) -> None:
        """
        Copy the stamps, load what changed, check every reference and record the progress.

        :raise ForeignKeyViolationError: When the load would leave a reference dangling.
        """
        _STAMP.create(self._connection)
        for chunk in itertools.batched(self._archive.stamps(), STAMP_CHUNK, strict=False):
            self._connection.execute(
                insert(_STAMP),
                [
                    {
                        "source": stamp.source,
                        "kind": stamp.kind,
                        "key": stamp.key,
                        "country": stamp.country,
                        "fetched_at": stamp.fetched_at.isoformat(timespec="microseconds"),
                    }
                    for stamp in chunk
                ],
            )
        self._lookups()
        self._listings()
        self._apps()
        self._gaps()
        self._players()
        self._totals()
        self._histograms()
        self._augmented()
        self._igdb()
        self._itad()
        self._replace_list(Kind.WISHLIST, WishlistAnswer, wishlist, WishlistItem)
        self._replace_list(Kind.FOLLOWED_APPS, FollowedAppsAnswer, followed, FollowedApp)
        self._library()
        self._replace_list(Kind.PRIVATE_APPS, PrivateAppsAnswer, private, PrivateApp)
        self._replace_list(Kind.STORE_USERDATA, StoreUserdataAnswer, ignored, IgnoredApp)
        self._categories()
        self._applied_tags()
        self._packages()
        self._replace_list(Kind.LICENSES, LicensesAnswer, licenses.licenses, License)
        self._app_info()
        self._achievements()
        self._notes()
        if self._known.listed is not None:
            # Last: any step can add an app row, as a blank parent or for its player count.
            self._relist(everything=self._known.listing_changed)
        # The tables it writes, never the user's: a row another tool broke there mustn't stop
        # every sync. db check checks them all.
        check_foreign_keys(self._connection, SteamBase.metadata.tables)
        self._record()
        self._report.add(self._writer.findings)
        self._report.loaded.update(self._writer.loaded)
        self._report.blank_parents.update(self._writer.blank_parents)

    def _record(self) -> None:
        """Record what the tables now reflect, and which full entries described their apps."""
        statement = upsert(_LOADED).from_select(
            [*_IDENTITY, "fetched_at", "describes"], _changed().add_columns(literal(0))
        )
        new = statement.excluded
        statement = statement.on_conflict_do_update(
            index_elements=_IDENTITY,
            set_={"fetched_at": new.fetched_at, "describes": new.describes},
        )
        self._connection.execute(statement)
        if describes := self._known.describes:
            mark = update(_LOADED).where(
                *(_LOADED.c[name] == bindparam(f"b_{name}") for name in _IDENTITY)
            )
            keys = [
                {
                    **{f"b_{name}": value for name, value in zip(_IDENTITY, key, strict=True)},
                    "b_describes": described,
                }
                for key, described in describes.items()
            ]
            self._connection.execute(mark.values(describes=bindparam("b_describes")), keys)

    def _stamps(self, kind: Kind, *, changed: bool = False) -> list[StampRow]:
        """
        Read the stamps of one kind.

        :param kind: The kind.
        :param changed: Only those fetched since the database last reflected them.
        :return: The stamps.
        """
        query = _changed() if changed else select(*_STAMP.c)
        return list(self._connection.execute(query.where(_STAMP.c.kind == str(kind))))

    def _place(self, stamp: StampRow) -> tuple[int, float]:
        """
        Place an answer by its country, then by when it was fetched, the latest first.

        :param stamp: The answer's stamp.
        :return: The country's place in the profile's list, others after it, and the time
            negated.
        """
        country = (
            self._countries.index(stamp.country)
            if stamp.country in self._countries
            else len(self._countries)
        )
        return country, -datetime.fromisoformat(stamp.fetched_at).timestamp()

    def _rank(self, stamp: StampRow) -> tuple[int, int, float]:
        """
        Rank an app's own answer: full before light, then by its place.

        :param stamp: The answer's stamp.
        :return: Its rank; lower is better.
        """
        return (0 if stamp.kind == _FULL else 1, *self._place(stamp))

    def _parse[M: BaseModel](
        self, stamp: StampRow, model: type[M], *, new: bool = True
    ) -> M | None:
        """
        Read an archived answer and validate it, reporting it when it can't be.

        :param stamp: The answer's stamp.
        :param model: Its payload model.
        :param new: Whether this load reads the answer first: one read before was reported then.
        :return: The validated answer, or ``None`` when it was skipped.
        """
        try:
            answer = self._archive.get(stamp.source, Kind(stamp.kind), stamp.key, stamp.country)
        except CorruptAnswerError:
            if new:
                self._malformed(stamp, "damaged")
            return None
        if answer is None:  # pragma: no cover  # another process can't delete an answer yet
            return None
        try:
            return model.model_validate_json(answer.body)
        except ValidationError as error:
            if new:
                self._malformed(stamp, _reason(error))
            return None

    def _turn[M: BaseModel](
        self, stamp: StampRow, model: type[M], turn: Callable[[M, Rows, Findings], None]
    ) -> Rows | None:
        """
        Read an archived answer and turn it into rows, reporting it when it can't be.

        :param stamp: The answer's stamp.
        :param model: Its payload model.
        :param turn: What turns the validated answer into rows.
        :return: The rows, or ``None`` when the answer was skipped.
        """
        answer = self._parse(stamp, model)
        if answer is None:
            return None
        new, findings = Rows(), Findings()
        try:
            turn(answer, new, findings)
        except MalformedAnswerError as error:
            self._malformed(stamp, str(error))
            return None
        except ValidationError as error:  # of what the answer carries packed
            self._malformed(stamp, _reason(error))
            return None
        self._report.add(findings)
        return new

    def _malformed(self, stamp: StampRow, reason: str) -> None:
        """
        Report an answer the load skips.

        :param stamp: Its stamp.
        :param reason: Why it is skipped; an answer two steps read is reported once.
        """
        problem = Malformed(stamp.source, stamp.kind, stamp.key, stamp.country, reason)
        if problem not in self._skipped:
            self._skipped.add(problem)
            self._report.malformed.append(problem)

    def _lookups(self) -> None:
        """Name languages, store categories, tags and genres, from the latest lists."""
        new = Rows()
        languages(new)
        lists = (
            (
                Kind.STORE_CATEGORIES,
                partial(self._turn, model=StoreCategoriesAnswer, turn=store_categories),
            ),
            (Kind.TAGS, partial(self._turn, model=TagListAnswer, turn=tags)),
        )
        for kind, turn in lists:
            latest = _latest(self._stamps(kind))
            if latest is not None and latest in self._stamps(kind, changed=True):
                new.extend(turn(latest) or Rows())
        for stamp in self._stamps(Kind.APP_GENRES, changed=True):
            new.extend(self._turn(stamp, AppDetailsGenresAnswer, genres) or Rows())
        self._writer.write(new, home=True)
        types = select(StoreCategory.categoryid, StoreCategory.type)
        self._known.category_types = {
            categoryid: kind
            for categoryid, kind in self._connection.execute(types)
            if kind is not None
        }

    def _listings(self) -> None:
        """Read the apps the latest listing of each of the profile's countries holds."""
        stamps = self._stamps(Kind.LISTING)
        changed = set(self._stamps(Kind.LISTING, changed=True))
        listed: set[int] = set()
        found = False
        for country in self._countries:
            latest = _latest(stamp for stamp in stamps if stamp.country == country)
            if latest is None:
                continue
            found = True
            self._known.listing_changed |= latest in changed
            # An unreadable one is reported by the load that reads it new, as its fields are.
            answer = self._parse(latest, ListingAnswer, new=latest in changed)
            if answer is None:  # an unreadable listing says nothing about what is listed
                self._known.listed, self._known.listing_changed = None, False
                return
            if latest in changed:  # an unchanged one's fields were reported when it was new
                findings = Findings()
                # total_matching_records is what the sync checks the listing against.
                findings.rest(answer, "listing", {"total_matching_records", "appids"})
                self._report.add(findings)
            listed.update(answer.appids)
        self._known.listed = frozenset(listed) if found else None

    def _is_listed(self, appid: int, kind: int | None) -> bool | None:
        """
        Tell whether a listing of the profile's stores holds an app.

        :param appid: The app.
        :param kind: Its type, such as 0 for a game.
        :return: ``True`` when one does; ``False`` when none does and listings cover its type;
            ``None`` otherwise, and before any listing.
        """
        listed = self._known.listed
        if listed is None:
            return None
        if appid in listed:
            return True
        return False if kind in LISTED_TYPES else None

    def _relist(self, *, everything: bool) -> None:
        """
        Write again whether each app is listed, where it changed.

        :param everything: Whether to check every app, as after a listing changed; else only
            those no answer describes, blank parents and rows with only a player count, which
            any load can add.
        """
        query = select(App.appid, App.type, App.is_listed)
        if not everything:
            query = query.where(App.type.is_(None))
        changes = [
            {"b_appid": appid, "b_listed": now}
            for appid, kind, was in self._connection.execute(query).all()
            if (now := self._is_listed(appid, kind)) != was
        ]
        if changes:
            statement = update(App).where(App.appid == bindparam("b_appid"))
            self._connection.execute(statement.values(is_listed=bindparam("b_listed")), changes)

    def _apps(self) -> None:
        """
        Replace every app whose own answers changed, from its most complete answer.

        A light entry alone changes nothing about an app a full entry already described: that
        one ranks before it, so the app is left as it is.
        """
        changed = _changed().with_only_columns(_STAMP.c.key)
        described = (
            select(_STAMP.c.key)
            .select_from(_STAMP.join(_LOADED, _SAME))
            .where(_LOADED.c.describes, _LOADED.c.fetched_at == _STAMP.c.fetched_at)
        )
        full = self._connection.scalars(changed.where(_STAMP.c.kind == _FULL))
        light = self._connection.scalars(
            changed.where(_STAMP.c.kind == _LIGHT, _STAMP.c.key.not_in(described))
        )
        keys = sorted({*full, *light})
        batch: list[tuple[Described, StampRow]] = []
        # Each chunk's stamps are read whole: no cursor stays open while the load writes.
        for chunk in itertools.batched(keys, LOAD_BATCH, strict=False):
            candidates = (
                select(*_STAMP.c)
                .where(_STAMP.c.kind.in_((_FULL, _LIGHT)), _STAMP.c.key.in_(chunk))
                .order_by(_STAMP.c.key)
            )
            results = self._connection.execute(candidates).all()
            for _, stamps in itertools.groupby(results, key=attrgetter("key")):
                if chosen := self._choose(list(stamps)):
                    batch.append(chosen)
                if len(batch) >= LOAD_BATCH:
                    self._write(batch)
                    batch = []
        if batch:
            self._write(batch)

    def _choose(self, stamps: Sequence[StampRow]) -> tuple[Described, StampRow] | None:
        """
        Describe an app from its best answer: the first that succeeded, else the first one read.

        :param stamps: The stamps of the app's own answers.
        :return: The app's rows and the answer they came from, or ``None`` when none could be
            read.
        """
        fallback = None
        marks = self._known.describes
        for stamp in stamps:
            if stamp.kind == _FULL:
                marks[tuple(getattr(stamp, name) for name in _IDENTITY)] = False
        for stamp in sorted(stamps, key=self._rank):
            item = self._parse(stamp, StoreItem)
            if item is None:
                continue
            if str(item.id) != stamp.key:
                self._malformed(stamp, "its id isn't its key")
                continue
            try:
                found = describe(
                    item, country=stamp.country, category_types=self._known.category_types
                )
            except MalformedAnswerError as error:
                self._malformed(stamp, str(error))
                continue
            if item.success == 1:
                if stamp.kind == _FULL and item.name:  # a nameless one leaves short records to
                    marks[tuple(getattr(stamp, name) for name in _IDENTITY)] = True
                return found, stamp
            fallback = fallback or (found, stamp)
        return fallback

    def _write(self, batch: Sequence[tuple[Described, StampRow]]) -> None:
        """
        Write a batch of apps, and remember what later steps need of them.

        :param batch: Each app's rows, with the answer they came from.
        """
        known = self._known
        for found, stamp in batch:
            item = found.item
            self._report.add(found.findings)
            found.rows.tables["app"][0]["is_listed"] = self._is_listed(item.id, item.type)
            summary = item.reviews.summary_filtered if item.reviews else None
            known.written[item.id] = (summary, item.is_free)
            place = self._place(stamp)
            for short_record in found.nested:
                best = known.nested.get(short_record.id)
                if best is None or place < best[0]:
                    known.nested[short_record.id] = (place, stamp)
        self._writer.apps([(found, stamp.country, stamp.fetched_at) for found, stamp in batch])

    def _gaps(self) -> None:
        """
        Fill gaps with short records: an app with no row, no name, or a failed answer's row.

        A gap takes the best short record, by country, then the latest: for an app this load wrote
        from a failed answer, of those all its holders' full entries hold, as a rebuild would;
        for any other, of those this load read. Ceiling: an app a holder's newer answer no longer
        holds keeps its short record until a rebuild.
        """
        nested, written = self._known.nested, set(self._known.written)
        candidates = nested.keys() | written
        filled: set[int] = set()
        for chunk in itertools.batched(candidates, LOAD_BATCH, strict=False):
            query = select(App.appid).where(
                App.appid.in_(chunk), App.name.is_not(None), App.success == 1
            )
            filled.update(self._connection.scalars(query))
        holders: dict[StampRow, set[int]] = {}
        for appid, (_, stamp) in nested.items():
            if appid not in filled and appid not in written:
                holders.setdefault(stamp, set()).add(appid)
        nested.clear()
        failed = written - filled
        failed_holders = self._holders(failed)  # before a short record rewrites a holder
        batch: list[tuple[Described, StampRow]] = []
        read = (
            (found, stamp)
            for stamp, appids in holders.items()
            for found in self._short_records(stamp, appids)
        )
        for found, stamp in itertools.chain(read, self._held(failed_holders, failed)):
            batch.append((found, stamp))
            if len(batch) >= LOAD_BATCH:
                self._write(batch)
                batch = []
        if batch:
            self._write(batch)

    def _holders(self, appids: Collection[int]) -> dict[str, set[int]]:
        """
        Find the full entries that hold short records of some apps.

        :param appids: The apps.
        :return: The apps each holder's key holds.
        """
        holders: dict[str, set[int]] = {}
        for chunk in itertools.batched(appids, LOAD_BATCH, strict=False):
            query = select(AppRelated.appid, AppRelated.related_appid).where(
                AppRelated.kind == "included_app", AppRelated.related_appid.in_(chunk)
            )
            for holder, appid in self._connection.execute(query):
                holders.setdefault(str(holder), set()).add(appid)
        return holders

    def _held(
        self, holders: Mapping[str, AbstractSet[int]], appids: Collection[int]
    ) -> Generator[tuple[Described, StampRow]]:
        """
        Find the short records of apps a failed answer describes, in all their holders' entries.

        :param holders: The apps each holder's key holds, read before any short record was
            written, since one can rewrite a holder.
        :param appids: The apps, each written from a failed answer.
        :yield: Each app's best short record, by its holder's place, then its key, with the
            holder's stamp.
        """
        stamps: list[StampRow] = []
        for keys in itertools.batched(holders, LOAD_BATCH, strict=False):
            query = select(*_STAMP.c).where(_STAMP.c.kind == _FULL, _STAMP.c.key.in_(keys))
            stamps.extend(self._connection.execute(query))
        left = set(appids)
        for stamp in sorted(stamps, key=lambda stamp: (self._place(stamp), stamp.key)):
            if wanted := holders[stamp.key] & left:
                for found in self._short_records(stamp, wanted):
                    left.discard(found.item.id)
                    yield found, stamp

    def _short_records(self, stamp: StampRow, appids: Collection[int]) -> list[Described]:
        """
        Describe some apps from the short records one full entry holds.

        :param stamp: The full entry's stamp.
        :param appids: The apps to describe.
        :return: Each app's rows; a malformed short record is reported and left out.
        """
        holder = self._parse(stamp, StoreItem)
        included = holder.included_items if holder else None
        described = []
        for short_record in included.included_apps if included else ():
            if short_record.id not in appids:
                continue
            try:
                found = describe(
                    short_record,
                    country=stamp.country,
                    category_types=self._known.category_types,
                    path=_NESTED,
                )
            except MalformedAnswerError as error:
                self._malformed(stamp, str(error))
                continue
            described.append(found)
        return described

    def _players(self) -> None:
        """Write how many play each app, where the figure changed or its app was written."""
        latest: dict[str, StampRow] = {}
        for stamp in sorted(self._stamps(Kind.CURRENT_PLAYERS), key=attrgetter("fetched_at")):
            latest[stamp.key] = stamp
        changed = {stamp.key for stamp in self._stamps(Kind.CURRENT_PLAYERS, changed=True)}
        figures = []
        for key, stamp in latest.items():
            if key not in changed and int(key) not in self._known.written:
                continue
            answer = self._parse(stamp, CurrentPlayersAnswer)
            if answer is not None:
                findings = Findings()
                figures.append({"appid": int(key), "current_players": players(answer, findings)})
                self._report.add(findings)
        if figures:
            statement = upsert(App)
            statement = statement.on_conflict_do_update(
                index_elements=["appid"],
                set_={"current_players": statement.excluded.current_players},
            )
            self._connection.execute(statement, figures)

    def _totals(self) -> None:
        """Work out the review totals of every app written, and of those whose counts changed."""
        changed = {
            int(stamp.key.split(":")[0]) for stamp in self._stamps(Kind.APP_REVIEWS, changed=True)
        }
        changed |= {int(stamp.key) for stamp in self._stamps(Kind.REVIEW_TOTALS, changed=True)}
        targets = sorted(changed | self._known.written.keys())
        findings = Findings()
        for chunk in itertools.batched(targets, LOAD_BATCH, strict=False):
            new = Rows()
            stored = self._summaries(
                [appid for appid in chunk if appid not in self._known.written]
            )
            exact = self._exact(chunk, findings)
            imported = self._imported(chunk, findings)
            for appid in chunk:
                summary, is_free = self._known.written.get(appid) or stored.get(
                    appid, (None, None)
                )
                review_total(
                    appid,
                    summary,
                    exact.get(appid, {}),
                    is_free=is_free,
                    rows=new,
                    findings=findings,
                    imported=imported.get(appid),
                )
            self._writer.clear([AppReviewTotal], chunk)
            self._writer.write(new, home=True)
        self._report.add(findings)

    def _exact(
        self, appids: Collection[int], findings: Findings
    ) -> dict[int, dict[int, QuerySummary]]:
        """
        Read the exact review counts Steam's archived answers give some apps.

        :param appids: The apps.
        :param findings: Where fields nothing stores are counted.
        :return: Each app's totals, by purchase type.
        """
        query = select(*_STAMP.c).where(
            _STAMP.c.kind == str(Kind.APP_REVIEWS),
            _STAMP.c.source == STEAM,
            _STAMP.c.key.in_([f"{appid}:{kind}" for appid in appids for kind in (0, 1)]),
        )
        exact: dict[int, dict[int, QuerySummary]] = {}
        for stamp in self._connection.execute(query).all():
            answer = self._parse(stamp, AppReviewsAnswer)
            counts = exact_totals(answer, findings) if answer else None
            if counts is not None:
                appid, kind = map(int, stamp.key.split(":"))
                exact.setdefault(appid, {})[kind] = counts
        return exact

    def _imported(self, appids: Collection[int], findings: Findings) -> dict[int, tuple[int, int]]:
        """
        Read the exact review totals imports give some apps, where no Steam answer is as new.

        :param appids: The apps.
        :param findings: Where fields nothing stores are counted.
        :return: Each app's positive and negative totals.
        """
        steam = select(_STAMP.c.key, _STAMP.c.fetched_at).where(
            _STAMP.c.kind == str(Kind.APP_REVIEWS),
            _STAMP.c.source == STEAM,
            _STAMP.c.key.in_([f"{appid}:{kind}" for appid in appids for kind in (0, 1)]),
        )
        newest: dict[int, str] = {}
        for key, fetched_at in self._connection.execute(steam):
            appid = int(key.split(":")[0])
            newest[appid] = max(newest.get(appid, fetched_at), fetched_at)
        query = select(*_STAMP.c).where(
            _STAMP.c.kind == str(Kind.REVIEW_TOTALS),
            _STAMP.c.key.in_([str(appid) for appid in appids]),
        )
        imported: dict[int, tuple[int, int]] = {}
        for stamp in self._connection.execute(query).all():
            answer = self._parse(stamp, ReviewTotalsAnswer)
            if answer is None:
                continue
            findings.rest(answer, "review_totals", {"positive", "negative"})
            if stamp.fetched_at > newest.get(int(stamp.key), ""):
                imported[int(stamp.key)] = (answer.positive, answer.negative)
        return imported

    def _summaries(
        self, appids: Collection[int]
    ) -> dict[int, tuple[ReviewSummary | None, bool | None]]:
        """
        Read the stored review summaries of apps this load didn't write.

        :param appids: The apps.
        :return: Each app's summary without the filtered-out reviews, and whether it is free.
        """
        query = (
            select(
                App.appid,
                App.is_free,
                AppReviewSummary.review_count,
                AppReviewSummary.percent_positive,
            )
            .outerjoin(
                AppReviewSummary,
                and_(AppReviewSummary.appid == App.appid, AppReviewSummary.scope == "filtered"),
            )
            .where(App.appid.in_(appids))
        )
        return {
            row.appid: (
                None
                if row.review_count is None
                else ReviewSummary(
                    review_count=row.review_count, percent_positive=row.percent_positive
                ),
                row.is_free,
            )
            for row in self._connection.execute(query)
        }

    def _latest_changed(self, kind: Kind) -> dict[str, StampRow]:
        """
        Find the latest answer of each key whose answers changed, of all its sources' answers.

        :param kind: The kind, one answer of which fills its key's rows.
        :return: The latest stamp of each changed key, by key.
        """
        changed = {stamp.key for stamp in self._stamps(kind, changed=True)}
        latest: dict[str, StampRow] = {}
        if changed:
            for stamp in sorted(self._stamps(kind), key=attrgetter("fetched_at")):
                if stamp.key in changed:
                    latest[stamp.key] = stamp
        return latest

    def _histograms(self) -> None:
        """Replace the review histograms that changed, each from its latest answer."""
        new = Rows()
        appids = []
        for key, stamp in self._latest_changed(Kind.REVIEW_HISTOGRAM).items():
            turn = partial(histogram, int(key))
            found = self._turn(stamp, ReviewHistogramAnswer, turn)
            if found is not None:
                appids.append(int(key))
                new.extend(found)
        self._writer.clear([ReviewHistory, ReviewEvent, AppReviewHistogram], appids)
        self._writer.write(new, home=True)

    def _augmented(self) -> None:
        """Replace the rows of Augmented Steam's figures whose answer changed, from the latest."""
        new = Rows()
        appids = []
        for key, stamp in self._latest_changed(Kind.AUGMENTED_APP).items():
            found = self._turn(stamp, AugmentedAppAnswer, partial(augmented.figures, int(key)))
            if found is not None:
                appids.append(int(key))
                new.extend(found)
        self._writer.clear([AugmentedApp], appids)
        self._writer.write(new, home=True)

    def _igdb(self) -> None:
        """Replace the rows of IGDB's time to beat whose answer changed, from the latest."""
        new = Rows()
        appids = []
        for key, stamp in self._latest_changed(Kind.IGDB_APP).items():
            found = self._turn(stamp, IgdbAppAnswer, partial(igdb.times, int(key)))
            if found is not None:
                appids.append(int(key))
                new.extend(found)
        self._writer.clear([IgdbApp], appids)
        self._writer.write(new, home=True)

    def _itad(self) -> None:
        """Replace the rows of IsThereAnyDeal's prices whose answer changed, from the latest."""
        new = Rows()
        appids = []
        for key, stamp in self._latest_changed(Kind.ITAD_APP).items():
            turn = partial(itad.prices, int(key), stamp.country)
            found = self._turn(stamp, ItadAppAnswer, turn)
            if found is not None:
                appids.append(int(key))
                new.extend(found)
        self._writer.clear([ItadShopPrice, ItadApp], appids)
        self._writer.write(new, home=True)

    def _replace_list[M: BaseModel](
        self,
        kind: Kind,
        model: type[M],
        turn: Callable[[M, Rows, Findings], None],
        table: type[SteamBase],
    ) -> None:
        """
        Replace an account list whole with its latest answer, when that answer changed.

        :param kind: The list's kind of answer.
        :param model: Its payload model.
        :param turn: What turns it into rows.
        :param table: The table the list fills, emptied first.
        """
        latest = _latest(self._stamps(kind))
        if latest is None or latest not in self._stamps(kind, changed=True):
            return
        new = self._turn(latest, model, turn)
        if new is not None:
            self._writer.clear([table], None)  # positions are unique: delete before inserting
            self._writer.write(new, home=True)

    def _library(self) -> None:
        """Replace the library and the play times when the latest answer of either changed."""
        owned = _latest(self._stamps(Kind.OWNED_GAMES))
        played = _latest(self._stamps(Kind.LAST_PLAYED_TIMES))
        changed = self._stamps(Kind.OWNED_GAMES, changed=True)
        changed += self._stamps(Kind.LAST_PLAYED_TIMES, changed=True)
        if owned not in changed and played not in changed:
            return
        library_answer = None if owned is None else self._parse(owned, OwnedGamesAnswer)
        dates = None if played is None else self._parse(played, LastPlayedTimesAnswer)
        if (owned is None) != (library_answer is None) or (played is None) != (dates is None):
            return  # an unreadable answer leaves both tables as they were
        new, findings = Rows(), Findings()
        try:
            library.library(library_answer, dates, new, findings)
        except MalformedAnswerError as error:
            self._malformed(cast("StampRow", owned or played), str(error))
            return
        self._report.add(findings)
        self._writer.clear([OwnedGame, Playtime], None)
        self._writer.write(new, home=True)

    def _categories(self) -> None:
        """
        Replace the wishlist's categories and memberships when they or the wishlist changed.

        Only apps the wishlist holds keep a membership.
        """
        latest = _latest(self._stamps(Kind.WISHLIST_CATEGORIES))
        kinds = (Kind.WISHLIST, Kind.WISHLIST_CATEGORIES, Kind.WISHLIST_ITEM_CATEGORIES)
        if latest is None or not any(self._stamps(kind, changed=True) for kind in kinds):
            return
        memberships: list[WishlistMembership] = []
        kept: list[int] = []  # apps whose answer is unreadable keep their memberships
        for stamp in self._stamps(Kind.WISHLIST_ITEM_CATEGORIES):
            found = self._parse(stamp, WishlistMembership)
            if found is None:
                kept.append(int(stamp.key))
            else:
                memberships.append(found)
        wishlisted = set(self._connection.scalars(select(WishlistItem.appid)))
        turn = partial(account.categories, memberships=memberships, wishlisted=wishlisted)
        new = self._turn(latest, WishlistCategoriesAnswer, turn)
        if new is not None:
            self._writer.clear([WishlistCategory], None)
            self._connection.execute(
                delete(WishlistItemCategory).where(WishlistItemCategory.appid.not_in(kept))
            )
            self._writer.write(new, home=True)
        # Whatever stayed follows the wishlist and the categories, so no reference dangles.
        self._connection.execute(
            delete(WishlistItemCategory).where(
                or_(
                    WishlistItemCategory.appid.not_in(select(WishlistItem.appid)),
                    WishlistItemCategory.categoryid.not_in(select(WishlistCategory.categoryid)),
                )
            )
        )

    def _applied_tags(self) -> None:
        """Replace the user's tags on each app whose store page was read again."""
        new = Rows()
        appids = []
        for key, stamp in self._latest_changed(Kind.APPLIED_TAGS).items():
            found = self._turn(stamp, AppliedTagsAnswer, partial(account.applied, int(key)))
            if found is not None:
                appids.append(int(key))
                new.extend(found)
        self._writer.clear([AppliedTag], appids)
        self._writer.write(new, home=True)

    def _packages(self) -> None:
        """Replace what is known of each package Steam was asked about again, and its apps."""
        new = Rows()
        packageids = []
        for key, stamp in self._latest_changed(Kind.PACKAGE_INFO).items():
            found = self._turn(stamp, PackageInfo, licenses.package)
            if found is not None:
                packageids.append(int(key))
                new.extend(found)
        self._writer.clear([PackageApp], packageids, by="packageid")
        self._writer.write(new, home=True)

    def _app_info(self) -> None:
        """Replace what Steam tells its client of each app it was asked about again."""
        new = Rows()
        appids = []
        for key, stamp in self._latest_changed(Kind.APP_INFO).items():
            found = self._turn(stamp, AppInfoAnswer, app_info.app_info)
            if found is not None:
                appids.append(int(key))
                new.extend(found)
        self._writer.clear([AppInfo], appids)
        self._writer.write(new, home=True)

    def _achievements(self) -> None:
        """Replace the achievement progress of the apps the library's rows list."""
        listed = self._listed(
            Kind.OWNED_GAMES,
            Kind.ACHIEVEMENT_PROGRESS,
            OwnedGamesAnswer,
            # The rows, not the answer: an answer whose rows can't be built leaves them be.
            lambda _answer: {
                str(appid) for appid in self._connection.scalars(select(OwnedGame.appid))
            },
        )
        if listed is not None:
            self._games(
                Kind.ACHIEVEMENT_PROGRESS,
                AchievementProgressItem,
                achievements,
                listed=listed,
                table=AchievementProgress,
                kept_rows=lambda kept: AchievementProgress.appid.in_([int(key) for key in kept]),
            )

    def _notes(self) -> None:
        """Replace the notes of the games the latest list of games with notes names."""
        findings = Findings()
        listed = self._listed(
            Kind.GAMES_WITH_NOTES,
            Kind.GAME_NOTES,
            GamesWithNotesAnswer,
            partial(noted, findings=findings),
        )
        self._report.add(findings)
        if listed is None:
            return
        shortcut = "shortcut-"

        def kept_notes(kept: Sequence[str]) -> ColumnElement[bool]:
            appids = [int(key) for key in kept if not key.startswith(shortcut)]
            shortcuts = [
                int(key.removeprefix(shortcut)) for key in kept if key.startswith(shortcut)
            ]
            return or_(GameNote.appid.in_(appids), GameNote.shortcutid.in_(shortcuts))

        self._games(
            Kind.GAME_NOTES,
            GameNotesAnswer,
            notes,
            listed=listed,
            table=GameNote,
            kept_rows=kept_notes,
        )

    def _listed[M: BaseModel](
        self,
        kind: Kind,
        per_game: Kind,
        model: type[M],
        keys: Callable[[M], set[str]],
    ) -> set[str] | None:
        """
        Read which games a list names, when it or one of its games' answers changed.

        :param kind: The list's kind, such as the library's.
        :param per_game: The kind of its games' own answers, keyed as *keys* gives them.
        :param model: The list's payload model.
        :param keys: What reads the games' keys from the list.
        :return: The keys; or ``None`` when there is no list (its games' rows only come with
            one), nothing changed, or the list can't be read and the rows stay as they were.
        """
        latest = _latest(self._stamps(kind))
        changed = latest in self._stamps(kind, changed=True) or self._stamps(
            per_game, changed=True
        )
        if latest is None or not changed:
            return None
        answer = self._parse(latest, model)
        return None if answer is None else keys(answer)

    def _games[M: BaseModel](
        self,
        kind: Kind,
        model: type[M],
        turn: Callable[[M, Rows, Findings], None],
        *,
        listed: Collection[str],
        table: type[SteamBase],
        kept_rows: Callable[[Sequence[str]], ColumnElement[bool]],
    ) -> None:
        """
        Replace a table of games' rows from the latest answer of each game a list names.

        :param kind: The games' kind of answer, keyed by game.
        :param model: Its payload model.
        :param turn: What turns one game's answer into rows.
        :param listed: The keys of the games the list names; the others lose their rows.
        :param table: The table.
        :param kept_rows: Selects the rows of some games, by key: those whose answer can't be
            read keep them.
        """
        latest: dict[str, StampRow] = {}
        for stamp in sorted(self._stamps(kind), key=attrgetter("fetched_at")):
            latest[stamp.key] = stamp
        new, kept = Rows(), []
        for key in sorted(latest.keys() & set(listed)):
            found = self._turn(latest[key], model, turn)
            if found is None:
                kept.append(key)
            else:
                new.extend(found)
        self._connection.execute(delete(table).where(kept_rows(kept).is_not(True)))
        self._writer.write(new, home=True)
