"""Work out what a cloud copy should hold: the apps and columns a preset of the games picks."""

import itertools
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, cast

from sqlalchemy import select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.sql.functions import coalesce

from steam_manager.browse.app_page import header_url
from steam_manager.browse.grid import (
    DEFAULT_COLUMNS,
    LIST_COLUMNS,
    ColumnKind,
    count_rows,
    grid_columns,
    guarded,
    names_alone,
    query_error,
    select_text,
)
from steam_manager.cloud.model import LISTS, STATUS, CellKind, CloudError, Column, Names, Row
from steam_manager.db.schema.apps import App
from steam_manager.db.schema.media import AppAsset
from steam_manager.db.user_tables import CustomList, TrackingStatus
from steam_manager.organize.common import BATCH, app_count
from steam_manager.presets import match_columns
from steam_manager.steam.webapi import STORE

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy import Connection, Engine

    from steam_manager.browse.grid import GridColumn
    from steam_manager.cloud.model import Value
    from steam_manager.db.reports.scores import Report
    from steam_manager.presets import GridPreset

__all__ = ["ALWAYS", "GAMES", "STORE_PAGE", "Wanted", "cell_kind", "copy_columns", "read_wanted"]

GAMES: Final = "v_games"
"""The report whose presets pick a copy's apps and columns."""
STORE_PAGE: Final = "store_page"
"""The column linking each app's store page, a name no column of the report has."""
ALWAYS: Final = (
    Column("name", CellKind.TITLE),
    Column("appid", CellKind.NUMBER),
    Column(STATUS, CellKind.CHOICE),
    Column("tracking_status_changed", CellKind.DATE),
    Column(LISTS, CellKind.NAMES),
    Column(STORE_PAGE, CellKind.LINK),
)
"""The columns every copy holds, whatever its preset shows: those an import reads, and the name."""

_DATES: Final = (
    "_at",
    "_cache_time",
    "_changed",
    "_date",
    "_date_added",
    "_end",
    "_ends",
    "_playtime",
    "_start",
    "_updated",
)
_KINDS: Final = {
    ColumnKind.NUMBER: CellKind.NUMBER,
    ColumnKind.FLAG: CellKind.FLAG,
    ColumnKind.LIST: CellKind.NAMES,
}


@dataclass(frozen=True, slots=True)
class Wanted:
    """What a cloud copy should hold."""

    columns: tuple[Column, ...]
    """Its columns: :data:`ALWAYS`, then the preset's others, in order."""
    names: Names
    """Every tracking status, in the user's order, and every custom list, by name."""
    rows: dict[int, Row]
    """Its apps, in the preset's order."""
    missing: list[str]
    """The columns the preset names and the report lacks, each once."""


def cell_kind(column: GridColumn) -> CellKind:
    """
    Tell what a cloud copy's column holds, from the report's.

    The reports declare dates and links as text, so the name tells them, as the test that lists
    them checks.

    :param column: The report's column.
    :return: Its kind.
    """
    if column.kind is not ColumnKind.TEXT:
        return _KINDS[column.kind]
    # Steam's img_icon_url is a hash, not an address.
    if column.name == "website" or (
        column.name.endswith("_url") and column.name != "img_icon_url"
    ):
        return CellKind.LINK
    return CellKind.DATE if column.name.endswith(_DATES) else CellKind.TEXT


def _value(column: Column, raw: Any) -> Value:  # noqa: ANN401  # what SQLite gives
    """
    Read a cell of the report as its kind.

    :param column: The column.
    :param raw: What SQLite gives.
    :return: The value.
    """
    if column.kind is CellKind.NAMES:
        separator = LIST_COLUMNS[column.name]
        if not raw:
            return ()
        names = json.loads(raw) if separator is None else raw.split(separator)
        # A store category Steam lists without naming it comes as null.
        return tuple(name for name in names if isinstance(name, str) and name)
    if raw is None or column.kind is CellKind.NUMBER:
        value: Value = raw
        return value
    return bool(raw) if column.kind is CellKind.FLAG else str(raw)


