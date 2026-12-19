"""
Tests for migrating the tables holding the user's own data.

Alembic's two scripts, ``db/migrations/env.py`` and the baseline revision, have no test module
of their own: Alembic runs them, and these tests run them through :func:`upgrade_user_tables`.
"""

from typing import TYPE_CHECKING, Final

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Engine, delete, event, exc, insert, select, text, update

from steam_manager.db.engine import open_database
from steam_manager.db.user_schema import MIGRATIONS, DatabaseVersionError, upgrade_user_tables
from steam_manager.db.user_tables import (
    CustomList,
    CustomListApp,
    SteamWrite,
    TrackedApp,
    TrackingStatus,
    UserBase,
)
from tests.steam_manager._locks import race, write_locked

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy import Connection

USER_TABLES: Final = {
    "tracking_status": 1,
    "tracked_app": 1,
    "custom_list": 1,
    "custom_list_app": 1,
    "steam_write": 0,
    "cloud_export": 1,
    "cloud_export_app": 1,
    "cloud_export_name": 1,
}
"""Every table holding the user's own data, and 1 for each stored in its key, WITHOUT ROWID."""


@pytest.fixture(name="engine")
def engine_fixture(tmp_path: Path) -> Iterator[Engine]:
    """
    Open an empty profile database.

    :param tmp_path: Where the file goes.
    :yield: Its engine, disposed of afterwards.
    """
    database = open_database(tmp_path / "steam.sqlite")
    yield database
    database.dispose()


def _statuses(engine: Engine) -> list[tuple[str, int]]:
    """
    Read the tracking statuses.

    :param engine: The database.
    :return: Each status and its position, in order.
    """
    query = select(TrackingStatus.name, TrackingStatus.position).order_by(TrackingStatus.position)
    with engine.connect() as connection:
        return [(row.name, row.position) for row in connection.execute(query)]


def _track(connection: Connection, appid: int, status: str) -> None:
    """
    Give an app a tracking status.

    :param connection: The database.
    :param appid: The app.
    :param status: The status.
    """
    row = {"appid": appid, "tracking_status": status, "tracking_status_changed": "2026-12-08"}
    connection.execute(insert(TrackedApp), [row])


def test_a_new_database_gets_the_user_tables_and_the_default_statuses(engine: Engine) -> None:
    """A new database gets the user's tables, and the five statuses a profile starts with."""
    assert upgrade_user_tables(engine) is True

    assert _statuses(engine) == [
        ("backlog", 1),
        ("playing", 2),
        ("played", 3),
        ("dropped", 4),
        ("on-hold", 5),
    ]


def test_the_migrations_build_the_declared_tables(engine: Engine) -> None:
    """The migrations build exactly the declared tables, STRICT, and only the log with a rowid."""
    upgrade_user_tables(engine)

    with engine.connect() as connection:
        differences = compare_metadata(MigrationContext.configure(connection), UserBase.metadata)
        listed = {
            row.name: (row.strict, row.wr)
            for row in connection.exec_driver_sql("PRAGMA table_list")
        }

    assert differences == []
    assert {name: listed[name] for name in USER_TABLES} == {
        name: (1, keyed) for name, keyed in USER_TABLES.items()
    }


def test_upgrade_creates_steam_write(engine: Engine) -> None:
    """A database of milestone 3 gains the write log, and keeps its tracked apps."""
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        config.attributes["connection"] = connection
        command.upgrade(config, "0001")
        _track(connection, 620, "playing")
        connection.commit()

    assert upgrade_user_tables(engine) is True

    with engine.connect() as connection:
        assert connection.scalar(select(TrackedApp.tracking_status)) == "playing"
        assert connection.scalars(select(SteamWrite.writeid)).all() == []


def test_upgrade_adds_the_logs_category(engine: Engine) -> None:
    """A log part 2 wrote gains the category, and keeps its rows with their ranks."""
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        config.attributes["connection"] = connection
        command.upgrade(config, "0003")
        connection.execute(
            text(
                "INSERT INTO steam_write (written_at, action, appid, outcome, rank) "
                "VALUES ('2026-12-16 20:11:00', 'wishlist rank', 620, 'done', 4)"
            )
        )
        connection.commit()

    assert upgrade_user_tables(engine) is True

    with engine.connect() as connection:
        kept = connection.execute(select(SteamWrite)).one()
    assert (kept.appid, kept.rank, kept.category) == (620, 4, None)


def test_upgrade_adds_the_logs_tag(engine: Engine) -> None:
    """A log part 3 wrote gains the tag, and keeps its rows."""
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        config.attributes["connection"] = connection
        command.upgrade(config, "0004")
        connection.execute(
            text(
                "INSERT INTO steam_write (written_at, action, appid, outcome, category) "
                "VALUES ('2026-12-17 20:11:00', 'category add', 620, 'done', 'Co-op')"
            )
        )
        connection.commit()

    assert upgrade_user_tables(engine) is True

    with engine.connect() as connection:
        kept = connection.execute(select(SteamWrite)).one()
    assert (kept.appid, kept.category, kept.tag) == (620, "Co-op", None)


