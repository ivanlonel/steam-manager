"""Tests for Notion's adapter: its requests, its answers and its refusals."""

import asyncio
from typing import TYPE_CHECKING, Final

import httpx2
import pytest

from steam_manager.cloud.model import (
    CellKind,
    Change,
    CloudError,
    Column,
    Found,
    Names,
    RefusedError,
    Row,
)
from steam_manager.cloud.notion import Notion, notion_id
from steam_manager.transport import RequestFailedError
from tests._fakes import FakeClock, recorder, transport_for
from tests.steam_manager.cloud._notion import PAGE, FakeNotion, refusal

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine

    from steam_manager.cloud.model import Value

UNSEEN: Final = "secret-notion-5d1f"
"""The token the tests' requests carry."""
KEY: Final = "43a6695126a080ef878aeb1ffa5b1002"
"""An id such as Notion gives."""
COLUMNS: Final = (
    Column("name", CellKind.TITLE),
    Column("appid", CellKind.NUMBER),
    Column("tracking_status", CellKind.CHOICE),
    Column("custom_lists", CellKind.NAMES),
    Column("release", CellKind.DATE),
    Column("owned", CellKind.FLAG),
    Column("website", CellKind.LINK),
    Column("publishers", CellKind.TEXT),
)
"""A column of each kind."""
NAMES: Final = Names(("playing", "backlog"), ("Co-op", "Couch"))
"""The statuses and lists the tests' databases start with."""


def portal(of: int = 620, /, **values: Value) -> Row:
    r"""
    Make a row to send.

    :param of: Its app.
    :param \*\*values: Its values beside the name and the appid.
    :return: The row, without a cover.
    """
    return Row(of, {"name": "Portal 2", "appid": of, **values}, None)


def made(fake: FakeNotion) -> str:
    """
    Create a database with a column of each kind.

    :param fake: Where.
    :return: Its data source's id.
    """
    return asyncio.run(fake.notion().create(PAGE, "Games", COLUMNS, NAMES))


@pytest.mark.parametrize(
    ("workspace", "named"),
    [("Games", "Games"), (None, ""), ("Ga\x1b[31mmes", "Ga [31mmes")],
    ids=["named", "unnamed", "with a terminal's escape"],
)
def test_owner_names_the_workspace(workspace: str | None, named: str) -> None:
    """The token travels in its header alone, with the API's version; a name is printable."""
    user = {"object": "user", "type": "bot", "bot": {"workspace_name": workspace}}
    handler, requests = recorder(json=user)
    notion = Notion(transport_for(handler, FakeClock()), UNSEEN)

    assert asyncio.run(notion.owner()) == named

    assert len(requests) == 1
    request = requests[0]
    assert (request.method, str(request.url)) == ("GET", "https://api.notion.com/v1/users/me")
    assert request.headers["Authorization"] == f"Bearer {UNSEEN}"
    assert request.headers["Notion-Version"] == "2026-03-11"


@pytest.mark.parametrize(
    "ask",
    [
        lambda notion: notion.owner(),
        lambda notion: notion.find(KEY),
        lambda notion: notion.read(KEY, ()),
        lambda notion: notion.create(KEY, "Games", COLUMNS, NAMES),
        lambda notion: notion.add_rows(KEY, [portal()], COLUMNS),
        lambda notion: notion.remove_rows(KEY, [KEY]),
    ],
    ids=["owner", "find", "read", "create", "add", "remove"],
)
def test_a_refused_token_says_so(ask: Callable[[Notion], Coroutine[None, None, object]]) -> None:
    """A token Notion refuses is an answer, so it isn't retried, and the error doesn't hold it."""
    refused = {"object": "error", "code": "unauthorized", "message": "API token is invalid."}
    handler, requests = recorder(status=httpx2.codes.UNAUTHORIZED, json=refused)
    notion = Notion(transport_for(handler, FakeClock()), UNSEEN)

    with pytest.raises(CloudError) as caught:
        asyncio.run(ask(notion))

    assert str(caught.value) == "Notion refused the token: it is wrong, revoked or expired"
    assert caught.value.advice == "run steam-manager notion keep"
    assert not isinstance(caught.value, RefusedError)
    assert len(requests) == 1


