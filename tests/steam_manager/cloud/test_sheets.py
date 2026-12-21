"""Tests for cloud copies in Google Sheets: links, finding a copy, and reading it."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

import pytest

from steam_manager.cloud.model import CellKind, CloudError, Found, Held, Names, RefusedError
from steam_manager.cloud.sheets import MOST_TEXT, Sheets, sheets_link
from tests._fakes import FakeClock, transport_for
from tests.steam_manager.cloud._google import EMAIL, KEY
from tests.steam_manager.cloud._sheets import SPREADSHEET, FakeSheets, Tab, error

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Coroutine, Sequence

    from steam_manager.cloud.model import Value

NOW: Final = datetime(2026, 12, 20, 12, tzinfo=UTC)
"""The time the tests run at."""
TABLE: Final = f"{SPREADSHEET}/5/6"
"""The copy's sheet, 5, and its lists' sheet, 6."""
HEADERS: Final = ["name", "appid", "tracking_status", "custom_lists", "store_page"]
"""The columns every copy has."""
MANAGED: Final = ("name", "appid", "tracking_status", "custom_lists", "store_page")
"""The columns the last export wrote."""
LISTS: Final = Tab(
    6,
    "Games lists",
    [["tracking_status", "custom_lists"], ["Backlog", "Co-op"], ["Playing", "Solo"], ["Done"]],
)
"""The copy's lists' sheet."""


def games(*rows: Sequence[Value], headers: Sequence[Value] | None = None) -> Tab:
    r"""
    Make the copy's sheet.

    :param \*rows: Its rows under the headers.
    :param headers: Its row 1.
    :return: The sheet.
    """
    return Tab(5, "Games", [list(HEADERS if headers is None else headers), *map(list, rows)])


def asking[T](
    fake: FakeSheets, ask: Callable[[Sheets], Coroutine[None, None, T]], now: datetime = NOW
) -> T:
    """
    Ask Google Sheets something.

    :param fake: The spreadsheet.
    :param ask: What to ask.
    :param now: The time.
    :return: What it answered.
    """
    sheets = Sheets(transport_for(fake, FakeClock()), KEY, now=lambda: now)
    return asyncio.run(ask(sheets))


def reading(fake: FakeSheets, managed: Collection[str] = MANAGED) -> Held:
    """
    Read the copy.

    :param fake: The spreadsheet.
    :param managed: The columns to read.
    :return: What it holds.
    """
    return asking(fake, lambda sheets: sheets.read(TABLE, managed))


@pytest.mark.parametrize(
    ("text", "read"),
    [
        (
            f"https://docs.google.com/spreadsheets/d/{SPREADSHEET}/edit?gid=5#gid=5",
            f"{SPREADSHEET}#5",
        ),
        (f"https://docs.google.com/spreadsheets/d/{SPREADSHEET}/edit#gid=5", f"{SPREADSHEET}#5"),
        (f"https://docs.google.com/spreadsheets/d/{SPREADSHEET}", SPREADSHEET),
        (f" {SPREADSHEET} ", SPREADSHEET),
    ],
    ids=["a tab's link", "a tab's link without a query", "the spreadsheet's link", "the id"],
)
def test_sheets_link_reads_the_id_and_the_tab(text: str, read: str) -> None:
    """A spreadsheet's link gives its id, and the tab it opens when it names one."""
    assert sheets_link(text) == read


@pytest.mark.parametrize(
    "text",
    ["https://www.notion.so/Games-0123456789abcdef0123456789abcdef", "a sheet?secret-key=1"],
    ids=["a Notion link", "junk"],
)
def test_a_link_to_no_spreadsheet_is_refused_unquoted(text: str) -> None:
    """Text that isn't a spreadsheet's link or id is refused, and not repeated."""
    with pytest.raises(CloudError) as caught:
        sheets_link(text)

    assert "isn't the link of a Google spreadsheet" in str(caught.value)
    assert text not in f"{caught.value} {caught.value.advice}"


def test_find_takes_a_tab_holding_appid_as_a_copy() -> None:
    """A link to a tab whose row 1 holds appid names a copy's sheet and its lists' sheet."""
    fake = FakeSheets(Tab(0, "Notes"), games(), LISTS)

    assert asking(fake, lambda sheets: sheets.find(f"{SPREADSHEET}#5")) == Found(
        SPREADSHEET, TABLE
    )


