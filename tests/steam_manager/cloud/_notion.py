"""An in-memory Notion for the cloud copies' tests, behind the transport the adapter sends with."""

import json
import uuid
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Final

import httpx2

from steam_manager.cloud.notion import Notion
from tests._fakes import FakeClock, transport_for

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping

PAGE: Final = uuid.UUID(int=1).hex
"""The page shared with the connection, under which a first export makes its database."""
TYPES: Final = (
    "title",
    "rich_text",
    "number",
    "checkbox",
    "date",
    "url",
    "select",
    "multi_select",
    "formula",
)
"""The property types it knows, one of which no copy uses."""
PLAYED: Final = {"tracking_status": {"select": {"name": "played"}}}
"""A row's new status, as Notion's app sends it."""


class _Refusal(Exception):  # noqa: N818  # a step of the fake, not an error of its tests
    """An error Notion answers a request with."""

    def __init__(self, status: int, code: str, message: str) -> None:
        """
        Hold the answer.

        :param status: Its HTTP status.
        :param code: Notion's code for it.
        :param message: What it says.
        """
        super().__init__(message)
        self.answer: httpx2.Response = refusal(status, code, message)
        """The answer."""


def refusal(status: int, code: str, message: str = "no", **data: object) -> httpx2.Response:
    r"""
    Make an error as Notion answers one.

    :param status: Its HTTP status.
    :param code: Notion's code for it, such as ``validation_error``.
    :param message: What it says.
    :param \*\*data: Its ``additional_data``, when it has any.
    :return: The answer.
    """
    error = {"object": "error", "status": status, "code": code, "message": message}
    return httpx2.Response(status, json={**error, **({"additional_data": data} if data else {})})


def _dashed(key: str) -> str:
    """
    Write an id as Notion's answers do.

    :param key: The id.
    :return: It with dashes.
    """
    return str(uuid.UUID(key))


