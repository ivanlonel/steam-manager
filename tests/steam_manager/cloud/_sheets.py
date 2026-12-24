"""A Google Sheets for the tests: spreadsheets in memory, behind Google's token endpoint."""

import copy
import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, cast

import httpx2

from tests.steam_manager.cloud._google import ACCESS, granted

if TYPE_CHECKING:
    from collections.abc import Callable

    from steam_manager.cloud.model import Value

SPREADSHEET: Final = "1SpreadsheetForTheTests0123456789abcdefABCD"
"""The test spreadsheet's id."""
_PREFIX: Final = "/v4/spreadsheets/"


@dataclass
class Tab:
    """A sheet of the spreadsheet."""

    sheet_id: int
    """Its id, which a link names as ``gid``."""
    title: str
    """Its name."""
    cells: list[list[Value]] = field(default_factory=list)
    """Its rows, from row 1, each its cells from column A; ``None`` or an empty text is empty."""
    rows: int = 1000
    """How many rows its grid has."""
    columns: int = 26
    """How many columns its grid has."""
    frozen: int = 0
    """How many rows at its top are frozen."""
    rules: dict[int, dict[str, Any]] = field(default_factory=dict)
    """Each dropdown's rule, by the column it is set on."""


class _RefusedError(Exception):
    """A request of a batch Google Sheets refuses, which undoes the batch."""