@pytest.mark.parametrize("target", [f"{SPREADSHEET}#0", f"{SPREADSHEET}#9", SPREADSHEET])
def test_find_takes_another_tab_as_the_spreadsheet(target: str) -> None:
    """A link to a tab that isn't a copy's, or to none, names the spreadsheet a copy goes in."""
    fake = FakeSheets(Tab(0, "Notes", [["what", "appid?"]]), games(), LISTS)

    assert asking(fake, lambda sheets: sheets.find(target)) == Found(SPREADSHEET, "")


def test_a_tab_holding_appid_without_its_lists_is_no_copy() -> None:
    """A tab holding appid with no lists' sheet beside it isn't a copy steam-manager made."""
    fake = FakeSheets(games())

    with pytest.raises(CloudError, match="isn't a cloud copy steam-manager made"):
        asking(fake, lambda sheets: sheets.find(f"{SPREADSHEET}#5"))


@pytest.mark.parametrize(
    ("fake", "said", "advice"),
    [
        (
            FakeSheets(games(), LISTS, shared=False),
            "the service account isn't an editor of the spreadsheet",
            f"share it with {EMAIL} as an editor",
        ),
        (
            FakeSheets(games(), LISTS, enabled=False),
            "the Google Sheets API is off in the service account's project",
            "enable the Google Sheets API in the service account's Google Cloud project",
        ),
    ],
    ids=["unshared", "disabled"],
)
def test_a_spreadsheet_out_of_reach_says_why(fake: FakeSheets, said: str, advice: str) -> None:
    """A spreadsheet not shared, or an API not on, stops with what to do about it."""
    with pytest.raises(CloudError) as caught:
        asking(fake, lambda sheets: sheets.find(SPREADSHEET))

    assert (str(caught.value), caught.value.advice) == (said, advice)


def test_an_unknown_spreadsheet_is_named_so() -> None:
    """An id no spreadsheet has says so."""
    with pytest.raises(CloudError, match=r"^Google Sheets finds no spreadsheet there$"):
        asking(FakeSheets(), lambda sheets: sheets.find("1" * 44))


def test_a_refused_token_says_to_keep_the_key_again() -> None:
    """A token Google Sheets refuses stops with the command that keeps the key."""
    fake = FakeSheets(games(), LISTS)
    fake.fail = lambda _request: error(401, "Request had invalid authentication credentials.")

    with pytest.raises(CloudError) as caught:
        asking(fake, lambda sheets: sheets.find(SPREADSHEET))

    assert caught.value.advice == "run steam-manager google keep <key file>"


def test_a_bad_request_is_refused_with_its_reason() -> None:
    """A request Google Sheets refuses as bad is a refusal of it alone, with Google's reason."""
    fake = FakeSheets(games(), LISTS)
    fake.fail = lambda _request: error(400, "Invalid requests[0]: \x1b[31mno")

    with pytest.raises(RefusedError) as caught:
        asking(fake, lambda sheets: sheets.find(SPREADSHEET))

    assert (caught.value.status, str(caught.value)) == (
        400,
        "Google Sheets refused it: Invalid requests[0]:  [31mno",
    )


def test_schema_reads_headers_and_names() -> None:
    """The schema is every header, untyped, and the names under the lists' sheet's row 1."""
    fake = FakeSheets(games([620, "Portal 2"], headers=[*HEADERS, "", "notes"]), LISTS)

    held = asking(fake, lambda sheets: sheets.schema(TABLE))

    assert held == Held(
        dict.fromkeys([*HEADERS, "notes"]),
        Names(("Backlog", "Playing", "Done"), ("Co-op", "Solo")),
        [],
        typed=False,
    )


@pytest.mark.parametrize("tabs", [(LISTS,), (games(),)], ids=["the copy's", "its lists'"])
def test_a_deleted_sheet_is_named_so(tabs: tuple[Tab, ...]) -> None:
    """A copy whose sheet, or lists' sheet, is gone stops and says so."""
    with pytest.raises(CloudError, match="it was deleted"):
        asking(FakeSheets(*tabs), lambda sheets: sheets.schema(TABLE))


