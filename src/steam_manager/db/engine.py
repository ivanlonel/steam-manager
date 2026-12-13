"""Open the profile database, with the settings every connection to it needs."""

import logging
import sqlite3
import time
from typing import TYPE_CHECKING, Final

from sqlalchemy import URL, Engine, create_engine, event
from sqlalchemy.exc import OperationalError

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy import Connection
    from sqlalchemy.engine.interfaces import DBAPIConnection
    from sqlalchemy.exc import DBAPIError
    from sqlalchemy.pool import ConnectionPoolEntry

__all__ = ["BUSY", "MINIMUM_SQLITE", "WAL_WAIT", "is_busy", "open_database", "use_wal"]

MINIMUM_SQLITE: Final = (3, 44)
"""The oldest SQLite the database works with: the reports order rows inside aggregates."""
BUSY: Final = "another program is writing this profile's files: try again once it ends"
"""What the user is told when another program holds a profile's file for too long."""
WAL_WAIT: Final = 5.0
"""Seconds to wait for another process before switching a file to WAL, as for any other lock."""

_WAL_RETRY: Final = 0.05
_LOGGER: Final = logging.getLogger(__name__)


def is_busy(error: DBAPIError) -> bool:
    """
    Tell whether a statement failed because another connection holds the file.

    :param error: The failure.
    :return: Whether SQLite's primary result code is ``SQLITE_BUSY``, "database is locked".
    """
    code = getattr(error.orig, "sqlite_errorcode", sqlite3.SQLITE_OK)
    return bool(code & 0xFF == sqlite3.SQLITE_BUSY)  # the rest of an extended code is its detail


def use_wal(connection: Connection, what: str) -> None:
    """
    Switch a file to write-ahead logging, so readers never wait for a writer, or warn.

    The file remembers the mode, so once per open is enough. SQLite fails the switch at once while
    another connection holds the file, instead of waiting as it does for other locks: this
    tries again for up to :data:`WAL_WAIT`. A file that keeps another journal mode, as on some
    network shares, is used with a warning.

    :param connection: A connection to the file, outside any transaction.
    :param what: What the file is, such as ``the archive``, for the warning.
    :raise sqlalchemy.exc.OperationalError: When another process holds the file for longer than
        that.
    """
    deadline = time.monotonic() + WAL_WAIT
    mode = None
    while mode is None:
        try:
            mode = connection.exec_driver_sql("PRAGMA journal_mode = WAL").scalar_one()
        except OperationalError as error:
            if not is_busy(error) or time.monotonic() >= deadline:
                raise
            time.sleep(_WAL_RETRY)
    if mode != "wal":
        _LOGGER.warning(
            "%s's journal mode is %s, not WAL: a sync and a reader can block each other",
            what,
            mode,
        )


def _configure(connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
    """
    Enforce foreign keys on a new connection: SQLite does so per connection, only when asked to.

    :param connection: The SQLite connection.
    :param _record: Its pool entry, unused.
    """
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    cursor.close()


def open_database(path: Path) -> Engine:
    """
    Open a profile's database, creating the file when missing.

    :param path: The database file. Its folder must exist.
    :return: An engine whose every connection enforces foreign keys, the file in WAL mode.
    :raise RuntimeError: When Python's SQLite is older than :data:`MINIMUM_SQLITE`.
    :raise sqlalchemy.exc.DatabaseError: When the file isn't a SQLite database, or another
        process holds it for longer than :data:`WAL_WAIT`.
    """
    if sqlite3.sqlite_version_info < MINIMUM_SQLITE:
        needed = ".".join(map(str, MINIMUM_SQLITE))
        message = f"SQLite {sqlite3.sqlite_version} is too old: steam-manager needs {needed}"
        raise RuntimeError(message)
    engine = create_engine(URL.create("sqlite", database=str(path)))
    event.listen(engine, "connect", _configure)
    try:
        with engine.connect() as connection:
            use_wal(connection, "the database")
    except BaseException:
        engine.dispose()
        raise
    return engine
