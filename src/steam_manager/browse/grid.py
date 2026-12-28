"""
Read a page of a table or a report, filtered and ordered by the user's own SQL, and safely.

The user's fragments run on a read-only connection, and while they run, SQLite's authorizer allows
nothing but reading and a progress handler stops them at a time limit. A fragment can still read
other tables of the same database: the user's own data, which they could open with any SQLite tool.
"""

import re
import sqlite3
import time
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import URL, Boolean, Float, Integer, Numeric, create_engine, event, text
from sqlalchemy.exc import DBAPIError

from steam_manager.browse.sql import FragmentError, QueryError, check_fragment, quote_name
from steam_manager.db.schema import Flag, SteamBase
from steam_manager.db.user_tables import UserBase
from steam_manager.export import exportable
from steam_manager.presets import GridPreset, match_columns

if TYPE_CHECKING:
    from collections.abc import Generator, Mapping, Sequence
    from pathlib import Path

    from sqlalchemy import Connection, Engine
    from sqlalchemy.engine.interfaces import DBAPIConnection
    from sqlalchemy.pool import ConnectionPoolEntry
    from sqlalchemy.types import TypeEngine

    from steam_manager.db.reports.scores import Report
    from steam_manager.profiles import Settings

__all__ = [
    "ALL_CELLS",
    "BUILT_IN",
    "DEFAULT_COLUMNS",
    "DEFAULT_PAGE_SIZE",
    "EVERY_ROW",
    "LIST_COLUMNS",
    "PAGE_SIZES",
    "QUERY_SECONDS",
    "ColumnKind",
    "GridColumn",
    "Page",
    "check_name",
    "column_filter",
    "count_rows",
    "filtered_appids",
    "grid_columns",
    "grid_presets",
    "guarded",
    "list_values",
    "names_alone",
    "open_reader",
    "query_error",
    "read_page",
    "select_text",
    "shown_columns",
    "sorted_appids",
]

ALL_CELLS: Final = 5_000_000
"""The most values All reads, its rows times its columns: past it, the answer would be too big.

The default columns of a real ``v_games`` (16 of 227,960 rows) are 3.6 million, 80 MB of JSON in
2.3 s; every column was 1.6 GB in 20 s, more than a browser reads (checked 2026-12-15).
"""

QUERY_SECONDS: Final = 10.0
"""How long the user's SQL may run for one page before it is stopped."""
PAGE_SIZES: Final = (25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)
"""The rows a page may hold, as the grid offers them."""
EVERY_ROW: Final = 0
"""The page size that reads every row the filter keeps, which the grid offers as All."""
DEFAULT_PAGE_SIZE: Final = 100
"""The rows a page holds until the user chooses."""
LIST_COLUMNS: Final = frozenset(
    {
        "applied_tags",
        "custom_lists",
        "full_audio_languages",
        "genres",
        "interface_languages",
        "library_collections",
        "store_categories",
        "subtitle_languages",
        "tags",
        "wishlist_categories",
    }
)
"""The report columns holding a list, each a JSON array of names."""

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
"""The default columns ``v_wishlist`` and the presets of ``v_games`` share, after their own."""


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
            (
                "appid",
                "priority",
                "name",
                "wishlist_categories",
                "date_added",
                "missing_dlc_price_in_cents",
            )
        ),
        "v_steam_writes": (
            "written_at",
            "action",
            "appid",
            "name",
            "reason",
            "rank",
            "category",
            "tag",
            "outcome",
            "before",
        ),
        # All but the contents of these two, whose JSON is long.
        "package": (
            "packageid",
            "change_number",
            "billing_type",
            "license_type",
            "status",
        ),
        "app_info": (
            "appid",
            "change_number",
            "name",
            "type",
            "install_bytes",
            "download_bytes",
            "missing_token",
        ),
    }
)
"""
The columns a report or a table shows until the user chooses; a grid not named here shows all.
"""

BUILT_IN: Final[Mapping[str, Mapping[str, GridPreset]]] = MappingProxyType(
    {
        "v_games": MappingProxyType(
            {
                "Followed": GridPreset(where="followed", columns=_with_tail(("appid", "name"))),
                "Ignored": GridPreset(
                    where="ignored", columns=_with_tail(("appid", "name", "ignored_reason"))
                ),
                "Owned": GridPreset(
                    where="owned",
                    columns=_with_tail(
                        (
                            "appid",
                            "name",
                            "playtime_forever",
                            "last_playtime",
                            "library_collections",
                        )
                    ),
                ),
                "Tracked": GridPreset(
                    where="tracking_status IS NOT NULL OR custom_lists IS NOT NULL",
                    columns=_with_tail(
                        (
                            "appid",
                            "name",
                            "tracking_status",
                            "tracking_status_changed",
                            "custom_lists",
                        )
                    ),
                ),
            }
        )
    }
)
"""The presets steam-manager brings, by grid, then by name; they can be copied, not changed."""


