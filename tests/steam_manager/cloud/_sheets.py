"""A Google Sheets for the tests: spreadsheets in memory, behind Google's token endpoint."""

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
        self.tabs: list[Tab] = list(tabs)
        """The spreadsheet's sheets, in order."""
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
            {"properties": {"sheetId": each.sheet_id, "title": each.title}} for each in self.tabs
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
