"""What the cloud copies share, whatever the platform."""

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, ClassVar, Final, NamedTuple, Protocol

from pydantic import BaseModel, ConfigDict

from steam_manager.organize.common import UserDataError

if TYPE_CHECKING:
    from collections.abc import Collection, Iterable, Sequence

__all__ = [
    "LISTS",
    "STATUS",
    "Adapter",
    "CellKind",
    "Change",
    "CloudCopy",
    "CloudError",
    "Column",
    "Found",
    "Held",
    "HeldRow",
    "Names",
    "Platform",
    "RefusedError",
    "Row",
    "Value",
    "printable",
]

_SHOWN: Final = 200


class CloudError(UserDataError):
    """A cloud copy can't be read or written as asked; nothing in the message is a secret."""


class RefusedError(CloudError):
    """A platform refused a request for its own sake, such as one row's: others may still go."""

    def __init__(self, status: int, message: str) -> None:
        """
        Hold the refusal.

        :param status: The answer's HTTP status.
        :param message: What to say, naming the platform and its reason.
        """
        super().__init__(message)
        self.status: int = status
        """The answer's HTTP status."""


def printable(text: str) -> str:
    """
    Make text a platform sent safe to print: no control character, and short.

    :param text: The text, such as a workspace's name.
    :return: It, each character that isn't printable as a space, cut to 200 characters.
    """
    return "".join(char if char.isprintable() else " " for char in text)[:_SHOWN]


STATUS: Final = "tracking_status"
"""The column of a cloud copy holding each app's tracking status."""
LISTS: Final = "custom_lists"
"""The column of a cloud copy holding each app's custom lists."""


class Platform(StrEnum):
    """Where a cloud copy is."""

    NOTION = "notion"
    """A database in Notion."""
    SHEETS = "sheets"
    """A sheet of a Google spreadsheet, beside the sheet of its names."""


class CloudCopy(BaseModel):
    """A cloud copy as a profile's settings keep it, under its name."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: Platform
    """Where it is."""
    target: str
    """The id of the Notion page it is made in, or of the database it is; or the spreadsheet's."""
    preset: str
    """The preset of ``v_games`` that picks its apps and columns."""
    table: str = ""
    """
    What holds its rows; empty until the first export.

    In Notion, the id of the data source. In Google Sheets, the spreadsheet's id, then the ids of
    the copy's sheet and of the sheet of its names, each after a slash.
    """
    columns: tuple[str, ...] = ()
    """The columns the last export wrote, the only ones steam-manager reads or changes."""


class CellKind(StrEnum):
    """What a column of a cloud copy holds, which each platform has a column type for."""

    TITLE = "title"
    """The app's name, which names the row."""
    NUMBER = "number"
    """A number."""
    FLAG = "flag"
    """Yes or no."""
    DATE = "date"
    """A date, or a date and time."""
    LINK = "link"
    """A web address."""
    CHOICE = "choice"
    """One of some names: the app's tracking status."""
    NAMES = "names"
    """Any of some names, such as the app's custom lists."""
    TEXT = "text"
    """Anything else."""


type Value = str | float | bool | tuple[str, ...] | None
"""What a cell holds: names as a tuple, dates as the reports give them, blank as ``None``."""


class Column(NamedTuple):
    """A column of a cloud copy."""

    name: str
    """Its name."""
    kind: CellKind
    """What it holds."""


@dataclass(frozen=True, slots=True)
class Row:
    """An app as a cloud copy should hold it."""

    appid: int
    """The app."""
    values: dict[str, Value]
    """Its value in each column."""
    cover: str | None
    """The address of its header image, or ``None`` when the store sent none."""


class Names(NamedTuple):
    """The tracking statuses and the custom lists, by name, those no app has included."""

    statuses: tuple[str, ...]
    """The statuses."""
    lists: tuple[str, ...]
    """The custom lists."""


@dataclass(frozen=True, slots=True)
class HeldRow:
    """A row as a cloud copy holds it."""

    key: str
    """What the platform knows it by: in Notion, its page's id."""
    values: dict[str, Value]
    """Its value in each column steam-manager manages."""
    cover: str | None
    """The address of its cover, or ``None`` for none, or an image uploaded there."""


@dataclass(frozen=True, slots=True)
class Held:
    """What a cloud copy holds."""

    columns: dict[str, CellKind | None]
    """Every column's kind, the user's own included; ``None`` for a type no column here takes."""
    names: Names
    """The statuses and lists it offers, in its order."""
    rows: list[HeldRow]
    """Its rows, in the copy's order, top to bottom: in Notion, the oldest first."""
    typed: bool = True
    """Whether its columns have types, which a platform without them gives as ``None``."""

    def holds(self, column: Column) -> bool:
        """
        Tell whether the copy has a column, by its name, and by its kind when its columns have one.

        :param column: The column.
        :return: Whether it has it.
        """
        if column.name not in self.columns:
            return False
        return not self.typed or self.columns[column.name] is column.kind


