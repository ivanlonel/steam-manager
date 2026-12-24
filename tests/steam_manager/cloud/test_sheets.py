"""Tests for cloud copies in Google Sheets: links, finding a copy, reading and writing it."""

import asyncio
import copy
import secrets
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

import pytest

from steam_manager.cloud.exporting import apply_export, plan_export
from steam_manager.cloud.importing import apply_import
from steam_manager.cloud.model import LISTS as LISTS_COLUMN
from steam_manager.cloud.model import (
    STATUS,
    CellKind,
    Change,
    CloudCopy,
    CloudError,
    Column,
    Found,
    Held,
    Names,
    Platform,
    RefusedError,
    Row,
)
from steam_manager.cloud.record import read_record
from steam_manager.cloud.sheets import MOST_TEXT, Sheets, sheets_link
from steam_manager.cloud.wanted import STORE_PAGE, read_wanted
from steam_manager.organize import custom_lists, statuses
from steam_manager.profiles import keep_copy, open_profile, read_settings
from steam_manager.sync import QUIET
from steam_manager.transport import RequestFailedError
from tests._fakes import FakeClock, transport_for
from tests.steam_manager._accounts import GABEN
from tests.steam_manager._database import portal_profile
from tests.steam_manager.cloud._google import EMAIL, KEY
from tests.steam_manager.cloud._sheets import SPREADSHEET, FakeSheets, Tab, error
from tests.steam_manager.cloud.test_exporting import GAMES, TRACKED

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Coroutine, Sequence
    from pathlib import Path

    import httpx2

    from steam_manager.cloud.exporting import ExportPlan, ExportReport
    from steam_manager.cloud.model import Value
    from steam_manager.profiles import OpenProfile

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
    top = list(HEADERS if headers is None else headers)
    return Tab(5, "Games", [top, *map(list, rows)], columns=len(top))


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


def test_a_link_that_isnt_one_says_what_to_copy() -> None:
    """The advice names what Google Sheets calls a sheet, as the guide does."""
    with pytest.raises(CloudError) as caught:
        sheets_link("Games")

    assert caught.value.advice == "in Google Sheets, open the sheet and copy the address"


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


def test_the_sheet_of_the_names_is_found_in_any_capitals() -> None:
    """Google Sheets takes two titles that differ only in case for one, and so does a link."""
    names = Tab(6, "GAMES Lists", LISTS.cells)

    fake = FakeSheets(games(), names)

    assert asking(fake, lambda sheets: sheets.find(f"{SPREADSHEET}#5")).table == TABLE


def test_the_advice_for_a_renamed_sheet_works() -> None:
    """A copy whose sheet the user renamed is found once the sheet of its names is renamed too."""
    renamed = games()
    renamed.title = "Mine"
    fake = FakeSheets(renamed, LISTS)

    with pytest.raises(CloudError) as caught:
        asking(fake, lambda sheets: sheets.find(f"{SPREADSHEET}#5"))

    assert caught.value.advice == (
        "if you renamed it, rename the sheet of its names to Mine lists"
    )
    fake.tab(6).title = "Mine lists"
    assert asking(fake, lambda sheets: sheets.find(f"{SPREADSHEET}#5")).table == TABLE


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


def test_the_advice_for_a_deleted_names_sheet_works() -> None:
    """With what is left deleted too, the spreadsheet's link starts the copy again, both sheets."""
    fake = FakeSheets(Tab(0, "Notes"), games(PORTAL))

    with pytest.raises(CloudError) as caught:
        asking(fake, lambda sheets: sheets.schema(TABLE))

    assert caught.value.advice == (
        "undo that in Google Sheets; or remove the cloud copy, delete what is left of its two "
        "sheets, and add it again with the spreadsheet's link"
    )
    fake.tabs.remove(fake.tab(5))
    found = asking(fake, lambda sheets: sheets.find(f"{SPREADSHEET}#0"))
    assert found == Found(SPREADSHEET, "")
    creating(fake)
    assert [each.title for each in fake.tabs] == ["Notes", "Games", "Games lists"]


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


def test_names_settle_as_a_cell_reads_them_back() -> None:
    """A name with spaces around it, as Steam sends some tags, settles as its cell reads it."""
    settled = Sheets.settle(CellKind.NAMES, ("Dystopian ", " Co-op", "Dystopian", " "))

    assert settled == ("Dystopian", "Co-op")
    assert Sheets.same(CellKind.NAMES, settled, "Dystopian, Co-op")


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


