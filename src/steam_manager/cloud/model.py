"""What the cloud copies share, whatever the platform."""

from enum import StrEnum
from typing import NamedTuple

from pydantic import BaseModel, ConfigDict

from steam_manager.organize.common import UserDataError

__all__ = ["CloudCopy", "CloudError", "Names", "Platform"]


class CloudError(UserDataError):
    """A cloud copy can't be read or written as asked; nothing in the message is a secret."""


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


class Names(NamedTuple):
    """The tracking statuses and the custom lists, by name, those no app has included."""

    statuses: tuple[str, ...]
    """The statuses."""
    lists: tuple[str, ...]
    """The custom lists."""