def error(status: int, message: str, reason: str = "") -> httpx2.Response:
    """
    Answer as a Google API refuses a request.

    :param status: The answer's status.
    :param message: What Google says.
    :param reason: The reason its details give, if any.
    :return: The answer.
    """
    details = [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": reason}]
    body = {"code": status, "message": message, "status": "REFUSED"}
    return httpx2.Response(status, json={"error": body | ({"details": details} if reason else {})})


def _shown(cells: list[list[Value]]) -> list[list[Value]]:
    """
    Give rows as the API reads them: empty cells as empty text, and no trailing empty one.

    :param cells: The rows.
    :return: Them, read.
    """
    rows: list[list[Value]] = [["" if cell is None else cell for cell in row] for row in cells]
    for row in rows:
        while row and row[-1] == "":
            row.pop()
    while rows and not rows[-1]:
        rows.pop()
    return rows


class FakeSheets:
    """A Google Sheets that answers the service account's requests, as the API does."""

    def __init__(self, *tabs: Tab, shared: bool = True, enabled: bool = True) -> None:
        r"""
        Hold the test spreadsheet.

        :param \*tabs: Its sheets, in order.
        :param shared: Whether it is shared with the service account.
        :param enabled: Whether the service account's project has the API on.
        """
        self.tabs: list[Tab] = copy.deepcopy(list(tabs))
        """The spreadsheet's sheets, in order: copies of those given, which the writes change."""
        self.shared = shared
        """Whether it is shared with the service account."""
        self.enabled = enabled
        """Whether the API is on."""
        self.asked: list[tuple[str, str, Any]] = []
        """Each request but the token's: its method, its path after the API's, and its body."""
        self.tokens = 0
        """How many tokens were asked."""
        self.fail: Callable[[httpx2.Request], httpx2.Response | None] = lambda _request: None
        """Gives an answer to send instead, or ``None``."""

    def tab(self, sheet_id: int) -> Tab:
        """
        Find a sheet.

        :param sheet_id: Its id.
        :return: It.
        """
        return next(each for each in self.tabs if each.sheet_id == sheet_id)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        """
        Answer a request.

        :param request: The request.
        :return: The answer.
        """
        if request.url.host == "oauth2.googleapis.com":
            self.tokens += 1
            return granted()
        path = request.url.path.removeprefix(_PREFIX)
        body = cast("dict[str, Any]", json.loads(request.content)) if request.content else {}
        self.asked.append((request.method, path, body or None))
        if (refused := self._refusal(request, path)) is not None:
            return refused
        if request.method == "GET":
            return self._properties()
        if path.endswith("/values:batchGetByDataFilter"):
            return self._values(body)
        if path.endswith(":batchUpdate"):
            return self._update(body["requests"])
        return error(400, f"no such method: {path}")

    def _refusal(self, request: httpx2.Request, path: str) -> httpx2.Response | None:
        """
        Refuse a request as Google Sheets would, or as the test asks.

        :param request: The request.
        :param path: Its path after the API's.
        :return: The refusal, or ``None`` when there is none.
        """
        if request.headers.get("Authorization") != f"Bearer {ACCESS}":
            return error(401, "Request had invalid authentication credentials.")
        if (answer := self.fail(request)) is not None:
            return answer
        if not self.enabled:
            return error(403, "Google Sheets API has not been used before", "SERVICE_DISABLED")
        if path.split("/", maxsplit=1)[0].split(":", maxsplit=1)[0] != SPREADSHEET:
            return error(404, "Requested entity was not found.")
        if not self.shared:
            return error(403, "The caller does not have permission")
        return None

    def _properties(self) -> httpx2.Response:
        """
        Answer the sheets' properties.

        :return: The answer.
        """
        sheets = [
            {
                "properties": {
                    "sheetId": each.sheet_id,
                    "title": each.title,
                    "gridProperties": {"rowCount": each.rows, "columnCount": each.columns},
                }
            }
            for each in self.tabs
        ]
        return httpx2.Response(200, json={"sheets": sheets})

    def _values(self, body: dict[str, Any]) -> httpx2.Response:
        """
        Answer the values of the ranges a request's filters select.

        :param body: The request.
        :return: The answer.
        """
        ranges = []
        for data_filter in body["dataFilters"]:
            grid = data_filter["gridRange"]
            cells = self.tab(grid["sheetId"]).cells
            rows = cells[grid.get("startRowIndex", 0) : grid.get("endRowIndex", len(cells))]
            value_range = {"majorDimension": body["majorDimension"], "values": _shown(rows)}
            ranges.append({"valueRange": value_range, "dataFilters": [data_filter]})
        return httpx2.Response(200, json={"spreadsheetId": SPREADSHEET, "valueRanges": ranges})

    def _update(self, requests: list[dict[str, Any]]) -> httpx2.Response:
        """
        Apply a batch of requests, all of them or, when one is refused, none.

        :param requests: The requests.
        :return: The answer.
        """
        kept = copy.deepcopy(self.tabs)
        applies = {
            "addSheet": self._add_sheet,
            "updateCells": self._update_cells,
            "appendCells": self._append_cells,
            "appendDimension": self._append_dimension,
            "deleteDimension": self._delete_dimension,
            "setDataValidation": self._set_rule,
        }
        try:
            for request in requests:
                [(kind, given)] = request.items()
                applies[kind](given)
        except _RefusedError as refused:
            self.tabs = kept
            return error(400, str(refused))
        return httpx2.Response(200, json={"spreadsheetId": SPREADSHEET, "replies": []})

    def _add_sheet(self, given: dict[str, Any]) -> None:
        """
        Add a sheet.

        :param given: The request.
        :raise _RefusedError: When its title or its id is taken, or it freezes every row.
        """
        properties = given["properties"]
        taken = {each.title.casefold() for each in self.tabs}
        if properties["title"].casefold() in taken:
            message = f'A sheet with the name "{properties["title"]}" already exists.'
            raise _RefusedError(message)
        if any(each.sheet_id == properties["sheetId"] for each in self.tabs):
            message = "a sheet with that id already exists"
            raise _RefusedError(message)
        grid = properties.get("gridProperties", {})
        tab = Tab(
            properties["sheetId"],
            properties["title"],
            rows=grid.get("rowCount", 1000),
            columns=grid.get("columnCount", 26),
            frozen=grid.get("frozenRowCount", 0),
        )
        if tab.frozen >= tab.rows:
            message = "You can't freeze all visible rows on the sheet."
            raise _RefusedError(message)
        self.tabs.append(tab)

    @staticmethod
    def _value(cell: dict[str, Any]) -> Value:
        """
        Read what a cell of a request holds.

        :param cell: The cell.
        :return: Its value, or ``None`` for a cleared cell.
        :raise _RefusedError: When it is a formula: steam-manager never writes one.
        """
        entered = cell.get("userEnteredValue")
        if entered is None:
            return None
        [(kind, value)] = entered.items()
        if kind not in {"stringValue", "numberValue", "boolValue"}:
            message = f"steam-manager wrote a {kind}"
            raise _RefusedError(message)
        return cast("Value", value)

    @staticmethod
    def _put(tab: Tab, row: int, column: int, value: Value) -> None:
        """
        Write a cell.

        :param tab: Its sheet.
        :param row: Its row's index.
        :param column: Its column's index.
        :param value: What it holds.
        :raise _RefusedError: When it is past the grid.
        """
        if row >= tab.rows or column >= tab.columns:
            message = f"Range ({tab.title}!R{row + 1}C{column + 1}) exceeds grid limits."
            raise _RefusedError(message)
        while len(tab.cells) <= row:
            tab.cells.append([])
        cells = tab.cells[row]
        while len(cells) <= column:
            cells.append(None)
        cells[column] = value

    def _update_cells(self, given: dict[str, Any]) -> None:
        """
        Write cells from a corner, or over a range whose other cells it clears.

        :param given: The request.
        :raise _RefusedError: When a cell is past the grid, or the request writes a formula.
        """
        if given["fields"] != "userEnteredValue":
            message = f"unexpected fields {given['fields']}"
            raise _RefusedError(message)
        at = given.get("start") or given["range"]
        tab = self.tab(at["sheetId"])
        top = at.get("rowIndex", at.get("startRowIndex", 0))
        left = at.get("columnIndex", at.get("startColumnIndex", 0))
        written = [[self._value(cell) for cell in row.get("values", ())] for row in given["rows"]]
        if "range" in given:
            right = at.get("endColumnIndex", tab.columns)
            for cells in tab.cells[top : at.get("endRowIndex")]:
                cells[left:right] = [None] * len(cells[left:right])
        for offset, row in enumerate(written):
            for column, value in enumerate(row):
                self._put(tab, top + offset, left + column, value)

    def _append_cells(self, given: dict[str, Any]) -> None:
        """
        Write rows after the last row holding data, growing the grid as needed.

        :param given: The request.
        :raise _RefusedError: When a cell is past the grid's columns, or is a formula.
        """
        if given["fields"] != "userEnteredValue":
            message = f"unexpected fields {given['fields']}"
            raise _RefusedError(message)
        tab = self.tab(given["sheetId"])
        filled = [
            index for index, row in enumerate(tab.cells) if any(c not in {None, ""} for c in row)
        ]
        start = filled[-1] + 1 if filled else 0
        for offset, row in enumerate(given["rows"]):
            tab.rows = max(tab.rows, start + offset + 1)
            for column, cell in enumerate(row.get("values", ())):
                self._put(tab, start + offset, column, self._value(cell))

    def _append_dimension(self, given: dict[str, Any]) -> None:
        """
        Grow a sheet's grid by rows or columns at its end.

        :param given: The request.
        """
        tab = self.tab(given["sheetId"])
        if given["dimension"] == "ROWS":
            tab.rows += given["length"]
        else:
            tab.columns += given["length"]

    def _delete_dimension(self, given: dict[str, Any]) -> None:
        """
        Delete rows or columns, with what they hold.

        :param given: The request.
        :raise _RefusedError: When it deletes every row that isn't frozen.
        """
        span = given["range"]
        tab = self.tab(span["sheetId"])
        start, end = span["startIndex"], span["endIndex"]
        if span["dimension"] == "ROWS":
            if end - start >= tab.rows - tab.frozen:
                message = "Sorry, it is not possible to delete all non-frozen rows."
                raise _RefusedError(message)
            del tab.cells[start:end]
            tab.rows -= end - start
            return
        for row in tab.cells:
            del row[start:end]
        tab.columns -= end - start
        tab.rules = {
            column - (end - start) if column >= end else column: rule
            for column, rule in tab.rules.items()
            if not start <= column < end
        }

    def _set_rule(self, given: dict[str, Any]) -> None:
        """
        Set a dropdown on a column, under its header.

        :param given: The request.
        :raise _RefusedError: When it covers anything but one column from row 2 down.
        """
        span = given["range"]
        if span.get("startRowIndex") != 1 or "endRowIndex" in span:
            message = "a dropdown covers a column under its header"
            raise _RefusedError(message)
        if span["endColumnIndex"] - span["startColumnIndex"] != 1:
            message = "a dropdown covers one column"
            raise _RefusedError(message)
        self.tab(span["sheetId"]).rules[span["startColumnIndex"]] = given["rule"]
