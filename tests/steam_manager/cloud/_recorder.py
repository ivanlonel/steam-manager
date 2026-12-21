"""A platform for the export's tests, which records the row writes it is asked."""

from typing import TYPE_CHECKING, ClassVar

from steam_manager.cloud.model import Found, RefusedError
from steam_manager.cloud.notion import Notion

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

    from steam_manager.cloud.model import CellKind, Change, Column, Held, Names, Row, Value


class Recorder:
    """A platform that records the row writes it is asked, two rows a call, refusing some calls."""

    title: ClassVar[str] = "Elsewhere"
    holder: ClassVar[str] = "table"
    creates: ClassVar[str] = "It creates the table, with {columns} columns."
    starts: ClassVar[str] = "its first export creates its table"
    instead: ClassVar[str] = "give another link"
    on_adding: ClassVar[str] = ""
    on_dropping: ClassVar[str] = ""
    batch: ClassVar[int] = 2
    per_minute: ClassVar[int] = 60
    most_rows: ClassVar[int] = 1_000_000
    most_names: ClassVar[int | None] = None
    most_options: ClassVar[int | None] = None
    covers: ClassVar[bool] = False
    folds: ClassVar[bool] = True

    @staticmethod
    def settle(kind: CellKind, value: Value) -> Value:
        """
        Settle a value as Notion does.

        :param kind: What its column holds.
        :param value: The value.
        :return: It, settled.
        """
        return Notion.settle(kind, value)

    @staticmethod
    def same(kind: CellKind, wanted: Value, held: Value) -> bool:
        """
        Compare a value with a cell as Notion does.

        :param kind: What its column holds.
        :param wanted: The value, settled.
        :param held: What the cell holds.
        :return: Whether they are the same.
        """
        return Notion.same(kind, wanted, held)

    def __init__(self, refusing: Collection[int] = ()) -> None:
        """
        Start with no call.

        :param refusing: The row writes to refuse, counted from 1.
        """
        self.calls: list[tuple[str, list[int | str]]] = []
        """Each row write, as what it does and the rows' apps or keys."""
        self._refusing = set(refusing)

    @staticmethod
    def link(text: str) -> str:
        """
        Read a link as it is.

        :param text: The link.
        :return: It.
        """
        return text

    async def find(self, target: str) -> Found:
        """
        Find a page.

        :param target: Its id.
        :return: It, as a page.
        """
        return Found(target, "")

    async def schema(self, table: str) -> Held:
        """
        Read no schema: no test asks.

        :param table: The table.
        :return: Nothing: it raises.
        :raise NotImplementedError: Always.
        """
        raise NotImplementedError

    async def read(self, table: str, managed: Collection[str]) -> Held:
        """
        Read nothing: no test asks.

        :param table: The table.
        :param managed: Its columns.
        :return: Nothing: it raises.
        :raise NotImplementedError: Always.
        """
        raise NotImplementedError

    async def create(
        self,
        target: str,  # noqa: ARG002  # the protocol's
        title: str,  # noqa: ARG002  # the protocol's
        columns: Sequence[Column],  # noqa: ARG002  # the protocol's
        names: Names,  # noqa: ARG002  # the protocol's
    ) -> str:
        """
        Create a table.

        :param target: Where.
        :param title: Its title.
        :param columns: Its columns.
        :param names: Its names.
        :return: Its id.
        """
        return "table"

    async def shape(
        self,
        table: str,
        *,
        add: Sequence[Column] = (),
        drop: Iterable[str] = (),
        names: Names,
    ) -> None:
        """
        Change nothing.

        :param table: The table.
        :param add: Columns to add.
        :param drop: Columns to drop.
        :param names: Its names.
        """

    async def add_rows(
        self,
        table: str,  # noqa: ARG002  # the protocol's
        rows: Sequence[Row],
        columns: Sequence[Column],  # noqa: ARG002  # the protocol's
    ) -> None:
        """
        Record rows added.

        :param table: The table.
        :param rows: The rows.
        :param columns: Their columns.
        """
        self._call("add", [row.appid for row in rows])

    async def change_rows(
        self,
        table: str,  # noqa: ARG002  # the protocol's
        changes: Sequence[Change],
        columns: Sequence[Column],  # noqa: ARG002  # the protocol's
    ) -> None:
        """
        Record rows changed.

        :param table: The table.
        :param changes: The changes.
        :param columns: Their columns.
        """
        self._call("change", [each.key for each in changes])

    async def remove_rows(self, table: str, keys: Sequence[str]) -> None:  # noqa: ARG002  # the protocol's
        """
        Record rows removed.

        :param table: The table.
        :param keys: The rows' keys.
        """
        self._call("remove", list(keys))

    def _call(self, verb: str, rows: list[int | str]) -> None:
        """
        Record a row write, or refuse it.

        :param verb: What it does.
        :param rows: The rows' apps or keys.
        :raise RefusedError: When it is one to refuse.
        """
        self.calls.append((verb, rows))
        if len(self.calls) in self._refusing:
            raise RefusedError(400, "Elsewhere refused it: no")
