"""
Read a page of a table or a report, filtered and ordered by the user's own SQL, and safely.

The user's fragments run on a read-only connection, and while they run, SQLite's authorizer allows
nothing but reading and a progress handler stops them at a time limit. A fragment can still read
other tables of the same database: the user's own data, which they could open with any SQLite tool.
"""

import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import URL, Boolean, Float, Integer, Numeric, create_engine, event, text
from sqlalchemy.exc import DBAPIError

from steam_manager.browse.sql import QueryError, check_fragment, quote_name
from steam_manager.db.reports import reports
from steam_manager.db.schema import Flag, SteamBase
from steam_manager.db.user_tables import UserBase
from steam_manager.export import exportable

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence
    from pathlib import Path

    from sqlalchemy import Connection, Engine
    from sqlalchemy.engine.interfaces import DBAPIConnection
    from sqlalchemy.pool import ConnectionPoolEntry
    from sqlalchemy.types import TypeEngine

__all__ = [
    "DEFAULT_COLUMNS",
    "LIST_COLUMNS",
    "PAGE_SIZES",
    "QUERY_SECONDS",
    "ColumnKind",
    "GridColumn",
    "Page",
    "grid_columns",
    "guarded",
    "open_reader",
    "read_page",
    "select_text",
    "shown_columns",
]

QUERY_SECONDS: Final = 10.0
"""How long the user's SQL may run for one page before it is stopped."""
PAGE_SIZES: Final = (25, 50, 100, 250)
"""The rows a page may hold, as the grid offers them."""
LIST_COLUMNS: Final[Mapping[str, str | None]] = MappingProxyType(
    {"store_categories": None, "custom_lists": None, "wishlist_categories": None, "genres": ", "}
)
"""The report columns holding a list: a JSON array (``None``), or text joined by a separator."""

_TAIL: Final = (
    "type",
    "review_count",
    "percent_positive",
    "wilson_score",
    "formatted_final_price",
    "discount_pct",
    "itad_best_price_amount_int",
    "itad_low_price_amount_int",
    "steam_release_date",
    "hltb_story_minutes",
    "genres",
    "tracking_status",
    "custom_lists",
)
"""The default columns the account reports share, after their own."""


def _with_tail(names: Sequence[str]) -> tuple[str, ...]:
    """
    Follow a report's own default columns with the shared ones, each name once.

    :param names: The report's own, first.
    :return: Them, then the shared ones they don't name.
    """
    return tuple(dict.fromkeys((*names, *_TAIL)))


DEFAULT_COLUMNS: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        "v_games": (
            "appid",
            "name",
            "type",
            "review_count",
            "percent_positive",
            "wilson_score",
            "price",
            "itad_best_price_amount_int",
            "itad_low_price_amount_int",
            "steam_release_date",
            "hltb_story_minutes",
            "igdb_normally_minutes",
            "wishlist",
            "owned",
            "tracking_status",
            "custom_lists",
        ),
        "v_wishlist": _with_tail(
            ("appid", "priority", "name", "wishlist_categories", "date_added")
        ),
        "v_owned": _with_tail(("appid", "name", "playtime_forever", "rtime_last_played")),
        "v_followed": _with_tail(("appid", "name")),
        "v_ignored": _with_tail(("appid", "name", "ignored_reason")),
        "v_tracked": _with_tail(
            ("appid", "name", "tracking_status", "tracking_status_changed", "custom_lists")
        ),
    }
)
"""The columns a report shows until the user chooses; a grid not named here shows them all."""