@pytest.mark.parametrize(
    "text",
    [
        KEY,
        f"  {KEY.upper()} ",
        "43a66951-26a0-80ef-878a-eb1ffa5b1002",
        f"https://www.notion.so/{KEY}",
        f"https://www.notion.so/games/Cloud-copies-bad-cafe-{KEY}?pvs=4",
        f"https://www.notion.so/games/{KEY}?v={'0' * 32}&pvs=4#{'1' * 32}",
        f"https://app.notion.com/p/Games-{KEY}/",
        f"notion.so/{KEY}",
    ],
    ids=["bare", "in capitals", "dashed", "link", "titled", "a view", "the app's", "no scheme"],
)
def test_notion_id_reads_links_and_ids(text: str) -> None:
    """The id ends the link's path: after the ``?`` comes a view's, not the database's."""
    assert notion_id(text) == KEY


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Games",
        KEY[1:],
        f"https://example.com/{KEY}?token=hidden",
        f"https://notnotion.so/{KEY}",
        f"https://notion.so.example.com/{KEY}#hidden",
        f"https://www.notion.so/games?v={KEY}&token=hidden",
        f"https://me:hidden@www.notion.so/{KEY[1:]}",
    ],
    ids=["blank", "a name", "short", "another site", "alike", "a subdomain", "a view", "a user"],
)
def test_notion_id_refuses_anything_else(text: str) -> None:
    """Text naming no page is refused without its query string, its fragment or its user."""
    with pytest.raises(CloudError, match="isn't the link of a Notion page or database") as caught:
        notion_id(text)

    assert "hidden" not in str(caught.value)


@pytest.mark.parametrize(
    ("kind", "value", "settled"),
    [
        (CellKind.TITLE, "Portal 2", "Portal 2"),
        (CellKind.TITLE, None, None),
        (CellKind.TEXT, "", None),
        (CellKind.TEXT, "  two  lines\n ", "  two  lines\n "),
        (CellKind.TEXT, "é" * 2500, "é" * 2500),
        (CellKind.NUMBER, 620, 620),
        (CellKind.NUMBER, 0.1 + 0.2, 0.1 + 0.2),
        (CellKind.NUMBER, None, None),
        (CellKind.FLAG, True, True),
        (CellKind.FLAG, None, False),
        (CellKind.LINK, "not a link", "not a link"),
        (CellKind.LINK, "", None),
        (CellKind.DATE, "2011-04-19", "2011-04-19"),
        (CellKind.DATE, "2011-04-19 17:00:42", "2011-04-19T17:00+00:00"),
        (CellKind.DATE, "2026-12-01T03:30:00-03:00", "2026-12-01T06:30+00:00"),
        (CellKind.DATE, None, None),
        (CellKind.CHOICE, "playing", "playing"),
        (CellKind.CHOICE, None, None),
        (CellKind.NAMES, ("Action", "RPG, turn-based", "action"), ("Action", "RPG; turn-based")),
        (CellKind.NAMES, tuple(f"n{n}" for n in range(101)), tuple(f"n{n}" for n in range(100))),
        (CellKind.NAMES, (), ()),
    ],
)
def test_settle_gives_what_notion_gives_back(kind: CellKind, value: Value, settled: Value) -> None:
    """A value written reads back as the value it was settled to, so the next export sees none."""
    assert Notion.settle(kind, value) == settled

    fake = FakeNotion()
    table = made(fake)
    column = next(column.name for column in COLUMNS if column.kind is kind)
    asyncio.run(fake.notion().add_rows(table, [portal(**{column: settled})], COLUMNS))

    held = asyncio.run(fake.notion().read(table, [column]))

    assert [row.values for row in held.rows] == [{column: settled}]


@pytest.mark.parametrize(
    ("kind", "wanted", "held", "same"),
    [
        (CellKind.CHOICE, "Playing", "playing", True),
        (CellKind.CHOICE, "playing", None, False),
        (CellKind.CHOICE, None, None, True),
        (CellKind.NAMES, ("Couch", "co-op"), ("Co-op", "Couch"), True),
        (CellKind.NAMES, ("Couch",), ("Co-op", "Couch"), False),
        (CellKind.TEXT, "Portal", "portal", False),
        (CellKind.NUMBER, 620, 620.0, True),
    ],
)
def test_names_are_the_same_in_any_case_and_order(
    kind: CellKind, wanted: Value, held: Value, *, same: bool
) -> None:
    """Notion takes a name in other capitals for the option it has; text is another matter."""
    assert Notion.same(kind, wanted, held) is same


