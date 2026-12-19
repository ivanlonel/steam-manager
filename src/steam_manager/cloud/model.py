"""What the cloud copies share, whatever the platform."""

from dataclasses import dataclass
from enum import StrEnum
from typing import Final, NamedTuple

from pydantic import BaseModel, ConfigDict

from steam_manager.organize.common import UserDataError

__all__ = [
    "LISTS",
    "STATUS",
    "CellKind",
    "CloudCopy",
    "CloudError",
    "Column",
    "Held",
    "HeldRow",
    "Names",
    "Platform",
    "Row",
    "Value",
]


class CloudError(UserDataError):
    """A cloud copy can't be read or written as asked; nothing in the message is a secret."""


STATUS: Final = "tracking_status"
"""The column of a cloud copy holding each app's tracking status."""
LISTS: Final = "custom_lists"
"""The column of a cloud copy holding each app's custom lists."""


class Platform(StrEnum):
    """Where a cloud copy is."""

    NOTION = "notion"
    """A database in Notion."""


class CloudCopy(BaseModel):
    """A cloud copy as a profile's settings keep it, under its name."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    platform: Platform
    """Where it is."""
    target: str
    """The id of the page it is made in, or of the database it is."""
    preset: str
    """The preset of ``v_games`` that picks its apps and columns."""
    table: str = ""
    """The id of what holds its rows, Notion's data source; empty until the first export."""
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
    """Its rows, the oldest first."""
