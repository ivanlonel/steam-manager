"""Migrate the tables holding the user's own data with Alembic: they are never dropped."""

from typing import TYPE_CHECKING, Final

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory

if TYPE_CHECKING:
    from collections.abc import Set as AbstractSet

    from sqlalchemy import Connection, Engine

__all__ = ["MIGRATIONS", "DatabaseVersionError", "upgrade_user_tables"]

MIGRATIONS: Final = "steam_manager.db:migrations"
"""Where the migrations are, as a package resource Alembic finds wherever the package is."""


class DatabaseVersionError(RuntimeError):
    """A newer release migrated the user's tables, to a revision this release doesn't know."""

    def __init__(self, revision: str) -> None:
        """
        Name the revision.

        :param revision: The revision the database records.
        """
        super().__init__(
            f"the database was migrated by a newer release (revision {revision}); "
            "upgrade steam-manager to open it"
        )
        self.revision: str = revision
        """The revision the database records."""


def _current(connection: Connection, known: AbstractSet[str]) -> str | None:
    """
    Read the revision the user's tables are at.

    :param connection: The profile database.
    :param known: Every revision this release has.
    :return: The revision, or ``None`` when no release migrated them yet.
    :raise DatabaseVersionError: When it isn't one this release has.
    """
    current = MigrationContext.configure(connection).get_current_revision()
    if current is not None and current not in known:
        raise DatabaseVersionError(current)
    return current


def upgrade_user_tables(engine: Engine) -> bool:
    """
    Migrate the tables holding the user's own data to this release's revision.

    A database already there is only read, so opening it never waits for a sync's load.
    Otherwise the check, made again, and the migrations are one transaction under the write
    lock, so two processes opening at once take turns, and one interrupted changes nothing.

    :param engine: The profile database.
    :return: ``True`` when it migrated, ``False`` when the tables were already current.
    :raise DatabaseVersionError: When a newer release migrated them; nothing is changed then.
    """
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    script = ScriptDirectory.from_config(config)
    head = script.get_current_head()
    known = {revision.revision for revision in script.walk_revisions()}
    with engine.connect() as connection:
        if _current(connection, known) == head:
            return False
        # The write lock, then the check again: another process may have migrated since.
        # pysqlite begins nothing before a SELECT or DDL.
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        try:
            migrated = _current(connection, known) != head
            if migrated:
                # env.py runs on this connection: Alembic leaves the transaction to its owner.
                config.attributes["connection"] = connection
                command.upgrade(config, "head")
            connection.commit()
        finally:
            connection.rollback()
    return migrated
