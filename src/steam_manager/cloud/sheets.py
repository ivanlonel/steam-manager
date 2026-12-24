"""
Google Sheets' adapter: a cloud copy is a sheet of a spreadsheet, beside a sheet of its names.

The service account reaches the spreadsheets shared with it. A row is known by its place, so its
key is its number and a checksum of the cells that name its app: a row moved since it was read has
another.
"""

import itertools
import json
import re
import secrets
import zlib
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, ClassVar, Final, NamedTuple, cast

from steam_manager.cloud.google import access_token
from steam_manager.cloud.model import (
    LISTS,
    STATUS,
    CellKind,
    CloudError,
    Found,
    Held,
    HeldRow,
    Names,
    RefusedError,
    printable,
)
from steam_manager.cloud.wanted import STORE_PAGE
from steam_manager.steam.webapi import is_json
from steam_manager.transport import RequestFailedError

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from datetime import datetime

    import httpx2

    from steam_manager.cloud.google import ServiceKey
    from steam_manager.cloud.model import Change, Column, Row, Value
    from steam_manager.transport import Transport

__all__ = ["API", "BATCH", "INTERVAL", "MOST_TEXT", "Sheets", "sheets_link"]

API: Final = "https://sheets.googleapis.com/v4/spreadsheets"
"""The API's address; a method such as ``:batchUpdate`` follows an id without a slash."""
INTERVAL: Final = 1.0
"""The seconds between requests: Google takes 60 reads and 60 writes a minute from a user."""
BATCH: Final = 1000
"""The rows a request writes: about 1 MB, under the 2 MB Google recommends a request holds."""
MOST_TEXT: Final = 50_000
"""The most characters a cell holds."""
_RENEW: Final = timedelta(minutes=5)
"""How long before a token expires another is asked."""
_REFUSALS: Final = frozenset({400, 401, 403, 404})
"""The statuses Google Sheets refuses a request with, which no retry changes."""
_NOT_DONE: Final = (HTTPStatus.TOO_MANY_REQUESTS,)
"""The status that says a write did nothing: any other failure can have saved it."""
_MOVED: Final = "rows were added, deleted, moved or sorted in the sheet since the preview"
"""Why a write stops at a row that isn't where the preview read it."""
_LINK: Final = re.compile(
    r"(?:(?:https?://)?docs\.google\.com/spreadsheets/(?:u/\d+/)?d/)?([\w-]{25,})(?:[/?#](.*))?",
    re.ASCII,
)
_TAB: Final = re.compile(r"(?:^|[?#&])gid=(\d+)", re.ASCII)
_READ: Final = {
    "majorDimension": "ROWS",
    "valueRenderOption": "UNFORMATTED_VALUE",
    "dateTimeRenderOption": "FORMATTED_STRING",
}
"""How values are read: as stored, so that a number never comes in the user's locale."""


def sheets_link(text: str) -> str:
    """
    Read the id of a Google spreadsheet, and the tab a link opens.

    :param text: The id, or a link Google Sheets shows in the address bar.
    :return: The id, then ``#`` and the tab's id when the link names one.
    :raise CloudError: When *text* is neither. The message doesn't repeat it.
    """
    if (link := _LINK.fullmatch(text.strip())) is None:
        message = "what was given isn't the link of a Google spreadsheet, nor its id"
        raise CloudError(message, advice="in Google Sheets, open the sheet and copy the address")
    tab = _TAB.search(link[2] or "")
    return f"{link[1]}#{tab[1]}" if tab else link[1]


def _parts(table: str) -> tuple[str, int, int]:
    """
    Read a copy's table.

    :param table: The spreadsheet's id, the copy's sheet's and its names' sheet's, by slashes.
    :return: The three.
    """
    spreadsheet, sheet, lists = table.split("/")
    return spreadsheet, int(sheet), int(lists)


def _names(value: Value) -> tuple[str, ...]:
    """
    Read the names in a cell, which a dropdown with multiple selections joins by commas.

    :param value: The cell, or the names.
    :return: Its names.
    """
    if isinstance(value, tuple):
        return value
    if value is None:
        return ()
    return tuple(name for part in str(value).split(",") if (name := part.strip()))