STORE: Final = "https://store.steampowered.com/app"
"""Where the store pages are."""
PORTAL: Final = ("Portal 2", 620, "Playing", "Co-op", f"{STORE}/620/")
"""A row of the copy, under :data:`HEADERS`."""
COLUMNS: Final = (
    Column("name", CellKind.TITLE),
    Column("appid", CellKind.NUMBER),
    Column(STATUS, CellKind.CHOICE),
    Column(LISTS_COLUMN, CellKind.NAMES),
    Column(STORE_PAGE, CellKind.LINK),
)
"""The columns of :data:`HEADERS`, as an export writes them."""
NAMES: Final = Names(("Backlog", "Playing"), ("Co-op",))
"""The statuses and lists a copy offers."""
MOVED: Final = "rows were added, deleted, moved or sorted in the sheet since the preview"
"""What stops a write at a row that isn't where the preview read it."""


def updates(fake: FakeSheets) -> list[list[dict[str, Any]]]:
    """
    Give the requests of each batch of changes sent to the spreadsheet.

    :param fake: The spreadsheet.
    :return: Each batch's requests.
    """
    return [body["requests"] for _, path, body in fake.asked if path.endswith(":batchUpdate")]


def failing_writes(answer: httpx2.Response) -> Callable[[httpx2.Request], httpx2.Response | None]:
    """
    Answer every batch of changes as told.

    :param answer: The answer.
    :return: What gives it.
    """
    return lambda request: answer if request.url.path.endswith(":batchUpdate") else None


def creating(fake: FakeSheets, title: str = "Games") -> str:
    """
    Make a copy's sheets.

    :param fake: The spreadsheet.
    :param title: The copy's name.
    :return: The copy's table.
    """
    return asking(fake, lambda sheets: sheets.create(SPREADSHEET, title, COLUMNS, NAMES))


def test_create_adds_both_tabs_in_one_request(monkeypatch: pytest.MonkeyPatch) -> None:
    """A first export adds the copy's sheet and its names' sheet, dropdowns set, at once."""
    drawn = iter([0, 7, 7, 8])  # ids 1, which a sheet has, 8 twice, then 9
    monkeypatch.setattr(secrets, "randbelow", lambda _below: next(drawn))
    fake = FakeSheets(Tab(1, "Notes"))

    table = creating(fake)

    assert table == f"{SPREADSHEET}/8/9"
    assert len(updates(fake)) == 1
    sheet, lists = fake.tab(8), fake.tab(9)
    assert (sheet.title, sheet.cells, sheet.frozen) == ("Games", [HEADERS], 1)
    assert (lists.title, lists.frozen) == ("Games lists", 1)
    assert lists.cells == [[STATUS, LISTS_COLUMN], ["Backlog", "Co-op"], ["Playing", None]]
    choice = {"type": "ONE_OF_RANGE", "values": [{"userEnteredValue": "='Games lists'!A2:A"}]}
    chips = {"type": "ONE_OF_RANGE", "values": [{"userEnteredValue": "='Games lists'!B2:B"}]}
    assert sheet.rules == {
        2: {"condition": choice, "strict": False, "showCustomUi": True},
        3: {
            "condition": chips | {"allowMultipleSelections": True},
            "strict": False,
            "showCustomUi": True,
            "customUiMode": "CHIP",
        },
    }


def test_a_title_with_a_quote_is_quoted_in_the_dropdowns() -> None:
    """A copy's name holding a quote is quoted twice in the range its dropdowns offer."""
    fake = FakeSheets()

    sheet = fake.tab(int(creating(fake, "Bob's").split("/")[1]))

    assert sheet.rules[2]["condition"]["values"] == [{"userEnteredValue": "='Bob''s lists'!A2:A"}]


TAKEN: Final = (
    "rename that sheet, which can be another cloud copy's, or this copy, then export again"
)
"""What to do about a sheet that has the title a first export would give its own."""


@pytest.mark.parametrize("taken", ["Games", "Games lists"])
def test_create_refuses_a_title_in_use(taken: str) -> None:
    """A first export adds no sheet of a name in use: it names it, and sends nothing."""
    fake = FakeSheets(Tab(0, taken))

    with pytest.raises(CloudError) as caught:
        creating(fake)

    assert str(caught.value) == f"the spreadsheet already has a sheet named {taken}"
    assert caught.value.advice == TAKEN
    assert updates(fake) == []