def test_upgrade_adds_the_logs_rank(engine: Engine) -> None:
    """A log part 1 wrote gains the rank, and keeps its rows, though a view names no table."""
    config = Config()
    config.set_main_option("script_location", MIGRATIONS)
    row = {
        "written_at": "2026-12-15 20:11:00",
        "action": "wishlist remove",
        "appid": 620,
        "outcome": "done",
        "before": '{"priority":3}',
    }
    with engine.connect() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        config.attributes["connection"] = connection
        command.upgrade(config, "0002")
        connection.exec_driver_sql("CREATE VIEW mine AS SELECT * FROM no_such_table")
        connection.execute(
            text(
                "INSERT INTO steam_write (written_at, action, appid, outcome, before) "
                "VALUES (:written_at, :action, :appid, :outcome, :before)"
            ),
            row,
        )
        connection.commit()

    assert upgrade_user_tables(engine) is True

    with engine.connect() as connection:
        kept = connection.execute(select(SteamWrite)).one()
    assert (kept.appid, kept.before, kept.rank) == (620, '{"priority":3}', None)


def test_a_current_database_is_left_alone(engine: Engine) -> None:
    """Opening a database already migrated only reads it, so it never takes the write lock."""
    upgrade_user_tables(engine)
    statements: list[str] = []

    def record(*arguments: object) -> None:
        statements.append(str(arguments[2]).lstrip().upper())

    event.listen(engine, "before_cursor_execute", record)
    try:
        migrated = upgrade_user_tables(engine)
    finally:
        event.remove(engine, "before_cursor_execute", record)

    assert migrated is False
    assert statements
    assert all(statement.startswith(("SELECT", "PRAGMA")) for statement in statements)


def test_a_current_database_opens_while_another_process_writes(tmp_path: Path) -> None:
    """Opening a database that needs no migration never waits for a sync's load."""
    path = tmp_path / "steam.sqlite"
    engine = open_database(path)
    upgrade_user_tables(engine)
    engine.dispose()

    with write_locked(path):
        engine = open_database(path)
        migrated = upgrade_user_tables(engine)
        engine.dispose()

    assert not migrated


def test_two_threads_upgrading_migrate_once(tmp_path: Path) -> None:
    """Two opens of a database not yet migrated take turns: the second finds it done."""
    path = tmp_path / "steam.sqlite"
    open_database(path).dispose()

    assert race(path, upgrade_user_tables, "CREATE TABLE") == [False, True]


def test_a_database_from_a_newer_release_is_refused(engine: Engine) -> None:
    """A revision this release doesn't know is an error, and the database is left as it was."""
    upgrade_user_tables(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = '9999'")
        _track(connection, 620, "playing")

    with pytest.raises(DatabaseVersionError, match="9999"):
        upgrade_user_tables(engine)

    with engine.connect() as connection:
        assert connection.scalar(select(TrackedApp.tracking_status)) == "playing"
        version = connection.exec_driver_sql("SELECT version_num FROM alembic_version").scalar()
        assert version == "9999"


def test_renaming_a_status_renames_it_on_its_apps(engine: Engine) -> None:
    """A status renamed is renamed on every app that has it."""
    upgrade_user_tables(engine)
    with engine.begin() as connection:
        _track(connection, 620, "playing")
        rename = update(TrackingStatus).where(TrackingStatus.name == "playing")
        connection.execute(rename.values(name="in progress"))

    with engine.connect() as connection:
        assert connection.scalar(select(TrackedApp.tracking_status)) == "in progress"


def test_a_status_an_app_holds_cant_be_deleted(engine: Engine) -> None:
    """Deleting a status that an app has fails, so no app is left with a status that's gone."""
    upgrade_user_tables(engine)
    with engine.begin() as connection:
        _track(connection, 620, "playing")

    with pytest.raises(exc.IntegrityError), engine.begin() as connection:
        connection.execute(delete(TrackingStatus).where(TrackingStatus.name == "playing"))


def test_deleting_a_list_deletes_its_memberships(engine: Engine) -> None:
    """A custom list deleted takes its apps out of it."""
    upgrade_user_tables(engine)
    with engine.begin() as connection:
        connection.execute(insert(CustomList), [{"name": "Co-op"}])
        connection.execute(insert(CustomListApp), [{"custom_list": "Co-op", "appid": 620}])
        connection.execute(delete(CustomList))

    with engine.connect() as connection:
        assert connection.scalars(select(CustomListApp.appid)).all() == []
