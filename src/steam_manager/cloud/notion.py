"""Read and write the Notion databases that hold cloud copies."""

import itertools
import json
import re
from datetime import UTC, datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Any, ClassVar, Final, cast

from steam_manager.cloud.model import (
    LISTS,
    STATUS,
    CellKind,
    CloudError,
    Column,
    Found,
    Held,
    HeldRow,
    Names,
    RefusedError,
    printable,
)
from steam_manager.steam.webapi import is_json
from steam_manager.transport import RequestFailedError

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Mapping, Sequence

    import httpx2

    from steam_manager.cloud.model import Change, Row, Value
    from steam_manager.transport import Transport

__all__ = [
    "API",
    "INTERVAL",
    "MOST_NAMES",
    "MOST_OPTIONS",
    "MOST_ROWS",
    "PER_MINUTE",
    "VERSION",
    "Notion",
    "notion_id",
]

API: Final = "https://api.notion.com/v1"
"""Notion's API."""
VERSION: Final = "2026-03-11"
"""The version of the API the requests ask for, which the spike of 2026-12-18 checked."""
INTERVAL: Final = 0.1
"""
Seconds between an answer and the next request. Notion takes 180 requests a minute: its answers'
own time keeps near that, and it answers 429 past it, which the transport waits out.
"""
MOST_ROWS: Final = 10_000
"""The most rows a query reads, by Notion's docs, so the most apps a copy holds."""
MOST_NAMES: Final = 100
"""The most names a row's cell takes."""
MOST_OPTIONS: Final = 1000
"""The most names a column offers, which one request can set."""
PER_MINUTE: Final = 180
"""The requests Notion takes from a connection in a minute, on its plans below Business."""

# Half of what a text object takes, which counts a character outside the first 65,536 as two.
_PART: Final = 1000
_PAGE: Final = 100
_REFUSALS: Final = (
    HTTPStatus.BAD_REQUEST,
    HTTPStatus.UNAUTHORIZED,
    HTTPStatus.FORBIDDEN,
    HTTPStatus.NOT_FOUND,
    HTTPStatus.CONFLICT,
)
_OVERLOADED: Final = 529
"""The status, which the standard library doesn't name, that says Notion is overloaded."""
_NOT_DONE: Final = (HTTPStatus.TOO_MANY_REQUESTS, _OVERLOADED)
"""The statuses that say a write did nothing: any other failure can have saved it."""
_ABSENT: Final = (HTTPStatus.BAD_REQUEST, HTTPStatus.NOT_FOUND)
"""What Notion answers to the id of something else, and to one it doesn't know or share."""
_SHARE: Final = (
    "in Notion, open its ••• menu, then Connections, and add your connection; a personal access "
    "token reaches every page you can open"
)
_TYPES: Final = {
    CellKind.TITLE: "title",
    CellKind.NUMBER: "number",
    CellKind.FLAG: "checkbox",
    CellKind.DATE: "date",
    CellKind.LINK: "url",
    CellKind.CHOICE: "select",
    CellKind.NAMES: "multi_select",
    CellKind.TEXT: "rich_text",
}
_KINDS: Final = {name: kind for kind, name in _TYPES.items()}
_LINK: Final = re.compile(
    r"(?:(?:https?://)?(?:[\w-]+\.)*notion\.(?:so|com)/(?:[^?#]*[/-])?)?"
    r"([0-9a-f]{8}(?:-?[0-9a-f]{4}){3}-?[0-9a-f]{12})/?(?:[?#].*)?",
    re.ASCII | re.IGNORECASE,
)


def notion_id(text: str) -> str:
    """
    Read the id of a Notion page or database.

    :param text: The id, with dashes or without, or the link Notion copies, whose path ends in it;
        a view's id, after the ``?``, is another thing.
    :return: The id, without dashes.
    :raise CloudError: When *text* is neither. The message doesn't repeat it, as a link can hold
        a secret in its query string.
    """
    if (link := _LINK.fullmatch(text.strip())) is None:
        message = "what was given isn't the link of a Notion page or database, nor its id"
        raise CloudError(message, advice="in Notion, open its ••• menu, then Copy link")
    return link[1].replace("-", "").lower()


def _minute(date: str) -> str:
    """
    Write a date as Notion keeps it, which is to the minute.

    :param date: A date, or a date and time, in UTC unless it says otherwise.
    :return: The date as it is; a date and time in UTC, without its seconds.
    """
    if len(date) == len("2026-12-19"):
        return date
    when = datetime.fromisoformat(date)
    when = when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)
    return when.isoformat(timespec="minutes")