def test_create_refuses_a_title_in_other_capitals() -> None:
    """Google Sheets takes two titles that differ only in case for one, so a first export does."""
    fake = FakeSheets(Tab(0, "GAMES"))

    with pytest.raises(CloudError) as caught:
        creating(fake)

    assert str(caught.value) == "the spreadsheet already has a sheet named GAMES"
    assert caught.value.advice == TAKEN
    assert updates(fake) == []


def test_create_is_sent_again_only_when_google_did_nothing() -> None:
    """A first export refused as too many goes again; one failing otherwise may have been made."""
    busy = FakeSheets()
    answers = iter([error(429, "Quota exceeded")])
    busy.fail = lambda request: next(answers, None) if request.method == "POST" else None
    broken = FakeSheets()
    broken.fail = failing_writes(error(500, "Internal error encountered."))

    creating(busy)
    with pytest.raises(CloudError) as caught:
        creating(broken)

    assert (len(updates(busy)), len(busy.tabs)) == (2, 2)
    assert "Google Sheets may have created the sheets all the same" in str(caught.value)
    assert caught.value.advice == (
        "look in the spreadsheet for the sheets Games and Games lists, and delete them before you "
        "try again"
    )
    assert len(updates(broken)) == 1


def test_create_too_busy_throughout_made_nothing() -> None:
    """A first export refused as too many each time it goes fails as a request that did nothing."""
    swamped = FakeSheets()
    swamped.fail = failing_writes(error(429, "Quota exceeded"))

    with pytest.raises(RequestFailedError) as caught:
        creating(swamped)

    assert caught.value.status == 429
    assert swamped.tabs == []


def test_shape_appends_drops_and_rewrites_the_names() -> None:
    """Columns added go at the right end, those dropped go with their cells, the names are new."""
    headers = ["name", "appid", "price", STATUS, "notes", LISTS_COLUMN, "owned", STORE_PAGE]
    cells: list[Value] = ["Portal 2", 620, 9.99, "Playing", "mine", "Co-op", True, f"{STORE}/620/"]
    lists = Tab(6, "Games lists", copy.deepcopy(LISTS.cells), rows=4)
    fake = FakeSheets(games(cells, headers=headers), lists)
    names = Names(("Backlog", "Playing", "Done", "Later", "Shelved"), ("Co-op",))
    genres = Column("genres", CellKind.NAMES)

    asking(
        fake,
        lambda sheets: sheets.shape(TABLE, add=(genres,), drop=("price", "owned"), names=names),
    )

    [requests] = updates(fake)
    deleted = [
        each["deleteDimension"]["range"]["startIndex"]
        for each in requests
        if "deleteDimension" in each
    ]
    assert deleted == [6, 2]
    assert fake.tab(5).cells == [
        ["name", "appid", STATUS, "notes", LISTS_COLUMN, STORE_PAGE, "genres"],
        ["Portal 2", 620, "Playing", "mine", "Co-op", f"{STORE}/620/"],
    ]
    assert fake.tab(6).cells == [
        [STATUS, LISTS_COLUMN],
        ["Backlog", "Co-op"],
        ["Playing", None],
        ["Done", None],
        ["Later", None],
        ["Shelved", None],
    ]
    assert set(fake.tab(5).rules) == {2, 4}
    assert fake.tab(5).rules[4]["customUiMode"] == "CHIP"


def test_shape_names_a_column_deleted_since_the_preview() -> None:
    """A column every copy has, deleted since the preview, stops the reshape before it is sent."""
    fake = FakeSheets(games(PORTAL, headers=["name", "appid", STATUS, "", STORE_PAGE]), LISTS)

    with pytest.raises(CloudError) as caught:
        asking(fake, lambda sheets: sheets.shape(TABLE, names=NAMES))

    assert str(caught.value) == (
        "these columns were renamed or deleted in the sheet since the preview: custom_lists"
    )
    assert caught.value.advice == "export again"
    assert updates(fake) == []