class FakeNotion:  # pylint: disable=too-many-instance-attributes  # a field per thing tests read
    """
    Notion as the adapter meets it: pages, databases with one data source each, and their rows.

    It answers as Notion did when asked on 2026-12-19: it keeps a date to the minute, takes a name
    in other capitals for the option it has, clears a dropped option from the rows holding it,
    and answers 400 to the id of something else and 404 to one it doesn't know.
    """

    def __init__(self) -> None:
        """Start with one empty page, shared with the connection."""
        self.pages: dict[str, dict[str, Any]] = {PAGE: {"in_trash": False}}
        """The pages, by id, rows included: each row with its data source, properties and cover."""
        self.databases: dict[str, dict[str, Any]] = {}
        """The databases, by id: each with its title, parent and data sources."""
        self.sources: dict[str, dict[str, Any]] = {}
        """The data sources, by id: each with its properties."""
        self.asked: list[tuple[str, str, Any]] = []
        """Each request's method, path after ``/v1/`` and body, in order."""
        self.filtered: list[list[str]] = []
        """Each query's ``filter_properties``, in order."""
        self.cap = 10_000
        """The most rows a query gives."""
        self.fail: Callable[[str, str, Any], int | httpx2.Response | None] = lambda *_: None
        """Gives a status or an answer instead of doing what is asked, or ``None``."""
        self.lose: Callable[[str, str, Any], bool] = lambda *_: False
        """Tells whether an answer is lost once the request is done: a 503 comes instead."""

    def notion(self) -> Notion:
        """
        Make an adapter that asks this Notion.

        :return: The adapter.
        """
        return Notion(transport_for(self, FakeClock()), "secret-notion")

    @property
    def database(self) -> tuple[str, dict[str, Any]]:
        """The first database created: its id, and what it holds."""
        return next(iter(self.databases.items()))

    @property
    def writes(self) -> list[tuple[str, str]]:
        """Each request that changes something: its method and path, in order."""
        return [
            (method, path)
            for method, path, _ in self.asked
            if method == "PATCH" or (method == "POST" and not path.endswith("/query"))
        ]

    def rows(self, source: str) -> list[dict[str, Any]]:
        """
        List a data source's rows that aren't in the trash.

        :param source: Its id.
        :return: The rows, the oldest first.
        """
        return [
            page
            for page in self.pages.values()
            if page.get("source") == source and not page["in_trash"]
        ]

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        """
        Answer a request, unless :attr:`fail` answers it.

        :param request: The request.
        :return: The answer.
        """
        path = request.url.path.removeprefix("/v1/")
        body = json.loads(request.content) if request.content else None
        asked = (request.method, path, body)
        self.asked.append(asked)
        wanted = request.url.params.get_list("filter_properties")
        if path.endswith("/query"):
            self.filtered.append(wanted)
        failed = self.fail(*asked)
        if isinstance(failed, httpx2.Response):
            return failed
        if failed is not None:
            return httpx2.Response(failed)
        try:
            answer = self._answer(*asked, wanted=wanted)
        except _Refusal as refused:
            return refused.answer
        if self.lose(*asked):
            return refusal(503, "service_unavailable", "The change was saved")
        return httpx2.Response(200, json=answer)

    def _answer(
        self,
        method: str,
        path: str,
        body: Any,  # noqa: ANN401  # JSON
        *,
        wanted: Collection[str] = (),
    ) -> dict[str, Any]:
        """
        Do what a request asks.

        :param method: Its method.
        :param path: Its path after ``/v1/``.
        :param body: Its body.
        :param wanted: The properties a query asks for by name; every one when none.
        :return: The object to answer.
        :raise _Refusal: When Notion would refuse it.
        """
        kind, _, rest = path.partition("/")
        key, _, action = rest.replace("-", "").partition("/")
        if path == "users/me":
            return {"object": "user", "type": "bot", "bot": {"workspace_name": "Games"}}
        if (method, path) == ("POST", "databases"):
            return self._make_database(body)
        if (method, path) == ("POST", "pages"):
            return self._make_row(body)
        held = {"databases": self.databases, "pages": self.pages, "data_sources": self.sources}
        if key not in held[kind]:
            if kind != "data_sources" and key in {**self.databases, **self.pages}:
                raise _Refusal(400, "validation_error", f"Provided ID {rest} is another thing.")
            raise _Refusal(404, "object_not_found", f"Could not find object with ID: {rest}.")
        if action == "query":
            if self._trashed(key):
                raise _Refusal(404, "object_not_found", f"Could not find data_source: {rest}.")
            return self._query(key, body, wanted)
        if method == "PATCH" and held[kind][key].get("in_trash"):
            raise _Refusal(400, "validation_error", "Can't edit block that is archived.")
        if method == "PATCH":
            (self._change_source if kind == "data_sources" else self._change_page)(key, body)
        return self._object(kind, key)

    def _object(self, kind: str, key: str, wanted: Collection[str] = ()) -> dict[str, Any]:
        """
        Write an object as Notion answers it.

        :param kind: ``databases``, ``pages`` or ``data_sources``.
        :param key: Its id.
        :param wanted: The properties of a page to give; every one when none.
        :return: The object.
        """
        if kind == "databases":
            database = self.databases[key]
            sources = [{"id": _dashed(each), "name": "Games"} for each in database["sources"]]
            return {
                "object": "database",
                "id": _dashed(key),
                "in_trash": database["in_trash"],
                "data_sources": sources,
            }
        if kind == "data_sources":
            source = self.sources[key]
            properties = {
                name: {"id": name, "name": name, **config}
                for name, config in source["properties"].items()
            }
            return {
                "object": "data_source",
                "id": _dashed(key),
                "in_trash": self._trashed(key),
                "properties": properties,
            }
        page = self.pages[key]
        cover = page.get("cover")
        return {
            "object": "page",
            "id": _dashed(key),
            "in_trash": page["in_trash"],
            "cover": cover and {"type": "external", "external": {"url": cover}},
            "properties": {
                name: self._cell(config["type"], page["properties"].get(name))
                for name, config in self._properties(page).items()
                if not wanted or name in wanted
            },
        }

    def _trashed(self, source: str) -> bool:
        """
        Tell whether a data source's database is in the trash.

        :param source: The data source's id.
        :return: Whether it is.
        """
        return any(
            database["in_trash"]
            for database in self.databases.values()
            if source in database["sources"]
        )

    def _properties(self, page: Mapping[str, Any]) -> dict[str, Any]:
        """
        Find a row's columns.

        :param page: The row, or a page in no database.
        :return: Its data source's properties; none for a page.
        """
        properties: dict[str, Any] = self.sources.get(page.get("source", ""), {}).get(
            "properties", {}
        )
        return properties

    @staticmethod
    def _cell(kind: str, value: Any) -> dict[str, Any]:  # noqa: ANN401  # JSON
        """
        Write a row's value as Notion answers it.

        :param kind: The property's type.
        :param value: What the row holds.
        :return: The property value.
        """
        if kind in {"title", "rich_text"}:
            value = [{"type": "text", "plain_text": text} for text in value or []]
        elif kind == "date":
            value = value and {"start": value, "end": None}
        elif kind == "select":
            value = value and {"name": value}
        elif kind == "multi_select":
            value = [{"name": name} for name in value or []]
        elif kind == "checkbox":
            value = bool(value)
        return {"id": "x", "type": kind, kind: value}

    def _make_database(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """
        Create a database under a page.

        :param body: The request's body.
        :return: The database.
        :raise _Refusal: When the page isn't there.
        """
        page = body["parent"]["page_id"]
        if page not in self.pages or self.pages[page]["in_trash"]:
            raise _Refusal(404, "object_not_found", f"Could not find page with ID: {page}.")
        source, key = uuid.uuid4().hex, uuid.uuid4().hex
        self.sources[source] = {"properties": {}}
        self.databases[key] = {
            "in_trash": False,
            "title": body["title"][0]["text"]["content"],
            "parent": page,
            "sources": [source],
        }
        self._change_source(source, body["initial_data_source"])
        return self._object("databases", key)

    def _change_source(self, key: str, body: Mapping[str, Any]) -> None:
        """
        Change a data source's columns.

        :param key: Its id.
        :param body: The request's body.
        :raise _Refusal: When a column to remove isn't there.
        """
        properties = self.sources[key]["properties"]
        for name, config in body["properties"].items():
            if config is None:
                if name not in properties:
                    raise _Refusal(404, "object_not_found", f"Could not find {name}.")
                del properties[name]
                for row in self.rows(key):
                    row["properties"].pop(name, None)
                continue
            (kind,) = config
            before = properties.get(name)
            properties[name] = {"type": kind, kind: dict(config[kind])}
            if "options" in config[kind]:
                kept = before[kind]["options"] if before and before["type"] == kind else []
                asked = [option["name"] for option in config[kind]["options"]]
                self._set_options(key, name, kind, kept, asked)

    def _set_options(
        self, key: str, name: str, kind: str, kept: Iterable[Any], asked: list[str]
    ) -> None:
        """
        Give a select column exactly some options, in order, clearing the others from its rows.

        :param key: The data source's id.
        :param name: The column.
        :param kind: ``select`` or ``multi_select``.
        :param kept: The options it had.
        :param asked: The names asked for.
        :raise _Refusal: When there are over 1,000, or one holds a comma.
        """
        if len(asked) > 1000 or any("," in each for each in asked):
            raise _Refusal(400, "validation_error", "options failed validation")
        spelled = {option["name"].casefold(): option["name"] for option in kept}
        names = list(dict.fromkeys(spelled.get(each.casefold(), each) for each in asked))
        self.sources[key]["properties"][name][kind]["options"] = [{"name": each} for each in names]
        for row in self.rows(key):
            held = row["properties"].get(name)
            if kind == "multi_select":
                row["properties"][name] = [each for each in held or [] if each in names]
            elif held not in names:
                row["properties"][name] = None

    def _make_row(self, body: Mapping[str, Any]) -> dict[str, Any]:
        """
        Add a row to a data source.

        :param body: The request's body.
        :return: The row.
        """
        source = body["parent"]["data_source_id"]
        key = uuid.uuid4().hex
        row = {"in_trash": False, "source": source, "properties": {}, "cover": None}
        self._fill(row, body)
        self.pages[key] = row
        return self._object("pages", key)

    def _change_page(self, key: str, body: Mapping[str, Any]) -> None:
        """
        Change a row's values or cover, or put it in the trash.

        :param key: Its id.
        :param body: The request's body.
        """
        self.pages[key]["in_trash"] = body.get("in_trash", self.pages[key]["in_trash"])
        self._fill(self.pages[key], body)

    def _fill(self, row: dict[str, Any], body: Mapping[str, Any]) -> None:
        """
        Put a request's values and cover in a row, adding the options its names need.

        :param row: The row.
        :param body: The request's body.
        :raise _Refusal: When a value isn't one its column takes.
        """
        config = self.sources[row["source"]]["properties"]
        filled = {}
        for name, value in body.get("properties", {}).items():
            if name not in config or [*value] != [config[name]["type"]]:
                raise _Refusal(400, "validation_error", f"{name} is not a property that exists.")
            filled[name] = self._taken(config[name], value[config[name]["type"]])
        row["properties"].update(filled)
        if body.get("cover"):
            row["cover"] = body["cover"]["external"]["url"]

    @staticmethod
    def _taken(config: Mapping[str, Any], value: Any) -> Any:  # noqa: ANN401  # JSON
        """
        Read a value written to a row as Notion keeps it.

        :param config: The column.
        :param value: What was sent.
        :return: What the row holds.
        :raise _Refusal: When Notion wouldn't take it.
        """
        kind = config["type"]
        if kind in {"title", "rich_text"}:
            texts = [part["text"]["content"] for part in value]
            if any(len(text.encode("utf-16-le")) > 4000 for text in texts):
                raise _Refusal(400, "validation_error", "text.content should be ≤ 2000")
            return texts
        if kind == "date" and value and len(value["start"]) > len("2026-12-19"):
            start = datetime.fromisoformat(value["start"]).astimezone(UTC)
            return f"{start:%Y-%m-%dT%H:%M}:00.000+00:00"
        if kind == "date":
            return value and value["start"]
        if kind == "url" and value is not None and not 0 < len(value) <= 2000:
            raise _Refusal(400, "validation_error", "url.length should be ≤ 2000")
        if kind not in {"select", "multi_select"}:
            return value
        names = [each["name"] for each in ([value] if kind == "select" else value) if each]
        if len(names) > 100 or any("," in name or not name for name in names):
            raise _Refusal(400, "validation_error", "multi_select failed validation")
        options = config[kind].setdefault("options", [])
        for name in names:
            if name.casefold() not in {option["name"].casefold() for option in options}:
                options.append({"name": name})
        spelled = {option["name"].casefold(): option["name"] for option in options}
        taken = list(dict.fromkeys(spelled[name.casefold()] for name in names))
        return taken if kind == "multi_select" else next(iter(taken), None)

    def _query(self, key: str, body: Mapping[str, Any], wanted: Collection[str]) -> dict[str, Any]:
        """
        Give a page of a data source's rows.

        :param key: Its id.
        :param body: The request's body.
        :param wanted: The properties to give; every one when none.
        :return: The list.
        """
        found = [
            page
            for page, row in self.pages.items()
            if row.get("source") == key and not row["in_trash"]
        ]
        start = int(body.get("start_cursor", 0))
        end = min(start + body["page_size"], self.cap)
        more = end < min(len(found), self.cap)
        answer = {
            "object": "list",
            "results": [self._object("pages", page, wanted) for page in found[start:end]],
            "has_more": more,
            "next_cursor": str(end) if more else None,
        }
        if not more and len(found) > self.cap:
            reason = {"type": "incomplete", "incomplete_reason": "query_result_limit_reached"}
            answer["request_status"] = reason
        return answer


def edited(fake: FakeNotion, properties: Mapping[str, object], *, appid: int | None = 620) -> None:
    """
    Edit a row in Notion as its app does, or add one when no row is named.

    :param fake: The Notion.
    :param properties: The values it sends.
    :param appid: The app whose row it edits, or ``None`` to add a row.
    """
    source = next(iter(fake.sources))
    if appid is None:
        body = {"parent": {"data_source_id": source}, "properties": properties}
        request = httpx2.Request("POST", "https://api.notion.com/v1/pages", json=body)
    else:
        key = next(
            key
            for key, page in fake.pages.items()
            if page.get("source") == source and page["properties"].get("appid") == appid
        )
        url = f"https://api.notion.com/v1/pages/{key}"
        request = httpx2.Request("PATCH", url, json={"properties": properties})
    assert fake(request).status_code == 200
