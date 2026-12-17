"""Find the tag a name means, and tell what the user said of an app's tags."""

from typing import TYPE_CHECKING, NamedTuple

from sqlalchemy import select

from steam_manager.answers import Kind
from steam_manager.db.schema.account import AppliedTag
from steam_manager.db.schema.classification import AppTag
from steam_manager.db.schema.lookups import Tag
from steam_manager.db.schema.progress import LoadedAnswer
from steam_manager.organize.common import (
    UserDataError,
    name_problem,
    require_loaded,
    seen_name,
)
from steam_manager.steam.writes import TagVote
from steam_manager.sync import Step

if TYPE_CHECKING:
    from sqlalchemy import Engine

__all__ = ["AppTags", "FoundTag", "find_tag", "known_tags", "tags_of"]


class FoundTag(NamedTuple):
    """A tag Steam knows."""

    tagid: int
    """Its id."""
    name: str
    """Its name, as Steam writes it."""


class AppTags(NamedTuple):
    """An app's tags, as its page offers them, without any that has no name to show."""

    read: bool
    """Whether a sync or a write read the app's store page for the user's tags."""
    applied: list[FoundTag]
    """Those the user applied, by name."""
    reported: list[FoundTag]
    """Those the user reported as wrong, by name."""
    shown: list[str]
    """The names of those everyone sees on the app, the heaviest first, but for the reported."""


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


def known_tags(engine: Engine) -> list[str]:
    """
    List the tags a change can name: Steam's, and the user's own.

    :param engine: The profile database.
    :return: Their names, each once, by name whatever the case, without any a change would refuse.
    """
    with engine.connect() as connection:
        names = {
            name
            for column in (Tag.name, AppliedTag.name)
            for name in connection.scalars(select(column))
            if name is not None and name.strip() and name_problem(name, "tag") is None
        }
    return sorted(names, key=lambda name: (name.casefold(), name))


def tags_of(engine: Engine, appid: int) -> AppTags:
    """
    Tell what the user said of an app's tags, as its store page was last read.

    :param engine: The profile database.
    :param appid: The app.
    :return: The tags.
    """
    page = select(LoadedAnswer.key).where(
        LoadedAnswer.kind == str(Kind.APPLIED_TAGS), LoadedAnswer.key == str(appid)
    )
    said = (
        select(AppliedTag.tagid, AppliedTag.name, AppliedTag.vote)
        .where(AppliedTag.appid == appid, AppliedTag.name.is_not(None))
        .order_by(AppliedTag.name)
    )
    own = (
        select(Tag.tagid, Tag.name)
        .join(AppTag, AppTag.tagid == Tag.tagid)
        .where(AppTag.appid == appid, Tag.name.is_not(None))
        .order_by(AppTag.weight.desc(), Tag.name)
    )
    with engine.connect() as connection:
        read = connection.scalar(page) is not None
        votes = connection.execute(said).all()
        tags = connection.execute(own).all()
    applied, reported = (
        [FoundTag(row.tagid, row.name) for row in votes if row.vote == vote] for vote in TagVote
    )
    wrong = {tag.tagid for tag in reported}
    return AppTags(read, applied, reported, [row.name for row in tags if row.tagid not in wrong])