def test_writes_land_under_their_headers_after_columns_moved() -> None:
    """With columns moved, and one of the user's between, each cell goes under its header."""
    headers = [STATUS, "name", "notes", "appid", LISTS_COLUMN, STORE_PAGE]
    fake = FakeSheets(
        games(["Playing", "Portal 2", "mine", 620, "Co-op", f"{STORE}/620/"], headers=headers),
        LISTS,
    )
    [held] = reading(fake).rows
    portal: dict[str, Value] = {
        "name": "Portal",
        "appid": 400,
        STATUS: "Backlog",
        LISTS_COLUMN: (),
        STORE_PAGE: f"{STORE}/400/",
    }

    async def write(sheets: Sheets) -> None:
        changed: dict[str, Value] = {STATUS: "Done", LISTS_COLUMN: ("Co-op", "Solo")}
        await sheets.change_rows(TABLE, [Change(held.key, changed, None)], COLUMNS)
        await sheets.add_rows(TABLE, [Row(400, portal, None)], COLUMNS)

    asking(fake, write)

    assert fake.tab(5).cells[1:] == [
        ["Done", "Portal 2", "mine", 620, "Co-op, Solo", f"{STORE}/620/"],
        ["Backlog", "Portal", None, 400, None, f"{STORE}/400/"],
    ]


def test_a_name_like_a_formula_goes_as_text() -> None:
    """A status or list that reads as a formula goes as text, and comes back as it was written."""
    fake = FakeSheets(games(PORTAL), LISTS)
    [held] = reading(fake).rows
    change = Change(held.key, {STATUS: "=1+1", LISTS_COLUMN: ("+cmd", "=SUM(A1)")}, None)

    asking(fake, lambda sheets: sheets.change_rows(TABLE, [change], COLUMNS))

    [requests] = updates(fake)
    sent = [each["updateCells"]["rows"][0]["values"][0]["userEnteredValue"] for each in requests]
    assert sent == [{"stringValue": "=1+1"}, {"stringValue": "+cmd, =SUM(A1)"}]
    [again] = reading(fake).rows
    assert (again.values[STATUS], again.values[LISTS_COLUMN]) == ("=1+1", ("+cmd", "=SUM(A1)"))


def test_cells_go_typed() -> None:
    """A flag, a number, names and nothing go as Google Sheets types them."""
    columns = (*COLUMNS, Column("owned", CellKind.FLAG), Column("price", CellKind.NUMBER))
    fake = FakeSheets(games([*PORTAL, False, 9.99], headers=[*HEADERS, "owned", "price"]), LISTS)
    [held] = reading(fake, (*MANAGED, "owned", "price")).rows
    values: dict[str, Value] = {
        "owned": True,
        "appid": 620,
        LISTS_COLUMN: ("A", "B"),
        "price": None,
    }

    asking(
        fake, lambda sheets: sheets.change_rows(TABLE, [Change(held.key, values, None)], columns)
    )

    [requests] = updates(fake)
    assert [each["updateCells"]["rows"][0]["values"][0] for each in requests] == [
        {"userEnteredValue": {"boolValue": True}},
        {"userEnteredValue": {"numberValue": 620}},
        {"userEnteredValue": {"stringValue": "A, B"}},
        {},
    ]
    assert fake.tab(5).cells[1][3:] == ["A, B", f"{STORE}/620/", True, None]


def test_remove_rows_deletes_from_the_bottom() -> None:
    """Rows go in one request, the lowest first, so that each is where the preview read it."""
    rows: list[list[Value]] = [
        ["Game", appid, "", "", f"{STORE}/{appid}/"] for appid in range(10, 90, 10)
    ]
    fake = FakeSheets(games(*rows), LISTS)
    keys = {row.values["appid"]: row.key for row in reading(fake).rows}

    asking(fake, lambda sheets: sheets.remove_rows(TABLE, [keys[20], keys[80], keys[40]]))

    [requests] = updates(fake)
    deleted = [
        each["deleteDimension"]["range"]["startIndex"]
        for each in requests
        if "deleteDimension" in each
    ]
    assert deleted == [8, 4, 2]
    assert [row[1] for row in fake.tab(5).cells[1:]] == [10, 30, 50, 60, 70]


def test_every_row_can_be_removed() -> None:
    """Removing every row under the frozen header leaves an empty one, as Google Sheets needs."""
    sheet = games(PORTAL)
    sheet.rows, sheet.frozen = 2, 1
    fake = FakeSheets(sheet, LISTS)
    [held] = reading(fake).rows

    asking(fake, lambda sheets: sheets.remove_rows(TABLE, [held.key]))

    assert fake.tab(5).cells == [HEADERS]