def grid_presets(settings: Settings, name: str) -> dict[str, GridPreset]:
    """
    List a grid's presets: those steam-manager brings, then the user's, each set by name.

    :param settings: The profile's settings, which hold the user's.
    :param name: The grid.
    :return: The presets, by name.
    """
    sets: tuple[Mapping[str, GridPreset], ...] = (
        BUILT_IN.get(name, {}),
        settings.grid_presets.get(name, {}),
    )
    return {key: kept[key] for kept in sets for key in sorted(kept, key=str.casefold)}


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
_MOST_BYTES: Final = 16 * 1024 * 1024
"""
The most one string or blob may hold under the guard: SQLite looks at the clock between steps,
and one step building a bigger value, as ``randomblob(30000000)`` does, overshoots the limit.
"""
_OPERATOR: Final = re.compile(r"\s*(<=|>=|<>|!=|=|<|>)\s*(.*)", re.DOTALL)
"""A header filter's value that starts with a comparison: the operator, then the operand."""
_NUMBER: Final = re.compile(r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?", re.ASCII)
"""A number as SQLite reads one, and nothing else."""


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

    One value may hold at most 16 MiB meanwhile, so that no step building one, such as
    ``randomblob``, outlasts the limit; a step that only compares values, such as ``instr`` over
    two large ones, still can.

    :param connection: The connection the SQL runs on.
    :param seconds: How long it may run before it is interrupted; ``None`` for as long as it takes.
    :yield: Nothing; the guard ends with the block.
    """
    raw = cast("sqlite3.Connection", connection.connection.driver_connection)
    raw.set_authorizer(_authorize)
    length = raw.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, _MOST_BYTES)
    if seconds is not None:
        deadline = time.monotonic() + seconds
        raw.set_progress_handler(lambda: time.monotonic() > deadline, _STEPS)
    try:
        yield
    finally:
        raw.set_authorizer(None)
        raw.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, length)
        raw.set_progress_handler(None, 0)


def _kind(sql_type: TypeEngine[Any] | None, declared: str) -> ColumnKind:
    """
    Tell what a column holds, from its SQLAlchemy type when known, else its declared type.

    :param sql_type: Its type in the report or the table's model, or ``None``.
    :param declared: Its type as SQLite declares it.
    :return: Its kind.
    """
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


def grid_columns(engine: Engine, name: str, *, report: Report | None) -> list[GridColumn]:
    """
    List a table's or a report's columns, each with what it holds.

    :param engine: The profile database.
    :param name: A table or a report, as :func:`steam_manager.export.exportable` lists it.
    :param report: Its query when it is a report, as :func:`~steam_manager.db.reports.reports`
        builds it for the profile; ``None`` for a table.
    :return: The columns, in order; empty for a name the database doesn't hold.
    """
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
    lists = () if report is None else LIST_COLUMNS  # a user's table may hold text by those names
    return [
        GridColumn(
            row.name,
            ColumnKind.LIST if row.name in lists else _kind(known.get(row.name), row.type),
        )
        for row in found
    ]


def shown_columns(
    name: str, columns: Sequence[GridColumn], kept: Sequence[str] | None
) -> list[str]:
    """
    Choose the columns a grid shows: the user's choice, else the defaults, else all.

    :param name: The table or report.
    :param columns: Its columns.
    :param kept: The columns the user chose, in order and in any case, or ``None``.
    :return: The kept columns that still exist; failing those, the defaults; failing those, all.
    """
    names = [column.name for column in columns]
    for choice in (kept or (), DEFAULT_COLUMNS.get(name, ())):
        found = dict.fromkeys(match_columns(choice, names))
        if chosen := [column for column in found if column is not None]:
            return chosen
    return names


def _where_text(where: str) -> str:
    """
    Write a query's WHERE clause from the user's filter.

    :param where: The filter; empty for none.
    :return: The clause, after a line break; empty without a filter.
    :raise steam_manager.browse.sql.FragmentError: When the filter holds a second statement, or
        leaves something open.
    """
    kept = check_fragment(where, what="the filter")
    return f"\nWHERE (\n{kept}\n)" if kept else ""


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
    kept = _where_text(where)
    order = check_fragment(order, what="the order")
    chosen = ", ".join(map(quote_name, columns)) or "*"
    query = f"SELECT {chosen} FROM {quote_name(name)}{kept}"  # noqa: S608  # names quoted and checked
    if order:
        query += f"\nORDER BY {order}"
    return query


def check_name(engine: Engine, name: str) -> None:
    """
    Check that a name is a table or a report of the database, before it reaches any SQL.

    :param engine: The profile database.
    :param name: The name.
    :raise steam_manager.browse.sql.QueryError: When the database holds no such table or view.
    """
    if name not in exportable(engine):
        message = f"no table or report {name!r}"
        raise QueryError(message)


def _check_place(page: int, size: int) -> None:
    """
    Check that a page exists and that the grid offers its size.

    :param page: The page, from 1.
    :param size: The rows it holds.
    :raise steam_manager.browse.sql.QueryError: When the page is below 1 or the size isn't one of
        :data:`PAGE_SIZES` or :data:`EVERY_ROW`.
    """
    if size not in (*PAGE_SIZES, EVERY_ROW):
        message = (
            f"the page size {size} isn't one of {', '.join(map(str, PAGE_SIZES))}, "
            f"or {EVERY_ROW} for every row"
        )
        raise QueryError(message)
    if page < 1:
        message = f"there is no page {page}: pages count from 1"
        raise QueryError(message)


def _check_columns(engine: Engine, name: str, columns: Sequence[str]) -> int:
    """
    Check that a table or a report has each of some columns, which SQLite doesn't.

    SQLite reads a double-quoted name that names no column as a string, so a page asked for a
    column the table lacks would show the column's name in every row.

    :param engine: The profile database.
    :param name: The table or report, already checked.
    :param columns: The columns.
    :return: How many columns a page holds: those asked, or every one when none is.
    :raise steam_manager.browse.sql.QueryError: When it lacks one; the message names it.
    """
    with engine.connect() as connection:
        found = set(connection.execute(_COLUMNS, {"name": name}).scalars())
    for column in columns:
        if column not in found:
            message = f"{name} has no column {column!r}"
            raise QueryError(message)
    return len(columns) or len(found)


def count_rows(connection: Connection, name: str, where: str) -> int:
    """
    Count the rows of a table or a report a filter keeps.

    :param connection: The guarded connection.
    :param name: The table or report, already checked.
    :param where: The user's filter; empty for none.
    :return: The count.
    :raise steam_manager.browse.sql.FragmentError: When the filter is refused.
    """
    kept = f"SELECT 1 FROM {quote_name(name)}{_where_text(where)}"  # noqa: S608  # quoted and checked
    # A report ends in an ORDER BY, so SQLite won't merge it into a count and works out columns and
    # joins nobody reads. It merges it into a query that stops at a LIMIT, as a count of v_games
    # shows: 67 ms instead of 348 (measured 2026-12-17).
    count = f"SELECT count(*) FROM (\n{kept}\nLIMIT -1)"  # noqa: S608  # checked, run read-only
    return int(connection.exec_driver_sql(count).scalar_one())


def _check_all(size: int, total: int, width: int, cells: int) -> None:
    """
    Check that every row, when asked, isn't more values than a browser can take.

    :param size: The rows a page holds.
    :param total: The rows the filter keeps.
    :param width: The columns a page holds.
    :param cells: The most values :data:`EVERY_ROW` reads.
    :raise steam_manager.browse.sql.QueryError: When it is; the message says what to do.
    """
    if size == EVERY_ROW and total * width > cells:
        plural = "" if width == 1 else "s"
        message = (
            f"All would read {total} rows of {width} column{plural}, more than "
            f"{cells:,} values: filter the rows, hide columns or choose a page size"
        )
        raise QueryError(message)


def query_error(error: DBAPIError, seconds: float) -> QueryError:
    """
    Say why SQLite refused or stopped the user's SQL.

    :param error: What the driver raised.
    :param seconds: The time limit the query ran under.
    :return: The error to raise: the time limit, or SQLite's own message without its advice, for a
        quoted name no column has, to write a string instead: that would sort by a constant.
    """
    if str(error.orig) == "interrupted":
        return QueryError(f"the query took longer than {seconds:g} s")
    return QueryError(
        str(error.orig).removesuffix(" - should this be a string literal in single-quotes?")
    )


def read_page(  # the page's name, filter, order, place, size, columns and time limit
    engine: Engine,
    name: str,
    *,
    where: str,
    order: str,
    page: int,
    size: int,
    columns: Sequence[str] = (),
    cells: int = ALL_CELLS,
    seconds: float = QUERY_SECONDS,
) -> Page:
    """
    Read one page of a table or a report, and count every row the filter matches.

    :param engine: The profile database, opened with :func:`open_reader`.
    :param name: The table or report.
    :param where: The user's filter; empty for none.
    :param order: The user's ORDER BY, without the keywords; empty for none.
    :param page: The page, from 1.
    :param size: The rows a page holds: one of :data:`PAGE_SIZES`, or :data:`EVERY_ROW`.
    :param columns: The columns the page holds, in order; none holds every one.
    :param cells: The most values :data:`EVERY_ROW` reads: its rows times its columns.
    :param seconds: How long the two queries may run together.
    :return: The page.
    :raise steam_manager.browse.sql.QueryError: When the name isn't a table or a report, it lacks a
        column asked, the page or its size isn't one offered, a fragment is refused, SQLite
        refuses or fails the query, it runs past the time limit, or every row would be more
        values than ``cells``; the message says which.
    """
    _check_place(page, size)
    check_name(engine, name)
    width = _check_columns(engine, name, columns)
    rows = select_text(name, columns=columns, where=where, order=order)
    with engine.connect() as connection, guarded(connection, seconds=seconds):
        try:
            total = count_rows(connection, name, where)
            _check_all(size, total, width, cells)
            # SQLite reads a negative LIMIT as none: every row.
            result = connection.exec_driver_sql(
                f"{rows}\nLIMIT ? OFFSET ?", (size or -1, (page - 1) * size)
            )
            return Page(list(result.keys()), [tuple(row) for row in result], total)
        except DBAPIError as error:
            raise query_error(error, seconds) from error


@contextmanager
def names_alone(connection: Connection) -> Generator[None]:
    """
    Have SQLite refuse a double-quoted name that no column has.

    Elsewhere it reads one as a string: a grid then shows no rows, or the order it had, but what
    is sent to Steam without a word of it would be wrong.

    :param connection: The connection, which goes back to its own reading afterwards.
    :yield: Nothing.
    """
    strings = sqlite3.SQLITE_DBCONFIG_DQS_DML
    raw = cast("sqlite3.Connection", connection.connection.driver_connection)
    allowed = raw.getconfig(strings)
    raw.setconfig(strings, False)  # noqa: FBT003  # sqlite3 takes it by place alone
    try:
        yield
    finally:
        raw.setconfig(strings, allowed)


def filtered_appids(
    engine: Engine,
    name: str,
    *,
    where: str,
    strict: bool = False,
    seconds: float = QUERY_SECONDS,
) -> list[int]:
    """
    Find the apps a table's or a report's rows name, among those the user's filter keeps.

    :param engine: The profile database, opened with :func:`open_reader`.
    :param name: The table or report.
    :param where: The user's filter; empty for none.
    :param strict: Whether a double-quoted name no column has is an error, rather than a string
        as in the grid: for a filter whose rows the user hasn't seen.
    :param seconds: How long the query may run.
    :return: Each appid once, sorted; a value naming no app (NULL, text, or below 1) is left out.
    :raise steam_manager.browse.sql.QueryError: When the name isn't a table or a report or has no
        ``appid`` column, the filter is refused, SQLite refuses or fails the query, or it runs
        past the time limit.
    """
    check_name(engine, name)
    with engine.connect() as connection:
        if "appid" not in connection.execute(_COLUMNS, {"name": name}).scalars().all():
            message = f"{name} has no appid column"
            raise QueryError(message)
    rows = select_text(name, columns=("appid",), where=where, order="")
    query = f'SELECT DISTINCT "appid" FROM (\n{rows}\n)'  # noqa: S608  # checked, run read-only
    with engine.connect() as connection, guarded(connection, seconds=seconds):
        try:
            with names_alone(connection) if strict else nullcontext():
                found = connection.exec_driver_sql(query).scalars().all()
        except DBAPIError as error:
            raise query_error(error, seconds) from error
    return sorted(value for value in found if isinstance(value, int) and value >= 1)


def _literal(words: str) -> str:
    """
    Write text as an SQL string.

    :param words: The text.
    :return: It between single quotes, each single quote in it doubled.
    """
    return "'" + words.replace("'", "''") + "'"


def _contains(words: str) -> str:
    r"""
    Write a LIKE pattern matching any text that holds this text, read with ``ESCAPE '\'``.

    :param words: The text to find.
    :return: The pattern, as an SQL string, its ``%``, ``_`` and ``\`` escaped.
    """
    escaped = words.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return _literal(f"%{escaped}%")


def column_filter(column: GridColumn, value: str) -> str:
    """
    Turn what the user set in a column's header filter into an SQL condition.

    A text column finds the value anywhere in it, unless the value starts with a comparison, such
    as ``>= 2020-01-01``, which compares it as text. A number column compares, ``=`` when no
    operator comes first. A flag takes ``yes`` or ``no``; a list, one of its names, with any space
    around it.

    :param column: The column, with its kind.
    :param value: The header filter's value.
    :return: The condition, its name quoted and its text escaped.
    :raise steam_manager.browse.sql.FragmentError: When the value is no number for a number
        column, or neither yes nor no for a flag.
    """
    name = quote_name(column.name)
    value = value if column.kind is ColumnKind.LIST else value.strip()
    compared = _OPERATOR.fullmatch(value)
    operator, operand = (compared[1], compared[2].strip()) if compared else ("", value)
    match column.kind:
        case ColumnKind.FLAG if value.lower() in {"yes", "no"}:
            return f"{name} = 1" if value.lower() == "yes" else f"coalesce({name}, 0) = 0"
        case ColumnKind.FLAG:
            message = f"the filter on {column.name} takes yes or no"
            raise FragmentError(message)
        case ColumnKind.NUMBER if _NUMBER.fullmatch(operand):
            return f"{name} {operator or '='} {operand}"
        case ColumnKind.NUMBER:
            message = f"the filter on {column.name} takes a number, such as 5 or >= 1000"
            raise FragmentError(message)
        case ColumnKind.LIST:
            return f"EXISTS (SELECT 1 FROM json_each({name}) WHERE value = {_literal(value)})"  # noqa: S608  # name quoted, text escaped
        case _ if operator:
            return f"{name} {operator} {_literal(operand)}"
        case _:
            return f"{name} LIKE {_contains(value)} ESCAPE '\\'"


def list_values(engine: Engine, name: str, column: str) -> list[str]:
    """
    List the names a list column holds, for its header filter to offer.

    :param engine: The profile database, opened with :func:`open_reader`.
    :param name: The table or report.
    :param column: One of :data:`LIST_COLUMNS`.
    :return: Each name once, sorted.
    :raise steam_manager.browse.sql.QueryError: When the column isn't a list column, the name
        isn't a table or a report, or SQLite fails the query or runs past the time limit.
    """
    if column not in LIST_COLUMNS:
        message = f"{column!r} isn't a list column"
        raise QueryError(message)
    check_name(engine, name)
    _check_columns(engine, name, [column])
    source, quoted = quote_name(name), quote_name(column)
    query = f"SELECT DISTINCT value FROM {source} AS t, json_each(t.{quoted})"  # noqa: S608  # names quoted and checked
    with engine.connect() as connection, guarded(connection, seconds=QUERY_SECONDS):
        try:
            found = connection.exec_driver_sql(query).scalars().all()
        except DBAPIError as error:
            raise query_error(error, QUERY_SECONDS) from error
    return sorted({str(each) for each in found if each not in {None, ""}})


def sorted_appids(
    engine: Engine, name: str, *, order: str, ties: str, seconds: float = QUERY_SECONDS
) -> list[int]:
    """
    Put a report's apps in the user's order, every row of it.

    A double-quoted name that no column has is an error: read as a string, it would sort nothing.

    :param engine: The profile database.
    :param name: The table or report, whose rows each name one app in an ``appid`` column.
    :param order: The user's ORDER BY, without the keywords.
    :param ties: The column that orders the rows the user's order leaves equal.
    :param seconds: How long the query may run.
    :return: The appids, in order.
    :raise steam_manager.browse.sql.QueryError: When the name isn't a table or a report, the order
        is empty or refused, SQLite refuses or fails the query, or it runs past the time limit.
    """
    check_name(engine, name)
    if not (order := check_fragment(order, what="the order")):
        message = "the order is empty: name a column to sort by"
        raise QueryError(message)
    # On a line of its own, the last term outlives a comment, and breaks a LIMIT off the order.
    query = select_text(name, columns=("appid",), where="", order=f"{order}\n, {quote_name(ties)}")
    with engine.connect() as connection, guarded(connection, seconds=seconds):
        try:
            with names_alone(connection):
                return list(connection.exec_driver_sql(query).scalars())
        except DBAPIError as error:
            raise query_error(error, seconds) from error
