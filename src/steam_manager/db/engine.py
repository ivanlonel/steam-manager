"""Open the profile database, with the settings every connection to it needs."""

import logging
import sqlite3
from typing import TYPE_CHECKING, Final

from sqlalchemy import URL, Engine, create_engine, event

if TYPE_CHECKING:
    from pathlib import Path

    from sqlalchemy.engine.interfaces import DBAPIConnection
    from sqlalchemy.pool import ConnectionPoolEntry

MINIMUM_SQLITE: Final = (3, 44)
"""The oldest SQLite the database works with: the reports order rows inside aggregates."""

_LOGGER: Final = logging.getLogger(__name__)


def _configure(connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
    """
    Set up a new connection: foreign keys enforced, and write-ahead logging.

    SQLite enforces foreign keys per connection, and only when asked to. WAL lets the web
    interface read while a sync writes; a file that keeps another journal mode, as on some network
    shares, is used with a warning.

    :param connection: The SQLite connection.
    :param _record: Its pool entry, unused.
    """
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys = ON")
    # pysqlite's execute returns the cursor; the DB-API types it as anything.
    (mode,) = cursor.execute("PRAGMA journal_mode = WAL").fetchone()
    cursor.close()
    if mode != "wal":
        _LOGGER.warning(
            "the database's journal mode is %s, not WAL: a sync and the web interface can block"
            " each other",
            mode,
        )


def open_database(path: Path) -> Engine:
    """
    Open a profile's database, creating the file when missing.

    :param path: The database file. Its folder must exist.
    :return: An engine whose every connection enforces foreign keys and uses WAL.
    :raise RuntimeError: When Python's SQLite is older than :data:`MINIMUM_SQLITE`.
    """
    if sqlite3.sqlite_version_info < MINIMUM_SQLITE:
        needed = ".".join(map(str, MINIMUM_SQLITE))
        message = f"SQLite {sqlite3.sqlite_version} is too old: steam-manager needs {needed}"
        raise RuntimeError(message)
    engine = create_engine(URL.create("sqlite", database=str(path)))
    event.listen(engine, "connect", _configure)
    return engine