def _cell(column: str, value: object) -> Value:
    """
    Read a cell as the engine compares it.

    :param column: Its column.
    :param value: What the API gave: text, a number or a flag, or an empty text.
    :return: It: the lists as names, the status as text, an empty cell as none.
    """
    held = None if value == "" else cast("Value", value)
    if column == LISTS:
        return _names(held)
    if column == STATUS and held is not None:
        return str(held)
    return held


def _headers(rows: Sequence[Sequence[object]]) -> list[str]:
    """
    Read a sheet's headers.

    :param rows: Its rows, from row 1.
    :return: Row 1, as text.
    """
    return [str(header) for header in rows[0]] if rows else []


def _gone(missing: Iterable[str]) -> CloudError:
    """
    Tell of columns steam-manager writes that a sheet no longer has.

    :param missing: Their names.
    :return: The error that names them.
    """
    message = (
        "these columns were renamed or deleted in the sheet since the preview: "
        f"{', '.join(map(printable, sorted(missing)))}"
    )
    return CloudError(message, advice="export again")


def _places(headers: Sequence[str], managed: Collection[str]) -> dict[str, int]:
    """
    Find the columns steam-manager writes among a sheet's headers.

    :param headers: The headers, from column A.
    :param managed: The columns it writes.
    :return: Each one's index, of those there.
    :raise CloudError: When two columns share the header of one it writes.
    """
    places: dict[str, int] = {}
    shared: list[str] = []
    for index, header in enumerate(headers):
        if header in managed:
            if header in places:
                shared.append(header)
            places.setdefault(header, index)
    if shared:
        named = ", ".join(printable(name) for name in dict.fromkeys(shared))
        message = (
            f"the cloud copy has more than one column named {named}, which steam-manager writes"
        )
        raise CloudError(message, advice="rename or delete all but one of each in the sheet")
    return places


def _row(cells: Sequence[object], places: Mapping[str, int]) -> dict[str, Value]:
    """
    Read a row's managed cells.

    :param cells: Its cells, from column A, without the trailing empty ones.
    :param places: Each managed column's index.
    :return: Each one's value.
    """
    return {
        name: _cell(name, cells[index] if index < len(cells) else "")
        for name, index in places.items()
    }


def _drawn(taken: Collection[int]) -> tuple[int, int]:
    """
    Draw the ids of two new sheets.

    :param taken: Those the spreadsheet's sheets have.
    :return: Two others.
    """
    sheet, named = 0, 0
    while sheet in {0, *taken}:
        sheet = secrets.randbelow(2**31 - 1) + 1
    while named in {0, sheet, *taken}:
        named = secrets.randbelow(2**31 - 1) + 1
    return sheet, named


def _key(number: int, cells: Sequence[object], places: Mapping[str, int]) -> str:
    """
    Make a row's key.

    :param number: Its number in the sheet.
    :param cells: Its cells, from column A, without the trailing empty ones.
    :param places: Each managed column's index.
    :return: The number, and a checksum of what names its app; of all its cells when nothing
        does, so that a row naming no app is never taken for a note that moved to its place.
    """
    values = _row(cells, {name: places[name] for name in ("appid", STORE_PAGE) if name in places})
    named = [values.get("appid"), values.get(STORE_PAGE)]
    checked = named if any(value is not None for value in named) else list(cells)
    return f"{number}:{zlib.crc32(json.dumps(checked).encode()):08x}"


def _offered(rows: Sequence[Sequence[object]]) -> Names:
    """
    Read the names a copy's names' sheet offers.

    :param rows: Its rows, the headers first.
    :return: The statuses, from column A, and the lists, from column B.
    """
    statuses, lists = (
        tuple(str(row[index]) for row in rows[1:] if len(row) > index and row[index] != "")
        for index in (0, 1)
    )
    return Names(statuses, lists)


class _Grid(NamedTuple):
    """A sheet of a spreadsheet, as its properties give it."""

    title: str
    """Its name."""
    rows: int
    """How many rows its grid has."""
    columns: int
    """How many columns its grid has."""


class _Layout(NamedTuple):
    """Where a copy's columns and rows were, read before its rows are written."""

    places: dict[str, int]
    """Each managed column's index."""
    width: int
    """How many columns its headers span."""
    keys: frozenset[str]
    """The key of each row."""

    def row(self, key: str) -> int:
        """
        Find a row the preview read.

        :param key: Its key.
        :return: Its number in the sheet.
        :raise CloudError: When no row has that key: a row moved since the preview.
        """
        if key not in self.keys:
            raise CloudError(_MOVED, advice="export again")
        return int(key.partition(":")[0])


