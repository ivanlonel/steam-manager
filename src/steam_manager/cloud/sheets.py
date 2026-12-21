"""
Google Sheets' adapter: a cloud copy is a sheet of a spreadsheet, beside a sheet of its names.

The service account reaches the spreadsheets shared with it. A row is known by its place, so its
key is its number and a checksum of the cells that name its app: a row moved since it was read has
another.
"""

import json
import re
import zlib
from datetime import timedelta
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, ClassVar, Final, cast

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

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Mapping, Sequence
    from datetime import datetime

    import httpx2

    from steam_manager.cloud.google import ServiceKey
    from steam_manager.cloud.model import Value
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
        raise CloudError(message, advice="in Google Sheets, open the tab and copy the address")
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


def _key(number: int, values: Mapping[str, Value]) -> str:
    """
    Make a row's key.

    :param number: Its number in the sheet.
    :param values: Its cells.
    :return: The number, and a checksum of what names its app.
    """
    named = json.dumps([values.get("appid"), values.get(STORE_PAGE)]).encode()
    return f"{number}:{zlib.crc32(named):08x}"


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

    @staticmethod
    def link(text: str) -> str:
        """
        Read the id of a spreadsheet, and the tab a link opens, as :func:``sheets_link`` does.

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
            names without commas, which would split them, each once, every one.
        """
        if kind is CellKind.FLAG:
            return bool(value)
        if kind is CellKind.NAMES:
            named = (name.replace(",", ";") for name in cast("tuple[str, ...]", value) if name)
            return tuple(dict.fromkeys(named))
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

        :param target: The spreadsheet's id, and the tab's, as :func:``sheets_link`` reads them.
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
        title = tabs[sheet]
        lists = next((each for each, named in tabs.items() if named == f"{title} lists"), None)
        if lists is None:
            message = (
                f"the sheet {printable(title)} isn't a cloud copy steam-manager made: no sheet "
                f"{printable(title)} lists is beside it"
            )
            raise CloudError(message)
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
        :raise CloudError: When it can't be reached, as :meth:``schema`` says, or when two columns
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
            values = {
                name: _cell(name, cells[index] if index < len(cells) else "")
                for name, index in places.items()
            }
            if any(value not in {None, ()} for value in values.values()):
                held.append(HeldRow(_key(number, values), values, None))
        columns: dict[str, CellKind | None] = {name: None for name in headers if name}
        return Held(columns, _offered(rows[lists]), held, typed=False)

    async def _present(self, spreadsheet: str, sheet: int, lists: int) -> None:
        """
        Check that a copy's sheets are still in its spreadsheet.

        :param spreadsheet: The spreadsheet's id.
        :param sheet: The copy's sheet's id.
        :param lists: Its names' sheet's id.
        :raise CloudError: When either is gone.
        """
        tabs = await self._tabs(spreadsheet)
        if sheet not in tabs or lists not in tabs:
            message = (
                "the cloud copy's sheet, or the sheet of its names, is no longer in the "
                "spreadsheet: it was deleted"
            )
            raise CloudError(message, advice="remove the cloud copy and add it again")

    async def _tabs(self, spreadsheet: str) -> dict[int, str]:
        """
        Read a spreadsheet's sheets.

        :param spreadsheet: Its id.
        :return: Each sheet's title, by its id.
        :raise CloudError: When it can't be reached.
        :raise RequestFailedError: When the request failed.
        """
        fields = {"fields": "sheets.properties(sheetId,title)"}
        answer = await self._ask(f"{API}/{spreadsheet}", params=fields)
        return {
            each["properties"].get("sheetId", 0): each["properties"]["title"]
            for each in answer.get("sheets", ())
        }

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
    ) -> dict[str, Any]:
        """
        Send Google Sheets a request: a ``GET``, or a ``POST`` with a body.

        :param url: The endpoint.
        :param body: What to send, for a ``POST``.
        :param params: The query string's parameters, of a ``GET``.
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
            )
        response = await sent
        if response.status_code in _REFUSALS:
            raise self._refusal(response)
        return cast("dict[str, Any]", response.json())

    def _refusal(self, response: httpx2.Response) -> CloudError:
        """
        Read why Google Sheets refused a request.

        :param response: Its answer.
        :return: A :class:``RefusedError``, or another error for what would refuse every request.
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