_COLUMNS: Final = text(
    "SELECT name, type FROM pragma_table_xinfo(:name) WHERE hidden != 1 ORDER BY cid"
)
"""A table's or a view's columns and declared types, generated ones included."""
_READING: Final = frozenset(
    {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
)
"""The actions the authorizer allows the user's SQL: reading, and nothing else."""
_STEPS: Final = 1000
"""SQLite's virtual machine steps between two looks at the clock."""


class ColumnKind(StrEnum):
    """What a column holds, which decides the filter under its header."""

    NUMBER = "number"
    """An integer or a real: compared with an operator."""
    FLAG = "flag"
    """Yes or no, stored as 1 or 0."""
    LIST = "list"
    """A list of names: one of them chosen."""
    TEXT = "text"
    """Anything else: searched, or compared as text, as ISO dates are."""


@dataclass(frozen=True, slots=True)
class GridColumn:
    """A column of a table or a report, as the grid shows it."""

    name: str
    """Its name."""
    kind: ColumnKind
    """What it holds."""


@dataclass(frozen=True, slots=True)
class Page:
    """One page of rows, and how many rows match in all."""

    columns: list[str]
    """The columns' names, in order."""
    rows: list[tuple[object, ...]]
    """The page's rows."""
    total: int
    """Every row the filter matches."""


def open_reader(path: Path) -> Engine:
    """
    Open a profile's database for reading only.

    :param path: The database file.
    :return: An engine whose connections open the file read-only, and refuse writes besides.
    """
    url = URL.create(
        "sqlite", database=path.absolute().as_uri(), query={"mode": "ro", "uri": "true"}
    )
    engine = create_engine(url)
    event.listen(engine, "connect", _read_only)
    return engine


def _read_only(connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
    """
    Refuse every write on a new connection, temporary tables included.

    :param connection: The SQLite connection.
    :param _record: Its pool entry, unused.
    """
    cursor = connection.cursor()
    cursor.execute("PRAGMA query_only = ON")
    cursor.close()


def _authorize(
    action: int,
    _first: str | None,
    _second: str | None,
    _database: str | None,
    _trigger: str | None,
) -> int:
    """
    Allow only reading.

    :param action: What SQLite is about to do.
    :param _first: What it acts on, such as a table, unused.
    :param _second: What else, such as a column, unused.
    :param _database: The database, unused.
    :param _trigger: The trigger or view acting, unused.
    :return: ``SQLITE_OK`` for reading, else ``SQLITE_DENY``.
    """
    return sqlite3.SQLITE_OK if action in _READING else sqlite3.SQLITE_DENY


@contextmanager
def guarded(connection: Connection, *, seconds: float | None) -> Generator[None]:
    """
    Run the user's SQL with SQLite allowing nothing but reading, and stopping it in time.

    :param connection: The connection the SQL runs on.
    :param seconds: How long it may run before it is interrupted; ``None`` for as long as it takes.
    :yield: Nothing; the guard ends with the block.
    """
    raw = cast("sqlite3.Connection", connection.connection.driver_connection)
    raw.set_authorizer(_authorize)
    if seconds is not None:
        deadline = time.monotonic() + seconds
        raw.set_progress_handler(lambda: time.monotonic() > deadline, _STEPS)
    try:
        yield
    finally:
        raw.set_authorizer(None)
        raw.set_progress_handler(None, 0)


def _kind(name: str, sql_type: TypeEngine[Any] | None, declared: str) -> ColumnKind:
    """
    Tell what a column holds, from its SQLAlchemy type when known, else its declared type.

    :param name: The column's name.
    :param sql_type: Its type in the report or the table's model, or ``None``.
    :param declared: Its type as SQLite declares it.
    :return: Its kind.
    """
    if name in LIST_COLUMNS:
        return ColumnKind.LIST
    if sql_type is not None:
        if isinstance(sql_type, (Boolean, Flag)):
            return ColumnKind.FLAG
        # SQLAlchemy 2.1 makes Float and Numeric siblings, neither a subclass of the other.
        numbers = (Integer, Float, Numeric)
        return ColumnKind.NUMBER if isinstance(sql_type, numbers) else ColumnKind.TEXT
    upper = declared.upper()
    if "BOOL" in upper:
        return ColumnKind.FLAG
    numeric = ("INT", "REAL", "FLOAT", "DOUBLE", "NUMERIC", "DECIMAL")
    return ColumnKind.NUMBER if any(part in upper for part in numeric) else ColumnKind.TEXT


def grid_columns(engine: Engine, name: str, *, home_country: str) -> list[GridColumn]:
    """
    List a table's or a report's columns, each with what it holds.

    :param engine: The profile database.
    :param name: A table or a report, as :func:`steam_manager.export.exportable` lists it.
    :param home_country: The profile's home country, which the reports are built for.
    :return: The columns, in order; empty for a name the database doesn't hold.
    """
    report = reports(home_country=home_country).get(name)
    model = SteamBase.metadata.tables.get(name)
    if model is None:
        model = UserBase.metadata.tables.get(name)
    if report is not None:
        known = {column.name: column.type for column in report.selected_columns}
    elif model is not None:
        known = {column.name: column.type for column in model.columns}
    else:
        known = {}
    with engine.connect() as connection:
        found = connection.execute(_COLUMNS, {"name": name}).all()
    return [GridColumn(row.name, _kind(row.name, known.get(row.name), row.type)) for row in found]


def shown_columns(
    name: str, columns: Sequence[GridColumn], kept: Sequence[str] | None
) -> list[str]:
    """
    Choose the columns a grid shows: the user's choice, else the defaults, else all.

    :param name: The table or report.
    :param columns: Its columns.
    :param kept: The columns the user chose, in order, or ``None``.
    :return: The kept columns that still exist; failing those, the defaults; failing those, all.
    """
    names = [column.name for column in columns]
    existing = set(names)
    for choice in (kept or (), DEFAULT_COLUMNS.get(name, ())):
        chosen = [column for column in dict.fromkeys(choice) if column in existing]
        if chosen:
            return chosen
    return names


def select_text(name: str, *, columns: Sequence[str], where: str, order: str) -> str:
    """
    Write the query for a table or a report, with the user's filter and order.

    Each fragment sits on lines of its own, so a ``--`` comment in one ends with it, and the
    filter sits in parentheses.

    :param name: The table or report, already checked against the database's names.
    :param columns: The columns to select, already checked; none selects every one.
    :param where: The user's filter; empty for none.
    :param order: The user's ORDER BY, without the keywords; empty for none.
    :return: The query.
    :raise steam_manager.browse.sql.FragmentError: When a fragment holds a second statement, or
        leaves something open.
    """
    where = check_fragment(where, what="the filter")
    order = check_fragment(order, what="the order")
    chosen = ", ".join(map(quote_name, columns)) or "*"
    query = f"SELECT {chosen} FROM {quote_name(name)}"  # noqa: S608  # names quoted and checked
    if where:
        query += f"\nWHERE (\n{where}\n)"
    if order:
        query += f"\nORDER BY {order}"
    return query


def read_page(  # the page's name, filter, order, place, size and time limit
    engine: Engine,
    name: str,
    *,
    where: str,
    order: str,
    page: int,
    size: int,
    seconds: float = QUERY_SECONDS,
) -> Page:
    """
    Read one page of a table or a report, and count every row the filter matches.

    :param engine: The profile database, opened with :func:`open_reader`.
    :param name: The table or report.
    :param where: The user's filter; empty for none.
    :param order: The user's ORDER BY, without the keywords; empty for none.
    :param page: The page, from 1.
    :param size: The rows a page holds: one of :data:`PAGE_SIZES`.
    :param seconds: How long the two queries may run together.
    :return: The page.
    :raise steam_manager.browse.sql.QueryError: When the name isn't a table or a report, the page
        or its size isn't one offered, a fragment is refused, SQLite refuses or fails the query,
        or it runs past the time limit; the message says which.
    """
    if size not in PAGE_SIZES:
        message = f"the page size {size} isn't one of {', '.join(map(str, PAGE_SIZES))}"
        raise QueryError(message)
    if page < 1:
        message = f"there is no page {page}: pages count from 1"
        raise QueryError(message)
    if name not in exportable(engine):
        message = f"no table or report {name!r}"
        raise QueryError(message)
    rows = select_text(name, columns=(), where=where, order=order)
    counted = select_text(name, columns=(), where=where, order="")
    count = f"SELECT count(*) FROM (\n{counted}\n)"  # noqa: S608  # checked, run read-only
    with engine.connect() as connection, guarded(connection, seconds=seconds):
        try:
            total = connection.exec_driver_sql(count).scalar_one()
            result = connection.exec_driver_sql(
                f"{rows}\nLIMIT ? OFFSET ?", (size, (page - 1) * size)
            )
            return Page(list(result.keys()), [tuple(row) for row in result], total)
        except DBAPIError as error:
            if str(error.orig) == "interrupted":
                message = f"the query took longer than {seconds:g} s"
                raise QueryError(message) from error
            raise QueryError(str(error.orig)) from error
