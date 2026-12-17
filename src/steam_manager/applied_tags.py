"""Find the tag a name means, among those Steam lists and those the user applied."""

from typing import TYPE_CHECKING, NamedTuple

from sqlalchemy import select

from steam_manager.answers import Kind
from steam_manager.db.schema.account import AppliedTag
from steam_manager.db.schema.lookups import Tag
from steam_manager.organize.common import UserDataError, require_loaded, seen_name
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
    Find a tag by its name, the exact one, else one that looks the same; or by its number.

    In some languages two of Steam's tags share a name, as *Combat* does in French (checked
    2026-12-17). A tag is a public vote, so neither is picked: the number says which.

    Steam lists the tags many players use, so one the user made up is known only from the apps
    read for the user's tags. Told that there is none, the user could create it again.

    :param engine: The profile database.
    :param name: The name, or the number of one no tag is called by.
    :return: The tag, one Steam lists before one only the user has, or ``None`` for a new name.
    :raise UserDataError: When no sync has fetched Steam's tags, or tags share the name.
    """
    with engine.connect() as connection:
        require_loaded(
            connection, Kind.TAGS, "no sync has fetched Steam's tags yet", sync=Step.LOOKUPS
        )
        listed, own = (
            [
                FoundTag(row.tagid, row.name)
                for row in connection.execute(
                    select(source.tagid, source.name).distinct().order_by(source.tagid)
                )
                if row.name is not None
            ]
            for source in (Tag, AppliedTag)
        )
    for found in (
        [tag for tag in (*listed, *own) if tag.name == name],
        [tag for tag in listed if seen_name(tag.name) == seen_name(name)],
        [tag for tag in own if seen_name(tag.name) == seen_name(name)],
        [tag for tag in (*listed, *own) if str(tag.tagid) == name][:1],
    ):
        if len(numbers := sorted({tag.tagid for tag in found})) > 1:
            message = (
                f"{len(numbers)} tags are called {found[0].name}: name one by its number, "
                f"{' or '.join(map(str, numbers))}"
            )
            raise UserDataError(message)
        if found:
            return found[0]
    return None