def _folded(value: Value) -> set[str]:
    """
    Fold names as Notion compares them.

    :param value: A name, some, or ``None``.
    :return: Each, in no case.
    """
    names = value if isinstance(value, tuple) else (value,)
    return {name.casefold() for name in names if isinstance(name, str)}


def _config(column: Column, names: Names) -> dict[str, Any]:
    """
    Write a column's settings.

    :param column: The column.
    :param names: The copy's statuses and lists, which two columns offer.
    :return: Its type and that type's settings.
    """
    if column.kind is CellKind.NUMBER:
        return {"number": {"format": "number"}}
    offered = {STATUS: names.statuses, LISTS: names.lists}.get(column.name)
    if offered is None:
        return {_TYPES[column.kind]: {}}
    return {_TYPES[column.kind]: {"options": [{"name": name} for name in offered]}}


def _cell(kind: CellKind, value: Value) -> dict[str, Any]:
    """
    Write a value for a row's cell.

    :param kind: What its column holds.
    :param value: The value, settled.
    :return: Its type and the value as that type takes it.
    """
    sent: Any = value
    if kind in {CellKind.TITLE, CellKind.TEXT}:
        parts = itertools.batched(cast("str", value or ""), _PART, strict=False)
        sent = [{"type": "text", "text": {"content": "".join(part)}} for part in parts]
    elif kind is CellKind.NAMES:
        sent = [{"name": name} for name in cast("tuple[str, ...]", value)]
    elif value is not None and kind in {CellKind.DATE, CellKind.CHOICE}:
        sent = {"start" if kind is CellKind.DATE else "name": value}
    return {_TYPES[kind]: sent}


def _row(
    values: Mapping[str, Value], columns: Iterable[Column], cover: str | None
) -> dict[str, Any]:
    """
    Write what a request says of a row.

    :param values: The cells' values, settled.
    :param columns: The copy's columns; those without a value are left out.
    :param cover: The address of its cover, or ``None`` to say nothing of it.
    :return: The request's fields.
    """
    cells = {
        column.name: _cell(column.kind, values[column.name])
        for column in columns
        if column.name in values
    }
    if cover is None:
        return {"properties": cells}
    return {"properties": cells, "cover": {"type": "external", "external": {"url": cover}}}


def _held(kind: CellKind, cell: Mapping[str, Any]) -> Value:
    """
    Read a row's cell.

    :param kind: What its column holds.
    :param cell: The cell, as Notion answers it.
    :return: Its value, as :meth:`Notion.settle` gives it.
    """
    found = cell[_TYPES[kind]]
    if kind in {CellKind.TITLE, CellKind.TEXT}:
        return "".join(part["plain_text"] for part in found) or None
    if kind is CellKind.NAMES:
        return tuple(each["name"] for each in found)
    if found is not None and kind is CellKind.DATE:
        return _minute(found["start"])
    value: Value = found["name"] if found is not None and kind is CellKind.CHOICE else found
    return value


def _is_answer(response: httpx2.Response) -> str | None:
    """
    Tell whether an answer is one to read: JSON, or a refusal, which can be a proxy's page.

    :param response: The answer.
    :return: ``None`` when it is, else what it isn't.
    """
    return is_json(response) if response.is_success else None


def _refusal(response: httpx2.Response) -> CloudError:
    """
    Read why Notion refused a request.

    :param response: Its answer.
    :return: A :class:`RefusedError`, or another error for what would refuse every request.
    """
    if response.status_code == HTTPStatus.UNAUTHORIZED:
        message = "Notion refused the token: it is wrong, revoked or expired"
        return CloudError(message, advice="run steam-manager notion keep")
    error = {} if is_json(response) else response.json()
    if error.get("additional_data", {}).get("block_limit"):
        message = "the Notion workspace has reached its Free plan's block limit"
        advice = "a personal access token isn't held to it: run steam-manager notion keep"
        return CloudError(message, advice=advice)
    said = error.get("message") or f"HTTP {response.status_code}"
    return RefusedError(response.status_code, f"Notion refused it: {printable(said)}")


