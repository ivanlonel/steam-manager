"""What the tracking statuses and the custom lists share: names, unknown apps and writing."""

import itertools
from contextlib import contextmanager
from typing import TYPE_CHECKING, Final

from sqlalchemy import select

from steam_manager.db.schema.apps import App

if TYPE_CHECKING:
    from collections.abc import Generator, Iterable

    from sqlalchemy import Connection, Engine

__all__ = ["clean_name", "unknown_apps", "writing"]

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