@pytest.mark.parametrize(
    "write",
    [
        lambda sheets, key: sheets.change_rows(
            TABLE, [Change(key, {STATUS: "Done"}, None)], COLUMNS
        ),
        lambda sheets, key: sheets.remove_rows(TABLE, [key]),
    ],
    ids=["change", "remove"],
)
def test_a_row_moved_since_the_preview_stops_the_run(
    write: Callable[[Sheets, str], Coroutine[None, None, None]],
) -> None:
    """A row inserted above those the preview read stops a write before anything is sent."""
    fake = FakeSheets(games(PORTAL), LISTS)
    [held] = reading(fake).rows
    fake.tab(5).cells.insert(1, ["Portal", 400, "Backlog", "", f"{STORE}/400/"])
    before = copy.deepcopy(fake.tabs)

    with pytest.raises(CloudError) as caught:
        asking(fake, lambda sheets: write(sheets, held.key))

    assert (str(caught.value), caught.value.advice) == (MOVED, "export again")
    assert updates(fake) == []
    assert fake.tabs == before


def test_a_row_naming_no_app_is_known_by_all_its_cells() -> None:
    """A removal of a row naming no app never lands on a note that moved up to its place."""
    headers = [*HEADERS, "notes"]
    fake = FakeSheets(
        games(PORTAL, ["Hades"], ["", "", "", "", "", "total: 2"], headers=headers), LISTS
    )
    _, hades = reading(fake).rows
    del fake.tab(5).cells[1]
    before = copy.deepcopy(fake.tabs)

    with pytest.raises(CloudError) as caught:
        asking(fake, lambda sheets: sheets.remove_rows(TABLE, [hades.key]))

    assert (str(caught.value), caught.value.advice) == (MOVED, "export again")
    assert fake.tabs == before


def test_a_removal_reads_the_sheet_again_after_the_changes() -> None:
    """Rows moved between a run's changes and its removals stop the removals."""
    fake = FakeSheets(games(PORTAL, ["Portal", 400, "", "", f"{STORE}/400/"]), LISTS)
    portal_2, portal = reading(fake).rows

    async def run(sheets: Sheets) -> None:
        await sheets.change_rows(TABLE, [Change(portal_2.key, {STATUS: "Backlog"}, None)], COLUMNS)
        cells = fake.tab(5).cells
        cells[1], cells[2] = cells[2], cells[1]
        await sheets.remove_rows(TABLE, [portal.key])

    with pytest.raises(CloudError) as caught:
        asking(fake, run)

    assert (str(caught.value), caught.value.advice) == (MOVED, "export again")
    assert len(fake.tab(5).cells) == 3


def test_each_batch_of_changes_finds_its_rows_again() -> None:
    """A sheet sorted between two batches of changes stops the second, which would miss its row."""
    fake = FakeSheets(games(PORTAL, ["Portal", 400, "", "", f"{STORE}/400/"]), LISTS)
    portal_2, portal = reading(fake).rows

    async def run(sheets: Sheets) -> None:
        await sheets.change_rows(TABLE, [Change(portal_2.key, {STATUS: "Backlog"}, None)], COLUMNS)
        cells = fake.tab(5).cells
        cells[1], cells[2] = cells[2], cells[1]
        await sheets.change_rows(TABLE, [Change(portal.key, {STATUS: "Done"}, None)], COLUMNS)

    with pytest.raises(CloudError) as caught:
        asking(fake, run)

    assert (str(caught.value), caught.value.advice) == (MOVED, "export again")
    assert len(updates(fake)) == 1


def test_a_column_renamed_since_the_preview_stops_the_run() -> None:
    """A managed column renamed since the preview stops a write before anything is sent."""
    fake = FakeSheets(games(PORTAL), LISTS)
    [held] = reading(fake).rows
    fake.tab(5).cells[0][2] = "status"

    with pytest.raises(CloudError) as caught:
        asking(
            fake,
            lambda sheets: sheets.change_rows(
                TABLE, [Change(held.key, {"name": "Portal"}, None)], COLUMNS
            ),
        )

    assert str(caught.value) == (
        "these columns were renamed or deleted in the sheet since the preview: tracking_status"
    )
    assert caught.value.advice == "export again"
    assert updates(fake) == []