def _refuse_trashed(thing: Mapping[str, Any], what: str) -> None:
    """
    Refuse something in Notion's trash, where nothing can be written.

    :param thing: It, as Notion answers it.
    :param what: What it is, such as ``database``.
    :raise CloudError: When it is in the trash.
    """
    if thing["in_trash"]:
        message = f"the {what} is in Notion's trash"
        raise CloudError(message, advice="restore it in Notion, from Trash")


class Notion:
    """Notion, asked with one user's token."""

    title: ClassVar[str] = "Notion"
    """Its name."""
    holder: ClassVar[str] = "database"
    """What holds a copy's rows."""
    creates: ClassVar[str] = "It creates the database, with {columns} columns, under the page."
    """The preview's line for a first export."""
    starts: ClassVar[str] = "its first export creates its database under the page"
    """What a copy added for a page gets."""
    instead: ClassVar[str] = (
        "give the link of a page instead, under which the first export creates its database"
    )
    """What to give instead of the link of another tool's database."""
    on_adding: ClassVar[str] = (
        "Each row added is a block, and a Free Notion workspace holds a limited number of them "
        "unless the token is a personal access token; deleting a row gives none back."
    )
    """What the preview says of an export that adds rows."""
    on_dropping: ClassVar[str] = "Notion keeps removed columns under Deleted properties."
    """What the preview says of the columns an export removes."""
    batch: ClassVar[int] = 1
    """The most rows one request writes: a row is a page."""
    per_minute: ClassVar[int] = PER_MINUTE
    """How many requests it takes in a minute."""
    most_rows: ClassVar[int] = MOST_ROWS
    """The most rows a copy holds."""
    most_names: ClassVar[int | None] = MOST_NAMES
    """The most names a row's cell takes."""
    most_options: ClassVar[int | None] = MOST_OPTIONS
    """The most names a column offers."""
    covers: ClassVar[bool] = True
    """Whether a row shows its app's header image: as its page's cover."""
    folds: ClassVar[bool] = True
    """Whether it takes names that differ only in case for one: a select's options do."""

    @staticmethod
    def link(text: str) -> str:
        """
        Read the id of a Notion page or database, as :func:`notion_id` does.

        :param text: The id, or the link Notion copies.
        :return: The id, without dashes.
        """
        return notion_id(text)

    def __init__(self, transport: Transport, token: str) -> None:
        """
        Hold the token, which travels in a header alone.

        :param transport: Sends the requests.
        :param token: The token of an internal connection, or a personal access token.
        """
        self._transport = transport
        self._headers = {"Authorization": f"Bearer {token}", "Notion-Version": VERSION}

    async def owner(self) -> str:
        """
        Ask which workspace the token reaches, which checks the token too.

        :return: The workspace's name, or nothing when Notion doesn't name it.
        :raise CloudError: When Notion refuses the token.
        :raise RequestFailedError: When the request failed.
        """
        user = await self._ask("GET", "users/me")
        return printable(user.get("bot", {}).get("workspace_name") or "")

    @staticmethod
    def settle(kind: CellKind, value: Value) -> Value:
        """
        Make a value what Notion gives back once it is written, so the two can be compared.

        :param kind: What its column holds.
        :param value: The value.
        :return: It: an empty text as none, an unknown flag as no, a time to the minute in UTC,
            and names without commas, which Notion refuses, each once, cut to the hundred a row
            takes.
        """
        if kind is CellKind.FLAG:
            return bool(value)
        if kind is CellKind.NAMES:
            apart: dict[str, str] = {}
            for name in cast("tuple[str, ...]", value):
                if taken := name.replace(",", ";"):
                    apart.setdefault(taken.casefold(), taken)
            return tuple(apart.values())[:MOST_NAMES]
        if value and kind is CellKind.DATE:
            return _minute(str(value))
        return None if value == "" else value

    @staticmethod
    def same(kind: CellKind, wanted: Value, held: Value) -> bool:
        """
        Tell whether a cell already holds a value.

        :param kind: What its column holds.
        :param wanted: The value, settled.
        :param held: What the cell holds.
        :return: Whether writing it would change nothing: Notion takes a name in other capitals
            for the option it has, and a cell's names have no order.
        """
        if kind in {CellKind.CHOICE, CellKind.NAMES}:
            return _folded(wanted) == _folded(held)
        return wanted == held

    async def find(self, target: str) -> Found:
        """
        Tell whether an id names a page or a database.

        :param target: The id, as :func:`notion_id` reads it.
        :return: What it names.
        :raise CloudError: When it names neither, or one the token doesn't reach, or is in the
            trash, or when the database holds more than one data source; or when Notion refuses
            the token.
        :raise RequestFailedError: When a request failed.
        """
        try:
            database = await self._ask("GET", f"databases/{target}")
        except RefusedError as error:
            if error.status not in _ABSENT:
                raise
        else:
            _refuse_trashed(database, "database")
            sources = database["data_sources"]
            if len(sources) != 1:
                message = f"the database holds {len(sources)} data sources, and a copy has one"
                raise CloudError(message)
            return Found(target, notion_id(sources[0]["id"]))
        try:
            page = await self._ask("GET", f"pages/{target}")
        except RefusedError as error:
            if error.status not in _ABSENT:
                raise
            message = "Notion finds no page or database there that the token reaches"
            raise CloudError(message, advice=_SHARE) from error
        _refuse_trashed(page, "page")
        return Found(target, "")

    async def schema(self, table: str) -> Held:
        """
        Read a database's columns and the names it offers, without its rows.

        :param table: Its data source's id.
        :return: What it holds, with no row.
        :raise CloudError: When it isn't there, isn't shared or is in the trash, or when Notion
            refuses the token.
        :raise RequestFailedError: When the request failed.
        """
        try:
            source = await self._ask("GET", f"data_sources/{table}")
        except RefusedError as error:
            if error.status not in _ABSENT:
                raise
            message = "Notion finds no database there: it was deleted, or is no longer shared"
            raise CloudError(message, advice=_SHARE) from error
        _refuse_trashed(source, "database")
        properties = source["properties"]
        offered = (
            tuple(
                option["name"]
                for option in properties.get(column, {}).get(_TYPES[kind], {}).get("options", ())
            )
            for column, kind in ((STATUS, CellKind.CHOICE), (LISTS, CellKind.NAMES))
        )
        kinds = {name: _KINDS.get(each["type"]) for name, each in properties.items()}
        return Held(kinds, Names(*offered), [])

    async def read(self, table: str, managed: Collection[str]) -> Held:
        """
        Read a database.

        :param table: Its data source's id.
        :param managed: The columns to read in each row: the others are the user's own.
        :return: What it holds, archived rows included.
        :raise CloudError: When it can't be reached, as :meth:`schema` says, or holds more rows
            than a query reads.
        :raise RequestFailedError: When a request failed.
        """
        held = await self.schema(table)
        kinds = {name: kind for name in managed if (kind := held.columns.get(name)) is not None}
        # The title's id, which every database has, when no column is read: none would give all.
        wanted = {"filter_properties": list(kinds) or ["title"]}
        asked: dict[str, Any] = {
            "page_size": _PAGE,
            "sorts": [{"timestamp": "created_time", "direction": "ascending"}],
            "archive_status": "all",
        }
        while True:
            answer = await self._ask("POST", f"data_sources/{table}/query", asked, params=wanted)
            if (answer.get("request_status") or {}).get("type") == "incomplete":
                message = f"the database holds more rows than a query reads, {MOST_ROWS:,}"
                raise CloudError(message)
            held.rows.extend(
                HeldRow(
                    notion_id(row["id"]),
                    {name: _held(kind, row["properties"][name]) for name, kind in kinds.items()},
                    ((row["cover"] or {}).get("external") or {}).get("url"),
                )
                for row in answer["results"]
            )
            if not answer["has_more"]:
                return held
            asked["start_cursor"] = answer["next_cursor"]

    async def create(
        self, target: str, title: str, columns: Sequence[Column], names: Names
    ) -> str:
        """
        Create a copy's database.

        :param target: The id of the page it goes under.
        :param title: Its title.
        :param columns: Its columns.
        :param names: The statuses and lists its columns offer, in order.
        :return: Its data source's id.
        :raise CloudError: When Notion refuses, or when its answer was lost, so that the database
            may be there all the same.
        :raise RequestFailedError: When the request failed, and nothing was created.
        """
        body = {
            "parent": {"type": "page_id", "page_id": target},
            "title": [{"type": "text", "text": {"content": title}}],
            "initial_data_source": {
                "properties": {column.name: _config(column, names) for column in columns}
            },
        }
        try:
            database = await self._ask("POST", "databases", body, once=True)
        except RequestFailedError as error:
            if error.status in _NOT_DONE:
                raise
            message = f"{error}; Notion may have created the database all the same"
            advice = "look under the page, and delete an empty one, before you try again"
            raise CloudError(message, advice=advice) from error
        return notion_id(database["data_sources"][0]["id"])

    async def shape(
        self,
        table: str,
        *,
        add: Sequence[Column] = (),
        drop: Iterable[str] = (),
        names: Names,
    ) -> None:
        """
        Change a database's columns and the names they offer.

        :param table: Its data source's id.
        :param add: The columns to add.
        :param drop: The columns to remove, which must be there.
        :param names: Every status and list to offer, in order. One left out goes, and from the
            rows holding it too.
        :raise CloudError: When Notion refuses.
        :raise RequestFailedError: When the request failed.
        """
        offering = (Column(STATUS, CellKind.CHOICE), Column(LISTS, CellKind.NAMES))
        properties: dict[str, Any] = {
            **{column.name: _config(column, names) for column in (*offering, *add)},
            **dict.fromkeys(drop),
        }
        await self._ask("PATCH", f"data_sources/{table}", {"properties": properties})

    async def add_rows(self, table: str, rows: Sequence[Row], columns: Sequence[Column]) -> None:
        """
        Add rows, a request each: give one, so that it is added or not.

        :param table: The data source's id.
        :param rows: The rows, their values settled.
        :param columns: The columns they are for.
        :raise RefusedError: When Notion refuses a row.
        :raise CloudError: When it would refuse any.
        :raise RequestFailedError: When a request failed; the row may be there all the same.
        """
        body = {"parent": {"type": "data_source_id", "data_source_id": table}}
        for row in rows:
            content = body | _row(row.values, columns, row.cover)
            await self._ask("POST", "pages", content, once=True)

    async def change_rows(
        self,
        table: str,  # noqa: ARG002  # a page is known by its id alone
        changes: Sequence[Change],
        columns: Sequence[Column],
    ) -> None:
        """
        Change some cells of rows, a request each: give one, so that it is changed or not.

        :param table: The data source's id.
        :param changes: The changes; the cells they don't name stay as they are.
        :param columns: The copy's columns.
        :raise RefusedError: When Notion refuses a row.
        :raise CloudError: When it would refuse any.
        :raise RequestFailedError: When a request failed.
        """
        for change in changes:
            body = _row(change.values, columns, change.cover)
            await self._ask("PATCH", f"pages/{change.key}", body)

    async def remove_rows(
        self,
        table: str,  # noqa: ARG002  # a page is known by its id alone
        keys: Sequence[str],
    ) -> None:
        """
        Put rows in Notion's trash, a request each: give one, so that it goes or not.

        :param table: The data source's id.
        :param keys: The rows' ids.
        :raise RefusedError: When Notion refuses a row.
        :raise CloudError: When it would refuse any.
        :raise RequestFailedError: When a request failed.
        """
        for key in keys:
            await self._ask("PATCH", f"pages/{key}", {"in_trash": True})

    async def _ask(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        once: bool = False,
        params: Mapping[str, Sequence[str]] | None = None,
    ) -> dict[str, Any]:
        """
        Send Notion a request.

        :param method: ``GET``, ``POST`` or ``PATCH``.
        :param path: The endpoint, after the API's address.
        :param body: What to send, but for a ``GET``.
        :param once: Whether doing it twice makes two: it is then sent again only when Notion says
            that it did nothing.
        :param params: The query string's parameters, of a ``POST``.
        :return: The answer.
        :raise RefusedError: When Notion refuses this request.
        :raise CloudError: When it would refuse any.
        :raise RequestFailedError: When the request failed.
        """
        url = f"{API}/{path}"
        headers = {**self._headers, "Content-Type": "application/json"}
        content = json.dumps(body)
        if method == "GET":
            response = await self._transport.get(
                url, interval=INTERVAL, headers=self._headers, allow=_REFUSALS, check=_is_answer
            )
        elif method == "PATCH":
            response = await self._transport.patch(
                url,
                interval=INTERVAL,
                content=content,
                headers=headers,
                allow=_REFUSALS,
                check=_is_answer,
            )
        else:
            response = await self._transport.post(
                url,
                interval=INTERVAL,
                params=params,
                content=content,
                headers=headers,
                allow=_REFUSALS,
                check=_is_answer,
                retry=_NOT_DONE if once else True,
            )
        if not response.is_success:
            raise _refusal(response)
        answer: dict[str, Any] = response.json()
        return answer