def test_create_makes_a_database_of_the_columns() -> None:
    """The database goes under the page, with its title, and the names in the user's order."""
    fake = FakeNotion()

    table = made(fake)

    _, database = fake.database
    assert (database["title"], database["parent"], database["sources"]) == ("Games", PAGE, [table])
    held = asyncio.run(fake.notion().schema(table))
    assert (held.columns, held.names, held.rows) == (dict(COLUMNS), NAMES, [])


def test_find_tells_a_page_from_a_database() -> None:
    """A page has no table yet; a database's is its data source."""
    fake = FakeNotion()
    table = made(fake)
    database, _ = fake.database

    assert asyncio.run(fake.notion().find(PAGE)) == Found(PAGE, "")
    assert asyncio.run(fake.notion().find(database)) == Found(database, table)


def test_find_refuses_what_it_cant_reach() -> None:
    """An id nothing has, or that isn't shared, asks for the sharing."""
    with pytest.raises(CloudError, match="Notion finds no page or database") as caught:
        asyncio.run(FakeNotion().notion().find(KEY))

    assert "Connections" in caught.value.advice


def test_find_refuses_a_database_of_two_tables() -> None:
    """A copy is one table: a database with more isn't one steam-manager created."""
    fake = FakeNotion()
    made(fake)
    key, database = fake.database
    database["sources"].append(KEY)

    with pytest.raises(CloudError, match="holds 2 data sources"):
        asyncio.run(fake.notion().find(key))


def test_read_follows_the_pages() -> None:
    """Every row is read, the oldest first, a hundred to a query."""
    fake = FakeNotion()
    table = made(fake)
    notion = fake.notion()

    async def fill() -> None:
        """Add 250 rows."""
        for appid in range(1, 251):
            await notion.add_rows(table, [portal(appid)], COLUMNS)

    asyncio.run(fill())
    held = asyncio.run(notion.read(table, ["appid"]))

    assert [row.values["appid"] for row in held.rows] == list(range(1, 251))
    queries = [body for _, path, body in fake.asked if path.endswith("/query")]
    assert [body["page_size"] for body in queries] == [100] * 3
    assert queries[0]["sorts"] == [{"timestamp": "created_time", "direction": "ascending"}]


def test_read_asks_for_archived_rows_too() -> None:
    """A row the user archived is still held, so an export doesn't add it again."""
    fake = FakeNotion()

    asyncio.run(fake.notion().read(made(fake), ()))

    assert fake.asked[-1][2]["archive_status"] == "all"


def test_an_incomplete_query_stops() -> None:
    """Rows past what a query can read would be added again, so it isn't guessed at."""
    fake = FakeNotion()
    table = made(fake)
    fake.cap = 1
    for appid in (400, 620):
        asyncio.run(fake.notion().add_rows(table, [portal(appid)], COLUMNS))

    with pytest.raises(CloudError, match="more rows than a query reads, 10,000"):
        asyncio.run(fake.notion().read(table, ()))


def test_the_users_columns_are_not_read() -> None:
    """A column is listed with its kind, if any is like it, but only those asked for are read."""
    fake = FakeNotion()
    table = made(fake)
    properties = fake.sources[table]["properties"]
    properties["Notes"] = {"type": "rich_text", "rich_text": {}}
    properties["Score"] = {"type": "formula", "formula": {}}
    asyncio.run(fake.notion().add_rows(table, [portal()], COLUMNS))

    held = asyncio.run(fake.notion().read(table, ["appid", "Score"]))

    assert held.columns == {**dict(COLUMNS), "Notes": CellKind.TEXT, "Score": None}
    assert [row.values for row in held.rows] == [{"appid": 620}]


def test_a_database_in_the_trash_stops() -> None:
    """Its rows can't be read or written until the user restores it."""
    fake = FakeNotion()
    table = made(fake)
    key, database = fake.database
    database["in_trash"] = True
    fake.asked.clear()

    for ask in (fake.notion().find(key), fake.notion().read(table, ())):
        with pytest.raises(CloudError, match="in Notion's trash") as caught:
            asyncio.run(ask)
        assert "restore it" in caught.value.advice
    assert not fake.writes


def test_a_database_not_shared_stops() -> None:
    """A database deleted, or no longer shared, looks the same from here: both are named."""
    fake = FakeNotion()

    with pytest.raises(CloudError, match="Notion finds no database there") as caught:
        asyncio.run(fake.notion().read(KEY, ()))

    assert "Connections" in caught.value.advice
    assert not fake.writes