class Found(NamedTuple):
    """What a link names on a platform."""

    target: str
    """Its id."""
    table: str
    """The id of what holds a copy's rows when it is one; nothing when it is where one goes."""


class Change(NamedTuple):
    """A change an export makes to a row."""

    key: str
    """The row's key in the copy."""
    values: dict[str, Value]
    """The cells that change, settled."""
    cover: str | None
    """The address of its new cover, or ``None`` to leave the one it has."""


class Adapter(Protocol):
    """
    A platform the cloud copies can be on, as an export and an import reach it.

    A write of rows that raises :class:`RefusedError` or
    :class:`~steam_manager.transport.RequestFailedError` fails those rows alone, and an export goes
    on with the others. Any other error stops it, as every request after it would fail too.
    """

    title: ClassVar[str]
    """Its name, such as ``Notion``."""
    holder: ClassVar[str]
    """What holds a copy's rows there, such as ``database``."""
    creates: ClassVar[str]
    """The preview's line for a first export, with ``{columns}`` for how many columns."""
    starts: ClassVar[str]
    """What a copy added to a place for one gets, as the command that adds it says."""
    instead: ClassVar[str]
    """What to give instead of the link of something that isn't a copy steam-manager made."""
    on_adding: ClassVar[str]
    """What the preview says of an export that adds rows, or nothing."""
    on_dropping: ClassVar[str]
    """What the preview says of the columns an export removes, or nothing."""
    batch: ClassVar[int]
    """The most rows one request writes."""
    per_minute: ClassVar[int]
    """How many requests it takes in a minute."""
    most_rows: ClassVar[int]
    """The most rows a copy holds."""
    most_names: ClassVar[int | None]
    """The most names a row's cell takes, or ``None`` for no limit."""
    most_options: ClassVar[int | None]
    """The most names a column offers, or ``None`` for no limit."""
    covers: ClassVar[bool]
    """Whether a row shows its app's header image."""
    folds: ClassVar[bool]
    """Whether it takes two names that differ only in case for one, offering one of them."""

    @staticmethod
    def link(text: str) -> str:
        """
        Read the id in a link to a place on the platform.

        :param text: The link, or the id.
        :return: The id.
        """

    @staticmethod
    def settle(kind: CellKind, value: Value) -> Value:
        """
        Make a value what the platform gives back once it is written, so the two can be compared.

        :param kind: What its column holds.
        :param value: The value.
        :return: It, settled.
        """

    @staticmethod
    def same(kind: CellKind, wanted: Value, held: Value) -> bool:
        """
        Tell whether a cell already holds a value.

        :param kind: What its column holds.
        :param wanted: The value, settled.
        :param held: What the cell holds.
        :return: Whether writing it would change nothing.
        """

    async def find(self, target: str) -> Found:
        """
        Tell what an id names: a copy, or a place for one.

        :param target: The id.
        :return: What it names.
        """

    async def schema(self, table: str) -> Held:
        """
        Read a copy's columns and the names it offers, without its rows.

        :param table: What holds its rows.
        :return: What it holds, with no row.
        """

    async def read(self, table: str, managed: Collection[str]) -> Held:
        """
        Read a copy.

        :param table: What holds its rows.
        :param managed: The columns to read in each row: the others are the user's own.
        :return: What it holds.
        """

    async def create(
        self, target: str, title: str, columns: Sequence[Column], names: Names
    ) -> str:
        """
        Create what holds a copy's rows.

        :param target: Where it goes.
        :param title: Its title.
        :param columns: Its columns.
        :param names: The statuses and lists its columns offer, in order.
        :return: Its id, the copy's table.
        """

    async def shape(
        self,
        table: str,
        *,
        add: Sequence[Column] = (),
        drop: Iterable[str] = (),
        names: Names,
    ) -> None:
        """
        Change a copy's columns and the names they offer.

        :param table: What holds its rows.
        :param add: The columns to add.
        :param drop: The columns to remove.
        :param names: Every status and list to offer, in order.
        """

    async def add_rows(self, table: str, rows: Sequence[Row], columns: Sequence[Column]) -> None:
        """
        Add rows, all of them or none.

        :param table: What holds the rows.
        :param rows: The rows, their values settled.
        :param columns: The columns they are for.
        """

    async def change_rows(
        self, table: str, changes: Sequence[Change], columns: Sequence[Column]
    ) -> None:
        """
        Change some cells of rows, all of them or none.

        :param table: What holds the rows.
        :param changes: The changes.
        :param columns: The copy's columns.
        """

    async def remove_rows(self, table: str, keys: Sequence[str]) -> None:
        """
        Remove rows, all of them or none.

        :param table: What holds the rows.
        :param keys: The rows' keys.
        """