def test_rows_after_a_shape_land_under_its_columns() -> None:
    """Rows written after columns were added find the sheet as it now is."""
    fake = FakeSheets(games(PORTAL), LISTS)
    genres = Column("genres", CellKind.NAMES)
    cells: dict[str, Value] = {
        "name": "Portal",
        STATUS: "Backlog",
        LISTS_COLUMN: (),
        STORE_PAGE: None,
    }

    async def write(sheets: Sheets) -> None:
        await sheets.add_rows(TABLE, [Row(400, cells | {"appid": 400}, None)], COLUMNS)
        await sheets.shape(TABLE, add=(genres,), names=NAMES)
        more: dict[str, Value] = cells | {"appid": 70, "genres": ("Action",)}
        await sheets.add_rows(TABLE, [Row(70, more, None)], (*COLUMNS, genres))

    asking(fake, write)

    assert fake.tab(5).cells[0][-1] == "genres"
    assert fake.tab(5).cells[3][1:] == [70, "Backlog", None, None, "Action"]


def test_each_batch_of_additions_finds_the_columns_again() -> None:
    """A column inserted between two batches moves the cells of the second one along with it."""
    fake = FakeSheets(games(PORTAL), LISTS)
    cells: dict[str, Value] = {
        "name": "Portal",
        STATUS: "Backlog",
        LISTS_COLUMN: (),
        STORE_PAGE: None,
    }

    async def write(sheets: Sheets) -> None:
        await sheets.add_rows(TABLE, [Row(400, cells | {"appid": 400}, None)], COLUMNS)
        fake.tab(5).columns += 1
        for line in fake.tab(5).cells:
            line.insert(0, "mine")
        await sheets.add_rows(TABLE, [Row(70, cells | {"appid": 70}, None)], COLUMNS)

    asking(fake, write)

    assert fake.tab(5).cells[3][:4] == [None, "Portal", 70, "Backlog"]


TODAY: Final = date(2026, 12, 20)
"""The day the round trip tracks its apps on."""


def exported(opened: OpenProfile, fake: FakeSheets) -> tuple[ExportPlan, ExportReport]:
    """
    Export the profile's tracked apps to the copy Games, as the command does once the user agreed.

    :param opened: The profile.
    :param fake: The spreadsheet.
    :return: The plan, and what applying it did.
    """

    async def run() -> tuple[ExportPlan, ExportReport]:
        kept = read_settings(opened.folder).cloud_copies["Games"]
        sheets = Sheets(transport_for(fake, FakeClock()), KEY, now=lambda: NOW)
        have = await sheets.read(kept.table, kept.columns) if kept.table else None
        with opened.engine.connect() as connection:
            record = read_record(connection, "Games")
        want = read_wanted(opened.engine, GAMES, TRACKED, most=Sheets.most_rows)
        plan = plan_export(
            Sheets, want, have, managed=kept.columns, record=record, known=want.rows
        )
        report = await apply_export(
            opened, sheets, "Games", plan, copy=kept, now=lambda: NOW, progress=QUIET
        )
        return plan, report

    return asyncio.run(run())


def test_an_export_and_an_import_go_round(tmp_path: Path) -> None:
    """An export makes the sheets, an import brings back what changed there, and then all agree."""
    fake = FakeSheets(Tab(0, "Notes"))
    with open_profile(portal_profile(tmp_path, GABEN)) as opened:
        statuses.give(opened.engine, "playing", [620], TODAY)
        custom_lists.add(opened.engine, "Co-op", [620], create=True)
        custom_lists.create(opened.engine, "Couch")
        made_here = CloudCopy(platform=Platform.SHEETS, target=SPREADSHEET, preset="Tracked")
        keep_copy(opened.folder, "Games", made_here)
        first, made = exported(opened, fake)
        sheet = fake.tabs[1]
        status, lists = sheet.cells[0].index(STATUS), sheet.cells[0].index(LISTS_COLUMN)
        sheet.cells[1][status], sheet.cells[1][lists] = "played", "Couch, Co-op"
        table = read_settings(opened.folder).cloud_copies["Games"]
        held = asking(fake, lambda sheets: sheets.read(table.table, table.columns))
        with opened.engine.connect() as connection:
            record = read_record(connection, "Games")
        apply_import(opened.engine, "Games", held, previewed=record, now=NOW, today=TODAY)
        fake.asked.clear()

        second, again = exported(opened, fake)

        assert statuses.status_of(opened.engine, 620) == "played"
        assert custom_lists.lists_of(opened.engine, 620) == ["Co-op", "Couch"]
    assert (first.creating, made.complete) == (True, True)
    assert second.nothing, second.lines()
    assert updates(fake) == []
    assert again.lines() == ["1 row was as it should be."]