def _covers(connection: Connection, appids: Sequence[int]) -> dict[int, str]:
    """
    Address the apps' header images.

    :param connection: The profile database.
    :param appids: The apps.
    :return: The address of each one's, for those the store sent one for.
    """
    owner = coalesce(App.assets_appid, App.appid)
    query = (
        select(App.appid, owner, AppAsset.filename)
        .join(AppAsset, AppAsset.appid == App.appid)
        .where(AppAsset.kind == "header")
    )
    return {
        appid: header_url(shown, filename)
        for chunk in itertools.batched(appids, BATCH, strict=False)
        for appid, shown, filename in connection.execute(query.where(App.appid.in_(chunk)))
    }


def copy_columns(
    engine: Engine, report: Report, preset: GridPreset
) -> tuple[tuple[Column, ...], list[str]]:
    """
    Choose a copy's columns.

    :param engine: The profile database.
    :param report: The games' report.
    :param preset: The preset.
    :return: :data:`ALWAYS`, then the preset's others, or the grid's defaults when it names none;
        and the names it has that the report lacks, each once.
    """
    kinds = {
        column.name: cell_kind(column) for column in grid_columns(engine, GAMES, report=report)
    }
    asked = preset.columns or DEFAULT_COLUMNS[GAMES]
    found = match_columns(asked, kinds)
    taken = {column.name for column in ALWAYS}
    chosen = [name for name in dict.fromkeys(found) if name is not None and name not in taken]
    missing = [name for name, match in zip(asked, found, strict=True) if match is None]
    others = (Column(name, kinds[name]) for name in chosen)
    return (*ALWAYS, *others), list(dict.fromkeys(missing))


def _cells(
    connection: Connection, columns: Sequence[Column], preset: GridPreset, most: int
) -> list[dict[str, Value]]:
    """
    Run a preset over the games' report.

    :param connection: The profile database.
    :param columns: The report's columns to read.
    :param preset: The preset.
    :param most: The most apps the copy can hold.
    :return: Each app's values, by column, in the preset's order.
    :raise CloudError: When the preset keeps more apps than that; none is read.
    :raise steam_manager.browse.sql.QueryError: When the preset's filter or order is refused.
    """
    names = [column.name for column in columns]
    sql = select_text(GAMES, columns=names, where=preset.where, order=preset.order)
    try:
        with guarded(connection, seconds=None), names_alone(connection):
            if (kept := count_rows(connection, GAMES, preset.where)) > most:
                message = f"the preset keeps {app_count(kept)}, and a copy holds at most {most}"
                raise CloudError(message)
            return [
                {
                    column.name: _value(column, raw)
                    for column, raw in zip(columns, row, strict=True)
                }
                for row in connection.exec_driver_sql(sql)
            ]
    except DBAPIError as error:
        # Without a time limit nothing interrupts it, so the limit named is never read.
        raise query_error(error, 0) from error


def read_wanted(engine: Engine, report: Report, preset: GridPreset, *, most: int) -> Wanted:
    """
    Read what a cloud copy should hold, by running its preset as an export does.

    :param engine: The profile database.
    :param report: The games' report, as :func:`~steam_manager.db.reports.reports` builds it for
        the profile.
    :param preset: The preset.
    :param most: The most apps the copy can hold.
    :return: What it should hold.
    :raise CloudError: When the preset keeps more apps than that; none is read.
    :raise steam_manager.browse.sql.QueryError: When the preset's filter or order is refused, by
        the grid's checks or by SQLite; the message says why.
    """
    columns, missing = copy_columns(engine, report, preset)
    statuses = select(TrackingStatus.name).order_by(TrackingStatus.position)
    lists = select(CustomList.name).order_by(CustomList.name)
    with engine.connect() as connection:
        # One transaction, so that a status renamed meanwhile is renamed in all it reads or none.
        connection.exec_driver_sql("BEGIN")
        read = [column for column in columns if column.name != STORE_PAGE]
        rows = {cast("int", row["appid"]): row for row in _cells(connection, read, preset, most)}
        names = Names(tuple(connection.scalars(statuses)), tuple(connection.scalars(lists)))
        covers = _covers(connection, list(rows))
    return Wanted(
        columns,
        names,
        {
            appid: Row(appid, {**row, STORE_PAGE: f"{STORE}/app/{appid}/"}, covers.get(appid))
            for appid, row in rows.items()
        },
        missing,
    )
