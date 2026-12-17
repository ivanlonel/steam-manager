"""Find the tag a name means, among those Steam lists and those the user applied."""

from typing import TYPE_CHECKING, NamedTuple

from sqlalchemy import select

from steam_manager.answers import Kind
from steam_manager.db.schema.account import AppliedTag
from steam_manager.db.schema.lookups import Tag
from steam_manager.organize.common import require_loaded, seen_name
from steam_manager.sync import Step

if TYPE_CHECKING:
    from sqlalchemy import Engine

__all__ = ["FoundTag", "find_tag"]


class FoundTag(NamedTuple):
    """A tag Steam knows."""

    tagid: int
    """Its id."""
    name: str
    """Its name, as Steam writes it."""


def find_tag(engine: Engine, name: str) -> FoundTag | None:
    """
    Find a tag by its name: the exact one, else one that looks the same.

    Steam lists the tags many players use, so one the user made up is known only from the apps
    read for the user's tags. Told that there is none, the user could create it again.

    :param engine: The profile database.
    :param name: The name.
    :return: The tag, one Steam lists before one only the user has, or ``None`` for a new name.
    :raise UserDataError: When no sync has fetched Steam's tags.
    """
    with engine.connect() as connection:
        require_loaded(
            connection, Kind.TAGS, "no sync has fetched Steam's tags yet", sync=Step.LOOKUPS
        )
        rows = [
            row
            for source in (Tag, AppliedTag)
            for row in connection.execute(select(source.tagid, source.name).order_by(source.tagid))
        ]
    alike = [
        FoundTag(row.tagid, row.name)
        for row in rows
        if row.name is not None and seen_name(row.name) == seen_name(name)
    ]
    return next((tag for tag in alike if tag.name == name), alike[0] if alike else None)