def test_the_cover_is_sent_and_read() -> None:
    """A cover from an address reads back; an image uploaded in Notion is nobody's address."""
    fake = FakeNotion()
    table = made(fake)
    notion = fake.notion()
    address = "https://example.com/header.jpg"
    asyncio.run(notion.add_rows(table, [Row(620, {"appid": 620}, address)], COLUMNS))
    asyncio.run(notion.add_rows(table, [Row(400, {"appid": 400}, None)], COLUMNS))

    assert [row.cover for row in asyncio.run(notion.read(table, ())).rows] == [address, None]


def test_change_row_sends_the_cells_given_alone() -> None:
    """A cell that isn't given keeps what it holds, and so does the cover."""
    fake = FakeNotion()
    table = made(fake)
    notion = fake.notion()
    row = Row(620, {"appid": 620, "tracking_status": "playing"}, "https://example.com/1.jpg")
    asyncio.run(notion.add_rows(table, [row], COLUMNS))
    (held,) = asyncio.run(notion.read(table, ["appid", "tracking_status"])).rows

    change = Change(held.key, {"tracking_status": None}, None)
    asyncio.run(notion.change_rows(table, [change], COLUMNS))

    assert fake.asked[-1][2] == {"properties": {"tracking_status": {"select": None}}}
    (held,) = asyncio.run(notion.read(table, ["appid", "tracking_status"])).rows
    assert held.values == {"appid": 620, "tracking_status": None}
    assert held.cover == "https://example.com/1.jpg"


def test_remove_row_puts_it_in_the_trash() -> None:
    """The user can restore a removed row, and a query no longer gives it."""
    fake = FakeNotion()
    table = made(fake)
    asyncio.run(fake.notion().add_rows(table, [portal()], COLUMNS))
    (held,) = asyncio.run(fake.notion().read(table, ())).rows

    asyncio.run(fake.notion().remove_rows(table, [held.key]))

    assert fake.pages[held.key]["in_trash"]
    assert not asyncio.run(fake.notion().read(table, ())).rows


def test_shape_keeps_the_order_of_the_names() -> None:
    """A copy's names are exactly those given, in order; the columns go and come by name."""
    fake = FakeNotion()
    table = made(fake)
    names = Names(("backlog", "dropped", "playing"), ("Couch",))

    asyncio.run(
        fake.notion().shape(
            table, add=[Column("price", CellKind.NUMBER)], drop=["website"], names=names
        )
    )

    held = asyncio.run(fake.notion().schema(table))
    assert held.names == names
    assert "website" not in held.columns
    assert held.columns["price"] is CellKind.NUMBER


@pytest.mark.parametrize(
    ("ask", "status"),
    [
        (lambda notion, table: notion.add_rows(table, [portal()], COLUMNS), 503),
        (lambda notion, _: notion.create(PAGE, "Games", COLUMNS, NAMES), 503),
    ],
    ids=["a row", "a database"],
)
def test_what_is_created_is_not_sent_twice(
    ask: Callable[[Notion, str], Coroutine[None, None, object]], status: int
) -> None:
    """Notion can save a write and answer an error, so a second request would make two."""
    fake = FakeNotion()
    table = made(fake)
    fake.asked.clear()
    fake.lose = lambda *_: True

    with pytest.raises((RequestFailedError, CloudError), match=f"HTTP {status}"):
        asyncio.run(ask(fake.notion(), table))

    assert len(fake.asked) == 1


def test_a_lost_database_is_told() -> None:
    """The user looks under the page before trying again: the database may be there, empty."""
    fake = FakeNotion()
    fake.lose = lambda *_: True

    with pytest.raises(CloudError, match="may have created the database") as caught:
        made(fake)

    assert "look under the page" in caught.value.advice
    assert len(fake.databases) == 1


def test_a_database_not_created_isnt_told_as_lost() -> None:
    """An overloaded Notion says it did nothing, and is asked again."""
    fake = FakeNotion()
    fake.fail = lambda *_: 529

    with pytest.raises(RequestFailedError, match="HTTP 529"):
        made(fake)

    assert len(fake.asked) > 1
    assert not fake.databases