def _entered(value: Value) -> dict[str, Any]:
    """
    Make a cell of a request, typed, so that no text is read as a formula.

    :param value: What it holds.
    :return: The cell: none clears it.
    """
    if value is None or value == ():
        return {}
    if isinstance(value, bool):
        typed: dict[str, Value] = {"boolValue": value}
    elif isinstance(value, int | float):
        typed = {"numberValue": value}
    else:
        typed = {"stringValue": ", ".join(value) if isinstance(value, tuple) else value}
    return {"userEnteredValue": typed}


def _cells(sheet: int, row: int, column: int, *rows: Iterable[Value]) -> dict[str, Any]:
    r"""
    Write cells from one, across and down.

    :param sheet: Their sheet's id.
    :param row: The first one's row's index.
    :param column: Its column's index.
    :param \*rows: Their rows' values.
    :return: The request.
    """
    corner = {"sheetId": sheet, "rowIndex": row, "columnIndex": column}
    written = [{"values": [_entered(value) for value in values]} for values in rows]
    return {"updateCells": {"start": corner, "rows": written, "fields": "userEnteredValue"}}


def _offering(lists: int, names: Names) -> dict[str, Any]:
    """
    Write the names a copy offers over those its names' sheet held, clearing the rest.

    :param lists: The names' sheet's id.
    :param names: The statuses, in column A, and the lists, in column B.
    :return: The request.
    """
    rows = [[STATUS, LISTS], *itertools.zip_longest(names.statuses, names.lists)]
    span = {"sheetId": lists, "startRowIndex": 0, "startColumnIndex": 0, "endColumnIndex": 2}
    written = [{"values": [_entered(value) for value in row]} for row in rows]
    return {"updateCells": {"range": span, "rows": written, "fields": "userEnteredValue"}}


def _dropdowns(sheet: int, headers: Sequence[str], lists: str) -> list[dict[str, Any]]:
    """
    Offer the names of a copy's names' sheet in its status and lists columns.

    :param sheet: The copy's sheet's id.
    :param headers: Its headers, as they are once the requests before these are applied.
    :param lists: The names' sheet's name.
    :return: The requests: a dropdown on each, the lists' taking several names as chips.
    """
    quoted = lists.replace("'", "''")
    requests = []
    for name, letter in ((STATUS, "A"), (LISTS, "B")):
        column = headers.index(name)
        condition: dict[str, Any] = {
            "type": "ONE_OF_RANGE",
            "values": [{"userEnteredValue": f"='{quoted}'!{letter}2:{letter}"}],
        }
        rule: dict[str, Any] = {"condition": condition, "strict": False, "showCustomUi": True}
        if name == LISTS:
            condition["allowMultipleSelections"] = True
            rule["customUiMode"] = "CHIP"
        span = {
            "sheetId": sheet,
            "startRowIndex": 1,
            "startColumnIndex": column,
            "endColumnIndex": column + 1,
        }
        requests.append({"setDataValidation": {"range": span, "rule": rule}})
    return requests


def _new_sheet(sheet: int, title: str, rows: int, columns: int) -> dict[str, Any]:
    """
    Add a sheet, its first row frozen.

    :param sheet: Its id.
    :param title: Its name.
    :param rows: Its grid's rows: at least 2, as no grid is only its frozen rows.
    :param columns: Its grid's columns.
    :return: The request.
    """
    grid = {"rowCount": max(rows, 2), "columnCount": columns, "frozenRowCount": 1}
    properties = {"sheetId": sheet, "title": title, "gridProperties": grid}
    return {"addSheet": {"properties": properties}}


def _grow(sheet: int, dimension: str, length: int) -> dict[str, Any]:
    """
    Add rows or columns at the end of a sheet's grid.

    :param sheet: Its id.
    :param dimension: ``ROWS`` or ``COLUMNS``.
    :param length: How many.
    :return: The request.
    """
    return {"appendDimension": {"sheetId": sheet, "dimension": dimension, "length": length}}


def _delete(sheet: int, dimension: str, index: int) -> dict[str, Any]:
    """
    Delete a row or a column of a sheet, with its cells.

    :param sheet: Its id.
    :param dimension: ``ROWS`` or ``COLUMNS``.
    :param index: Its index.
    :return: The request.
    """
    span = {"sheetId": sheet, "dimension": dimension, "startIndex": index, "endIndex": index + 1}
    return {"deleteDimension": {"range": span}}


