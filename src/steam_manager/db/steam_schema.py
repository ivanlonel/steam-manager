"""Drop and recreate the Steam tables when this release declares them differently."""

from hashlib import sha256
from typing import TYPE_CHECKING, Final

from sqlalchemy import Column, MetaData, Table, Text, delete, insert, inspect, select
from sqlalchemy.dialects import sqlite
from sqlalchemy.schema import CreateIndex, CreateTable, DropTable

from steam_manager.db.schema import SteamBase

if TYPE_CHECKING:
    from sqlalchemy import Connection, Engine

__all__ = ["STEAM_SCHEMA", "ensure_steam_schema", "fingerprint"]

STEAM_SCHEMA: Final = Table(
    "steam_schema",
    MetaData(),
    Column("name", Text, primary_key=True),
    Column("fingerprint", Text, nullable=False),
    sqlite_strict=True,
    sqlite_with_rowid=False,
)
"""The Steam tables a file holds, each with the fingerprint of the schema that built it."""


def fingerprint(metadata: MetaData = SteamBase.metadata) -> str:
    """
    Hash the DDL of a set of tables: any change to a table, a column or an index changes it.

    A SQLAlchemy release that words its DDL differently changes it too, which costs one
    rebuild and nothing else.

    :param metadata: The tables, by default every Steam table.
    :return: The SHA-256 of their ``CREATE TABLE`` and ``CREATE INDEX`` statements, in hex.
    """
    dialect = sqlite.dialect()
    tables = metadata.tables.values()
    statements = [str(CreateTable(table).compile(dialect=dialect)) for table in tables]
    statements += [
        str(CreateIndex(index).compile(dialect=dialect))
        for table in tables
        for index in table.indexes
    ]
    return sha256("\n".join(sorted(statements)).encode()).hexdigest()


def _recorded(connection: Connection) -> dict[str, str]:
    """
    Read which Steam tables a file holds.

    :param connection: The profile database.
    :return: Each table's fingerprint, by name; empty for a file no release opened.
    """
    if not inspect(connection).has_table(STEAM_SCHEMA.name):
        return {}
    rows = connection.execute(select(STEAM_SCHEMA.c.name, STEAM_SCHEMA.c.fingerprint))
    return {row.name: row.fingerprint for row in rows}


def ensure_steam_schema(engine: Engine) -> bool:
    """
    Make the Steam tables match this release, dropping and recreating them when they don't.

    Only the tables this release declares, and the ones the file records as Steam's, are
    dropped: a table holding the user's own data never is. Steam tables are never migrated;
    the caller fills the new, empty ones with a rebuild. Current tables are only read, so opening
    the file never waits for a sync's load. The check, the drop and the create are one
    transaction under the write lock, so two processes opening at once take turns, and one
    interrupted leaves the old tables as they were.

    :param engine: The profile database.
    :return: ``True`` when the tables were created and are empty, ``False`` when they were
        already current.
    :raise RuntimeError: When SQLite kept foreign keys on, so that dropping a table could
        cascade into the user's own; nothing is dropped then.
    """
    current = fingerprint()
    with engine.connect() as connection:
        if set(_recorded(connection).values()) == {current}:
            return False
        # Off so the tables drop in any order, and above all because with foreign keys on,
        # dropping app deletes its rows first, cascading into the user's ON DELETE CASCADE.
        # SQLite heeds it only outside a transaction, so it comes before BEGIN.
        connection.exec_driver_sql("PRAGMA foreign_keys = OFF")
        try:
            if connection.exec_driver_sql("PRAGMA foreign_keys").scalar():
                message = "foreign keys are still on: dropping the Steam tables could cascade"
                raise RuntimeError(message)
            # The write lock, then the check again: another process may have recreated them since.
            # pysqlite begins nothing before a SELECT or DDL.
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            recorded = _recorded(connection)
            recreated = set(recorded.values()) != {current}
            if recreated:
                for name in sorted(SteamBase.metadata.tables.keys() | recorded.keys()):
                    connection.execute(DropTable(Table(name, MetaData()), if_exists=True))
                SteamBase.metadata.create_all(connection)
                STEAM_SCHEMA.create(connection, checkfirst=True)
                connection.execute(delete(STEAM_SCHEMA))
                connection.execute(
                    insert(STEAM_SCHEMA),
                    [{"name": name, "fingerprint": current} for name in SteamBase.metadata.tables],
                )
            connection.commit()
        finally:
            connection.rollback()
            connection.exec_driver_sql("PRAGMA foreign_keys = ON")
            connection.commit()
    return recreated