def test_read_parses_lists_and_pads_rows() -> None:
    """Lists are names, empty cells are none, a short row is padded, and values keep types."""
    headers = [*HEADERS, "owned", "price"]
    fake = FakeSheets(
        games(
            ["Portal 2", 620, "Backlog", "Co-op, Solo", "", True, 9.99],
            ["Portal", 400],
            headers=headers,
        ),
        LISTS,
    )

    held = reading(fake, [*MANAGED, "owned", "price"])

    assert [row.values for row in held.rows] == [
        {
            "name": "Portal 2",
            "appid": 620,
            "tracking_status": "Backlog",
            "custom_lists": ("Co-op", "Solo"),
            "store_page": None,
            "owned": True,
            "price": 9.99,
        },
        {
            "name": "Portal",
            "appid": 400,
            "tracking_status": None,
            "custom_lists": (),
            "store_page": None,
            "owned": None,
            "price": None,
        },
    ]
    assert held.names == Names(("Backlog", "Playing", "Done"), ("Co-op", "Solo"))
    assert not held.typed
    [(_, _, body)] = [each for each in fake.asked if each[1].endswith("batchGetByDataFilter")]
    assert (body["valueRenderOption"], body["majorDimension"]) == ("UNFORMATTED_VALUE", "ROWS")


def test_a_row_with_only_the_users_cells_is_not_a_row() -> None:
    """A note or a total in the user's own column, under the data, is no row of the copy."""
    fake = FakeSheets(
        games(
            ["Portal 2", 620], [], ["", "", "", "", "", "total: 1"], headers=[*HEADERS, "notes"]
        ),
        LISTS,
    )

    held = reading(fake)

    assert [row.values["appid"] for row in held.rows] == [620]
    assert all("notes" not in row.values for row in held.rows)


def test_a_shared_managed_header_stops_the_read() -> None:
    """Two columns under a header steam-manager writes stop the read; two of the user's don't."""
    shared = FakeSheets(games(headers=[*HEADERS, "appid", "notes", "notes"]), LISTS)
    users = FakeSheets(games(["Portal 2", 620], headers=[*HEADERS, "notes", "notes"]), LISTS)

    with pytest.raises(CloudError) as caught:
        reading(shared)

    assert str(caught.value) == (
        "the cloud copy has more than one column named appid, which steam-manager writes"
    )
    assert caught.value.advice == "rename or delete all but one of each in the sheet"
    assert len(reading(users).rows) == 1


def test_a_rows_key_is_its_number_and_its_app() -> None:
    """A row's key is the same in two reads, and another for another row or another app."""
    fake = FakeSheets(games(["Portal 2", 620], ["Portal", 400]), LISTS)

    first, again = reading(fake), reading(fake)
    fake.tab(5).cells[2][1] = 10
    fake.tab(5).cells.insert(1, ["Half-Life", 70])
    moved = reading(fake)

    keys = [row.key for row in first.rows]
    assert keys == [row.key for row in again.rows]
    assert [key.split(":")[0] for key in keys] == ["2", "3"]
    assert len(set(keys)) == 2
    assert not set(keys) & {row.key for row in moved.rows}


def test_settle_and_same() -> None:
    """Sheets keeps text to its cell's limit, names whole and once each, and compares by value."""
    assert Sheets.settle(CellKind.TEXT, "x" * (MOST_TEXT + 1)) == "x" * MOST_TEXT
    assert Sheets.settle(CellKind.TEXT, "") is None
    many = tuple(f"tag {number}" for number in range(150))
    assert Sheets.settle(CellKind.NAMES, (*many, "tag 0", "Tag 0", "")) == (*many, "Tag 0")
    assert Sheets.settle(CellKind.NAMES, ("Co-op, online",)) == ("Co-op; online",)
    assert Sheets.settle(CellKind.FLAG, None) is False
    assert Sheets.same(CellKind.NAMES, ("A", "B"), "B, A")
    assert Sheets.same(CellKind.NAMES, ("A", "B"), ("B", "A"))
    assert Sheets.same(CellKind.NAMES, (), None)
    assert not Sheets.same(CellKind.NAMES, ("A",), "a")
    assert not Sheets.same(CellKind.CHOICE, "Backlog", "backlog")
    assert Sheets.same(CellKind.NUMBER, 620, 620.0)


def test_the_token_is_asked_once_a_run() -> None:
    """One token serves every request, until five minutes before it expires."""
    fake = FakeSheets(games(), LISTS)
    clock = [NOW]
    sheets = Sheets(transport_for(fake, FakeClock()), KEY, now=lambda: clock[0])

    async def three() -> None:
        for _ in range(3):
            await sheets.find(SPREADSHEET)

    asyncio.run(three())
    assert fake.tokens == 1
    clock[0] = NOW + timedelta(seconds=3599) - timedelta(minutes=4)
    asyncio.run(sheets.find(SPREADSHEET))
    assert fake.tokens == 2