def _is_answer(response: httpx2.Response) -> str | None:
    """
    Tell whether an answer is one to read: JSON, or a refusal, which can be a proxy's page.

    :param response: The answer.
    :return: ``None`` when it is, else what it isn't.
    """
    return is_json(response) if response.is_success else None


class Sheets:
    """Google Sheets, reached with a service account's key."""

    title: ClassVar[str] = "Google Sheets"
    """Its name."""
    holder: ClassVar[str] = "sheet"
    """What holds a copy's rows."""
    creates: ClassVar[str] = (
        "It adds the sheet, with {columns} columns, and the sheet of its names to the spreadsheet."
    )
    """The preview's line for a first export."""
    starts: ClassVar[str] = "its first export adds its sheet to the spreadsheet"
    """What a copy added for a spreadsheet gets."""
    instead: ClassVar[str] = (
        "give the link of another sheet of the spreadsheet instead, and the first export adds the "
        "copy's own"
    )
    """What to give instead of the link of a sheet steam-manager didn't make."""
    on_adding: ClassVar[str] = ""
    """Nothing to say of the rows it adds."""
    on_dropping: ClassVar[str] = ""
    """Nothing to say of the columns it drops: they go with their cells."""
    batch: ClassVar[int] = BATCH
    """The rows a request writes."""
    per_minute: ClassVar[int] = 60
    """The writes it takes a minute."""
    most_rows: ClassVar[int] = 10_000
    """The most apps a copy holds, as in Notion (the owner, 2026-12-20)."""
    most_names: ClassVar[int | None] = None
    """No limit to the names in a cell but its text's."""
    most_options: ClassVar[int | None] = None
    """No limit to the names a dropdown offers."""
    covers: ClassVar[bool] = False
    """No row shows an image (the owner, 2026-12-20)."""
    folds: ClassVar[bool] = False
    """It tells names apart by their case."""

    def __init__(
        self, transport: Transport, key: ServiceKey, *, now: Callable[[], datetime]
    ) -> None:
        """
        Reach Google Sheets as a service account.

        :param transport: Sends the requests.
        :param key: The service account's key.
        :param now: Tells the time, in UTC.
        """
        self._transport = transport
        self._key = key
        self._now = now
        self._token: tuple[str, datetime] | None = None
        # An instance writes one copy, so one layout is kept, and read again once it changed.
        self._layout: _Layout | None = None

    @staticmethod
    def link(text: str) -> str:
        """
        Read the id of a spreadsheet, and the tab a link opens, as :func:`sheets_link` does.

        :param text: The id, or a link to it.
        :return: The id, and the tab's.
        """
        return sheets_link(text)

    @staticmethod
    def settle(kind: CellKind, value: Value) -> Value:
        """
        Make a value what Google Sheets gives back once it is written, so the two can be compared.

        :param kind: What its column holds.
        :param value: The value.
        :return: It: an empty text as none, cut to what a cell holds, an unknown flag as no, and
            names without commas, which would split them, and without the spaces around them,
            which a cell's names lose, each once, every one.
        """
        if kind is CellKind.FLAG:
            return bool(value)
        if kind is CellKind.NAMES:
            named = (name.strip().replace(",", ";") for name in cast("tuple[str, ...]", value))
            return tuple(dict.fromkeys(name for name in named if name))
        if isinstance(value, str):
            return value[:MOST_TEXT] or None
        return value

    @staticmethod
    def same(kind: CellKind, wanted: Value, held: Value) -> bool:
        """
        Tell whether a cell already holds a value.

        :param kind: What its column holds.
        :param wanted: The value, settled.
        :param held: What the cell holds.
        :return: Whether writing it would change nothing: a cell's names have no order, and a
            name in other capitals is another.
        """
        if kind is CellKind.NAMES:
            return set(_names(wanted)) == set(_names(held))
        return wanted == held

    async def find(self, target: str) -> Found:
        """
        Tell whether a link opens a copy's sheet, or the spreadsheet a copy goes in.

        :param target: The spreadsheet's id, and the tab's, as :func:`sheets_link` reads them.
        :return: The copy's sheet when the tab's row 1 holds ``appid``; else the spreadsheet.
        :raise CloudError: When the service account can't reach it, or when a copy's sheet has no
            sheet of its names beside it.
        :raise RequestFailedError: When a request failed.
        """
        spreadsheet, _, tab = target.partition("#")
        tabs = await self._tabs(spreadsheet)
        sheet = int(tab) if tab else None
        if sheet is None or sheet not in tabs:
            return Found(spreadsheet, "")
        rows = (await self._values(spreadsheet, {"sheetId": sheet, "endRowIndex": 1}))[sheet]
        if "appid" not in _headers(rows):
            return Found(spreadsheet, "")
        title = tabs[sheet].title
        named = f"{title} lists".casefold()
        lists = next((each for each, grid in tabs.items() if grid.title.casefold() == named), None)
        if lists is None:
            message = (
                f"the sheet {printable(title)} isn't a cloud copy steam-manager made: no sheet "
                f"{printable(title)} lists is beside it"
            )
            advice = (
                f"if you renamed it, rename the sheet of its names to {printable(title)} lists"
            )
            raise CloudError(message, advice=advice)
        return Found(spreadsheet, f"{spreadsheet}/{sheet}/{lists}")

    async def schema(self, table: str) -> Held:
        """
        Read a copy's columns and the names it offers, without its rows.

        :param table: The copy's spreadsheet and sheets.
        :return: What it holds, with no row: every header, none typed.
        :raise CloudError: When a sheet of it was deleted, or the spreadsheet can't be reached.
        :raise RequestFailedError: When a request failed.
        """
        spreadsheet, sheet, lists = _parts(table)
        await self._present(spreadsheet, sheet, lists)
        rows = await self._values(
            spreadsheet, {"sheetId": sheet, "endRowIndex": 1}, {"sheetId": lists}
        )
        columns: dict[str, CellKind | None] = {
            name: None for name in _headers(rows[sheet]) if name
        }
        return Held(columns, _offered(rows[lists]), [], typed=False)

    async def read(self, table: str, managed: Collection[str]) -> Held:
        """
        Read a copy, its rows in the sheet's order, top to bottom.

        A row whose managed cells are all empty isn't one of the copy's: it holds the user's own,
        such as a note or a total under the data.

        :param table: The copy's spreadsheet and sheets.
        :param managed: The columns to read in each row: the others are the user's own.
        :return: What it holds.
        :raise CloudError: When it can't be reached, as :meth:`schema` says, or when two columns
            share the header of one it writes.
        :raise RequestFailedError: When a request failed.
        """
        spreadsheet, sheet, lists = _parts(table)
        await self._present(spreadsheet, sheet, lists)
        rows = await self._values(spreadsheet, {"sheetId": sheet}, {"sheetId": lists})
        headers = _headers(rows[sheet])
        places = _places(headers, managed)
        held: list[HeldRow] = []
        for number, cells in enumerate(rows[sheet][1:], 2):
            values = _row(cells, places)
            if any(value not in {None, ()} for value in values.values()):
                held.append(HeldRow(_key(number, cells, places), values, None))
        columns: dict[str, CellKind | None] = {name: None for name in headers if name}
        return Held(columns, _offered(rows[lists]), held, typed=False)

    async def create(
        self, target: str, title: str, columns: Sequence[Column], names: Names
    ) -> str:
        """
        Add a copy's sheet and the sheet of its names to a spreadsheet, in one request.

        :param target: The spreadsheet's id.
        :param title: The copy's name, which its sheet takes.
        :param columns: Its columns, in order.
        :param names: The statuses and lists its dropdowns offer.
        :return: Its table: the spreadsheet's id and the two sheets'.
        :raise CloudError: When the spreadsheet has a sheet of either name, or can't be reached, or
            may have added the sheets though the request failed.
        :raise RequestFailedError: When Google Sheets was too busy to add them.
        """
        tabs = await self._tabs(target)
        lists = f"{title} lists"
        for grid in tabs.values():
            # Google Sheets takes two names that differ only in case for one.
            if grid.title.casefold() in {title.casefold(), lists.casefold()}:
                message = f"the spreadsheet already has a sheet named {printable(grid.title)}"
                advice = (
                    "rename that sheet, which can be another cloud copy's, or this copy, then "
                    "export again"
                )
                raise CloudError(message, advice=advice)
        sheet, named = _drawn(tabs)
        headers = [column.name for column in columns]
        requests = [
            _new_sheet(sheet, title, 2, len(headers)),
            _new_sheet(named, lists, 1 + max(len(names.statuses), len(names.lists)), 2),
            _cells(sheet, 0, 0, headers),
            _offering(named, names),
            *_dropdowns(sheet, headers, lists),
        ]
        try:
            await self._update(target, requests, once=True)
        except RequestFailedError as error:
            if error.status in _NOT_DONE:
                raise
            message = f"{error}; Google Sheets may have created the sheets all the same"
            advice = (
                f"look in the spreadsheet for the sheets {printable(title)} and "
                f"{printable(lists)}, and delete them before you try again"
            )
            raise CloudError(message, advice=advice) from error
        return f"{target}/{sheet}/{named}"

    async def shape(
        self, table: str, *, add: Sequence[Column] = (), drop: Iterable[str] = (), names: Names
    ) -> None:
        """
        Add columns at a copy's right end, delete others with their cells, and offer the names.

        :param table: The copy's spreadsheet and sheets.
        :param add: The columns to add.
        :param drop: The columns to delete.
        :param names: The statuses and lists its dropdowns offer from now on.
        :raise CloudError: When it can't be reached, as :meth:`schema` says, or when its status or
            lists column was renamed or deleted since the preview: nothing is changed.
        :raise RequestFailedError: When the request failed: it may have changed them.
        """
        spreadsheet, sheet, lists = _parts(table)
        tabs = await self._present(spreadsheet, sheet, lists)
        headers = _headers(
            (await self._values(spreadsheet, {"sheetId": sheet, "endRowIndex": 1}))[sheet]
        )
        if not {STATUS, LISTS} <= set(headers):
            raise _gone({STATUS, LISTS}.difference(headers))
        gone = sorted(_places(headers, set(drop)).values(), reverse=True)
        kept = [header for index, header in enumerate(headers) if index not in gone]
        requests = [_delete(sheet, "COLUMNS", index) for index in gone]
        if add:
            # At the grid's end, in columns no one has filled.
            right = tabs[sheet].columns - len(gone)
            requests += [
                _grow(sheet, "COLUMNS", len(add)),
                _cells(sheet, 0, right, [column.name for column in add]),
            ]
        needed = 1 + max(len(names.statuses), len(names.lists))
        if needed > tabs[lists].rows:
            requests.append(_grow(lists, "ROWS", needed - tabs[lists].rows))
        requests += [_offering(lists, names), *_dropdowns(sheet, kept, tabs[lists].title)]
        self._layout = None
        await self._update(spreadsheet, requests, once=True)

    async def add_rows(self, table: str, rows: Sequence[Row], columns: Sequence[Column]) -> None:
        """
        Add rows under the last row that holds anything, in one request.

        :param table: The copy's spreadsheet and sheets.
        :param rows: The rows, settled.
        :param columns: The copy's columns.
        :raise CloudError: When a column was renamed since the preview, or the copy can't be
            reached.
        :raise RequestFailedError: When the request failed: it may have added them.
        """
        spreadsheet, sheet, _ = _parts(table)
        self._layout = None  # columns may have moved since the additions before these
        layout = await self._laid(table, columns)
        written = []
        for row in rows:
            cells: list[dict[str, Any]] = [{} for _ in range(layout.width)]
            for name, value in row.values.items():
                cells[layout.places[name]] = _entered(value)
            written.append({"values": cells})
        appended = {"sheetId": sheet, "rows": written, "fields": "userEnteredValue"}
        await self._update(spreadsheet, [{"appendCells": appended}], once=True)

    async def change_rows(
        self, table: str, changes: Sequence[Change], columns: Sequence[Column]
    ) -> None:
        """
        Change cells of rows, in one request.

        :param table: The copy's spreadsheet and sheets.
        :param changes: Each row's key and the values that change, settled.
        :param columns: The copy's columns.
        :raise CloudError: When a row moved or a column was renamed since the preview, or the copy
            can't be reached: nothing is changed.
        :raise RequestFailedError: When the request failed.
        """
        spreadsheet, sheet, _ = _parts(table)
        self._layout = None  # rows may have moved since the changes before these
        layout = await self._laid(table, columns)
        requests = [
            _cells(sheet, layout.row(change.key) - 1, layout.places[name], [value])
            for change in changes
            for name, value in change.values.items()
        ]
        await self._update(spreadsheet, requests, once=False)

    async def remove_rows(self, table: str, keys: Sequence[str]) -> None:
        """
        Delete rows with their cells, the lowest first, in one request.

        :param table: The copy's spreadsheet and sheets.
        :param keys: The rows' keys.
        :raise CloudError: When a row moved since the preview, or the copy can't be reached:
            nothing is deleted.
        :raise RequestFailedError: When the request failed: it may have deleted them.
        """
        spreadsheet, sheet, _ = _parts(table)
        self._layout = None  # rows may have moved since the changes read them
        numbers = sorted(map((await self._laid(table, ())).row, keys), reverse=True)
        # ponytail: a spare row each time, as Google Sheets deletes every unfrozen row of none, and
        # rows added later fill it; read the grid's size first if empty rows ever pile up.
        requests = [_grow(sheet, "ROWS", 1), *(_delete(sheet, "ROWS", row - 1) for row in numbers)]
        self._layout = None
        await self._update(spreadsheet, requests, once=True)

    async def _laid(self, table: str, columns: Sequence[Column]) -> _Layout:
        """
        Read where a copy's columns and rows are, again only once that changed.

        :param table: The copy's spreadsheet and sheets.
        :param columns: The columns to write, besides those that name an app.
        :return: Where they are.
        :raise CloudError: When one of them is no longer in the sheet, or two columns share the
            header of one, or the copy can't be reached.
        :raise RequestFailedError: When a request failed.
        """
        named = {"appid", STORE_PAGE, *(column.name for column in columns)}
        if self._layout is None or not named <= self._layout.places.keys():
            spreadsheet, sheet, lists = _parts(table)
            await self._present(spreadsheet, sheet, lists)
            rows = (await self._values(spreadsheet, {"sheetId": sheet}))[sheet]
            headers = _headers(rows)
            places = _places(headers, named)
            if missing := named - places.keys():
                raise _gone(missing)
            keys = frozenset(
                _key(number, cells, places) for number, cells in enumerate(rows[1:], 2)
            )
            self._layout = _Layout(places, len(headers), keys)
        return self._layout

    async def _update(
        self, spreadsheet: str, requests: Sequence[Mapping[str, Any]], *, once: bool
    ) -> None:
        """
        Change a spreadsheet: all the requests are applied, or none.

        :param spreadsheet: Its id.
        :param requests: The changes, in order.
        :param once: Whether to send them again only when Google Sheets says it did nothing, as
            changes that went twice would change something else.
        :raise CloudError: When it can't be reached.
        :raise RefusedError: When Google Sheets refuses them.
        :raise RequestFailedError: When the request failed.
        """
        await self._ask(f"{API}/{spreadsheet}:batchUpdate", {"requests": requests}, once=once)

    async def _present(self, spreadsheet: str, sheet: int, lists: int) -> dict[int, _Grid]:
        """
        Check that a copy's sheets are still in its spreadsheet.

        :param spreadsheet: The spreadsheet's id.
        :param sheet: The copy's sheet's id.
        :param lists: Its names' sheet's id.
        :return: The spreadsheet's sheets, by their ids.
        :raise CloudError: When either is gone.
        """
        tabs = await self._tabs(spreadsheet)
        if sheet not in tabs or lists not in tabs:
            message = (
                "the cloud copy's sheet, or the sheet of its names, is no longer in the "
                "spreadsheet: it was deleted"
            )
            advice = (
                "undo that in Google Sheets; or remove the cloud copy, delete what is left of its "
                "two sheets, and add it again with the spreadsheet's link"
            )
            raise CloudError(message, advice=advice)
        return tabs

    async def _tabs(self, spreadsheet: str) -> dict[int, _Grid]:
        """
        Read a spreadsheet's sheets.

        :param spreadsheet: Its id.
        :return: Each sheet's name and size, by its id.
        :raise CloudError: When it can't be reached.
        :raise RequestFailedError: When the request failed.
        """
        fields = {
            "fields": "sheets.properties(sheetId,title,gridProperties(rowCount,columnCount))"
        }
        answer = await self._ask(f"{API}/{spreadsheet}", params=fields)
        tabs: dict[int, _Grid] = {}
        for each in answer.get("sheets", ()):
            properties = each["properties"]
            grid = properties.get("gridProperties", {})
            tabs[properties.get("sheetId", 0)] = _Grid(
                properties["title"], grid.get("rowCount", 0), grid.get("columnCount", 0)
            )
        return tabs

    async def _values(
        self, spreadsheet: str, *grids: Mapping[str, int]
    ) -> dict[int, list[list[object]]]:
        r"""
        Read the values in some ranges of a spreadsheet.

        :param spreadsheet: Its id.
        :param \*grids: The ranges, each of one sheet.
        :return: Each range's rows, by its sheet's id, without trailing empty cells.
        :raise CloudError: When it can't be reached.
        :raise RequestFailedError: When the request failed.
        """
        body = {"dataFilters": [{"gridRange": dict(grid)} for grid in grids], **_READ}
        answer = await self._ask(f"{API}/{spreadsheet}/values:batchGetByDataFilter", body)
        got: dict[int, list[list[object]]] = {grid.get("sheetId", 0): [] for grid in grids}
        for matched in answer.get("valueRanges", ()):
            sheet = matched["dataFilters"][0]["gridRange"].get("sheetId", 0)
            got[sheet] = matched["valueRange"].get("values", [])
        return got

    async def _bearer(self) -> str:
        """
        Give the token requests go with, asking another when it is near its end.

        :return: The token.
        :raise CloudError: When Google refuses the key.
        :raise RequestFailedError: When no token came.
        """
        if self._token is None or self._now() >= self._token[1] - _RENEW:
            self._token = await access_token(self._transport, self._key, self._now())
        return self._token[0]

    async def _ask(
        self,
        url: str,
        body: Mapping[str, Any] | None = None,
        *,
        params: Mapping[str, str] | None = None,
        once: bool = False,
    ) -> dict[str, Any]:
        """
        Send Google Sheets a request: a ``GET``, or a ``POST`` with a body.

        :param url: The endpoint.
        :param body: What to send, for a ``POST``.
        :param params: The query string's parameters, of a ``GET``.
        :param once: Whether to send it again only when Google Sheets says it did nothing.
        :return: The answer.
        :raise RefusedError: When Google Sheets refuses this request.
        :raise CloudError: When it would refuse any.
        :raise RequestFailedError: When the request failed.
        """
        headers = {"Authorization": f"Bearer {await self._bearer()}"}
        if body is None:
            sent = self._transport.get(
                url,
                interval=INTERVAL,
                params=params,
                headers=headers,
                check=_is_answer,
                allow=_REFUSALS,
            )
        else:
            headers["Content-Type"] = "application/json"
            sent = self._transport.post(
                url,
                interval=INTERVAL,
                content=json.dumps(body),
                headers=headers,
                check=_is_answer,
                allow=_REFUSALS,
                retry=_NOT_DONE if once else True,
            )
        response = await sent
        if response.status_code in _REFUSALS:
            raise self._refusal(response)
        return cast("dict[str, Any]", response.json())

    def _refusal(self, response: httpx2.Response) -> CloudError:
        """
        Read why Google Sheets refused a request.

        :param response: Its answer.
        :return: A :class:`~steam_manager.cloud.model.RefusedError`, or another error for what
            would refuse every request.
        """
        said = response.json() if is_json(response) is None else {}
        error = said.get("error") if isinstance(said, dict) else None
        error = error if isinstance(error, dict) else {}
        reasons = {
            each.get("reason") for each in error.get("details", ()) if isinstance(each, dict)
        }
        share = f"share it with {self._key.client_email} as an editor"
        status = response.status_code
        if status == HTTPStatus.UNAUTHORIZED:
            message = "Google Sheets refused the service account's token"
            return CloudError(message, advice="run steam-manager google keep <key file>")
        if status == HTTPStatus.FORBIDDEN and "SERVICE_DISABLED" in reasons:
            message = "the Google Sheets API is off in the service account's project"
            advice = "enable the Google Sheets API in the service account's Google Cloud project"
            return CloudError(message, advice=advice)
        if status == HTTPStatus.FORBIDDEN:
            message = "the service account isn't an editor of the spreadsheet"
            return CloudError(message, advice=share)
        if status == HTTPStatus.NOT_FOUND:
            message = "Google Sheets finds no spreadsheet there"
            return CloudError(message, advice=f"check the link, and {share}")
        reason = str(error.get("message") or f"HTTP {response.status_code}")
        return RefusedError(response.status_code, f"Google Sheets refused it: {printable(reason)}")
