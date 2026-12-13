"""Fixtures for the user's own organization: a profile database as an open leaves it."""

import sqlite3
from typing import TYPE_CHECKING, Final, cast

import pytest
from sqlalchemy import create_engine, event

from tests.steam_manager._database import first_opened

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

    from sqlalchemy import Engine
    from sqlalchemy.engine.interfaces import DBAPIConnection
    from sqlalchemy.pool import ConnectionPoolEntry

VARIABLES: Final = 999
"""The bound parameters a statement may hold on the narrow engine: far fewer than SQLite's."""


@pytest.fixture(name="engine")
def engine_fixture(tmp_path: Path) -> Iterator[Engine]:
    """
    Open a profile database with the user's tables and the five default statuses.

    :param tmp_path: Where the file goes.
    :yield: Its engine, disposed of afterwards.
    """
    with first_opened(tmp_path / "steam.sqlite") as engine:
        yield engine


def _narrow(connection: DBAPIConnection, _record: ConnectionPoolEntry) -> None:
    """
    Let a new connection bind at most :data:`VARIABLES` parameters per statement.

    :param connection: The SQLite connection.
    :param _record: Its pool entry, unused.
    """
    cast("sqlite3.Connection", connection).setlimit(
        sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, VARIABLES
    )


@pytest.fixture(name="narrow_engine")
def narrow_engine_fixture(engine: Engine) -> Iterator[Engine]:
    """
    Open the same database again, each statement binding at most :data:`VARIABLES` parameters.

    :param engine: The database, opened first.
    :yield: The second engine, disposed of afterwards.
    """
    narrow = create_engine(engine.url)
    event.listen(narrow, "connect", _narrow)
    try:
        yield narrow
    finally:
        narrow.dispose()
