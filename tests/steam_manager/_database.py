"""Open a profile database as tests need it, apart from a whole profile."""

from contextlib import contextmanager
from typing import TYPE_CHECKING

from steam_manager.db.engine import open_database
from steam_manager.db.steam_schema import ensure_steam_schema
from steam_manager.db.user_schema import upgrade_user_tables

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from sqlalchemy import Engine


@contextmanager
def first_opened(path: Path) -> Generator[Engine]:
    """
    Open a profile database as a first open leaves it: empty Steam tables, the user's own.

    :param path: The file, created when missing.
    :yield: Its engine, disposed of afterwards.
    """
    engine = open_database(path)
    try:
        upgrade_user_tables(engine)
        ensure_steam_schema(engine)
        yield engine
    finally:
        engine.dispose()
