"""What the tracking statuses and the custom lists share: names, unknown apps and writing."""

import itertools
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from sqlalchemy import func, select, update

from steam_manager.db.schema.apps import App

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable

    from sqlalchemy import Connection, Engine
    from sqlalchemy.orm import InstrumentedAttribute

    from steam_manager.db.user_tables import UserBase

__all__ = ["Naming", "clean_name", "unknown_apps", "writing"]

_BATCH: Final = 500


def clean_name(text: str, what: str) -> str:
    """
    Read the name of a tracking status or a custom list as the user typed it.

    :param text: The name typed.
    :param what: What it names, for the error, such as ``custom list``.
    :return: The name without the spaces around it.
    :raise ValueError: When nothing is left.
    """
    name = text.strip()
    if not name:
        message = f"a {what} needs a name"
        raise ValueError(message)
    return name


def unknown_apps(engine: Engine, appids: Iterable[int]) -> list[int]:
    """
    Find the apps no sync has fetched yet, which the next sync will.

    :param engine: The profile database.
    :param appids: The apps.
    :return: Those without a row in the database, each once, in order.
    """
    wanted = sorted(set(appids))
    known: set[int] = set()
    with engine.connect() as connection:
        for chunk in itertools.batched(wanted, _BATCH, strict=False):
            known.update(connection.scalars(select(App.appid).where(App.appid.in_(chunk))))
    return [appid for appid in wanted if appid not in known]


@contextmanager
def writing(engine: Engine) -> Generator[Connection]:
    """
    Change the profile database in one transaction that holds the write lock from its start.

    Taken before any read, the lock waits for another program's write instead of failing: a
    transaction that has read first can't take it once another holds it.

    :param engine: The profile database.
    :yield: The connection, inside the transaction; it commits when the block ends.
    """
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            yield connection
            connection.commit()
        finally:
            connection.rollback()


# One field per part of a message or a query; each kind of name sets them all.
@dataclass(frozen=True, slots=True)
class Naming:  # pylint: disable=too-many-instance-attributes
    """How the user names one kind of thing, such as the tracking statuses, and the errors."""

    table: type[UserBase]
    """The table holding them."""
    column: InstrumentedAttribute[str]
    """Its column holding each one's name, its key."""
    order: InstrumentedAttribute[Any]
    """What orders them."""
    error: type[ValueError]
    """The error a wrong name raises."""
    kind: str
    """What one is, for a name left empty, such as ``tracking status``."""
    short: str
    """What one is called in the other errors, such as ``status``."""
    plural: str
    """And several, such as ``statuses``."""
    none_yet: str
    """The error when there are none to choose from."""

    def clean(self, text: str) -> str:
        """
        Read a name as the user typed it.

        :param text: The name typed.
        :return: The name without the spaces around it.
        """
        return clean_name(text, self.kind)

    def names(self, connection: Connection) -> list[str]:
        """
        Read every name.

        :param connection: The profile database.
        :return: The names, in order.
        """
        return list(connection.scalars(select(self.column).order_by(self.order)))

    def known(self, connection: Connection, name: str) -> str:
        """
        Check that a name exists.

        :param connection: The profile database.
        :param name: The name, as typed.
        :return: The name.
        :raise ValueError: When it doesn't, as :attr:`error`, naming the ones there are.
        """
        names = self.names(connection)
        if name in names:
            return name
        if not names:
            raise self.error(self.none_yet)
        message = f'no {self.short} "{name}"; the {self.plural} are: {", ".join(names)}'
        raise self.error(message)

    def free(self, connection: Connection, name: str) -> None:
        """
        Check that no one has a name yet.

        :param connection: The profile database.
        :param name: The name.
        :raise ValueError: When one has, as :attr:`error`.
        """
        if name in self.names(connection):
            message = f'there is already a {self.short} "{name}"'
            raise self.error(message)

    def counted(
        self, engine: Engine, members: InstrumentedAttribute[str]
    ) -> list[tuple[str, int]]:
        """
        List every name with how many apps each has.

        :param engine: The profile database.
        :param members: The column of the apps' table naming each app's one.
        :return: Each name and its count of apps, in order.
        """
        query = (
            select(self.column, func.count(members))
            .outerjoin(members.class_, members == self.column)
            .group_by(self.column, self.order)
            .order_by(self.order)
        )
        with engine.connect() as connection:
            return [(row[0], row[1]) for row in connection.execute(query)]

    def rename(self, engine: Engine, name: str, new: str) -> str:
        """
        Rename one, on every app that has it too: their foreign key cascades the rename.

        :param engine: The profile database.
        :param name: The name.
        :param new: The new name, as typed.
        :return: The new name, without the spaces around it.
        :raise ValueError: When the name doesn't exist, or another has the new one, as
            :attr:`error`.
        """
        new = self.clean(new)
        with writing(engine) as connection:
            self.known(connection, name)
            if new != name:
                self.free(connection, new)
            renaming = update(self.table).where(self.column == name)
            connection.execute(renaming.values({self.column.key: new}))
        return new