def test_the_block_limit_says_so() -> None:
    """The Free plan's limit stops everything, so it isn't a refusal of one row."""
    fake = FakeNotion()
    table = made(fake)
    fake.fail = lambda *_: refusal(403, "restricted_resource", block_limit="block_creation")

    with pytest.raises(CloudError, match="reached its Free plan's block limit") as caught:
        asyncio.run(fake.notion().add_rows(table, [portal()], COLUMNS))

    assert not isinstance(caught.value, RefusedError)
    assert "personal access token" in caught.value.advice


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        (refusal(400, "validation_error", "bad\x1b[31m" + "x" * 300), f"bad [31m{'x' * 192}"),
        (refusal(403, "restricted_resource", "no insert"), "no insert"),
        (refusal(409, "conflict_error", "try again"), "try again"),
        (httpx2.Response(403, text="<html>"), "HTTP 403"),
    ],
    ids=["invalid", "not allowed", "a conflict", "not Notion's"],
)
def test_a_refused_row_says_why(answer: httpx2.Response, said: str) -> None:
    """One row's refusal gives Notion's reason, printable and short, and isn't retried."""
    fake = FakeNotion()
    table = made(fake)
    fake.asked.clear()
    fake.fail = lambda *_: answer

    with pytest.raises(RefusedError) as caught:
        asyncio.run(fake.notion().add_rows(table, [portal()], COLUMNS))

    assert str(caught.value) == f"Notion refused it: {said}"
    assert caught.value.status == answer.status_code
    assert len(fake.asked) == 1


def test_settle_keeps_the_first_of_names_alike() -> None:
    """A name twice, the same text or in other capitals, is sent once, as first spelled."""
    names = ("Co-op", "Co-op", "co-op", "Solo")

    assert Notion.settle(CellKind.NAMES, names) == ("Co-op", "Solo")


def test_settle_replaces_commas_before_telling_names_apart() -> None:
    """Two names that differ only in a comma and a semicolon are one there, and are sent once."""
    assert Notion.settle(CellKind.NAMES, ("A, B", "A; B")) == ("A; B",)


def test_a_change_answered_with_a_page_fails_the_row() -> None:
    """A proxy's page in place of Notion's JSON is a failed request, not a traceback."""
    fake = FakeNotion()
    table = made(fake)
    notion = fake.notion()
    asyncio.run(notion.add_rows(table, [portal()], COLUMNS))
    (held,) = asyncio.run(notion.read(table, ["appid"])).rows
    fake.fail = lambda method, *_: (
        httpx2.Response(200, text="<html>Sign in</html>") if method == "PATCH" else None
    )

    with pytest.raises(RequestFailedError):
        asyncio.run(notion.change_rows(table, [Change(held.key, {"appid": 400}, None)], COLUMNS))


def test_read_asks_only_for_the_managed_columns() -> None:
    """The user's own columns never leave Notion: a query names the managed columns it holds."""
    fake = FakeNotion()
    table = made(fake)
    fake.sources[table]["properties"]["Notes"] = {"type": "rich_text", "rich_text": {}}
    asyncio.run(fake.notion().add_rows(table, [portal()], COLUMNS))

    held = asyncio.run(fake.notion().read(table, ["appid", "tracking_status", "gone"]))

    assert fake.filtered == [["appid", "tracking_status"]]
    assert [row.values for row in held.rows] == [{"appid": 620, "tracking_status": None}]


@pytest.mark.parametrize(
    ("refused", "ask"),
    [
        ("databases/", lambda notion, _: notion.find(KEY)),
        ("pages/", lambda notion, _: notion.find(KEY)),
        ("data_sources/", lambda notion, table: notion.schema(table)),
    ],
    ids=["a database", "a page", "a data source"],
)
def test_a_refusal_other_than_absent_is_passed_on(
    refused: str, ask: Callable[[Notion, str], Coroutine[None, None, object]]
) -> None:
    """Only "not there" is read as not there: another refusal reaches the caller as it came."""
    fake = FakeNotion()
    table = made(fake)
    fake.fail = lambda _, path, __: (
        refusal(403, "restricted_resource") if path.startswith(refused) else None
    )

    with pytest.raises(RefusedError) as caught:
        asyncio.run(ask(fake.notion(), table))

    assert caught.value.status == 403


def test_the_share_advice_names_a_connection() -> None:
    """Notion calls what reaches a page a connection now, and a personal token needs none."""
    with pytest.raises(CloudError) as caught:
        asyncio.run(FakeNotion().notion().find(KEY))

    assert "connection" in caught.value.advice
    assert "integration" not in caught.value.advice
