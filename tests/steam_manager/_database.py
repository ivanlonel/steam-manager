"""Open a profile database as tests need it, apart from a whole profile, or make a whole one."""

from contextlib import contextmanager
from typing import TYPE_CHECKING

from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.db.engine import open_database
from steam_manager.db.steam_schema import ensure_steam_schema
from steam_manager.db.user_schema import upgrade_user_tables
from steam_manager.profiles import ARCHIVE_FILE, Settings, create_profile, open_profile
from tests.steam_manager.loader._archive import put, recorded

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


def portal_profile(home: Path, steamid: int) -> Path:
    """
    Create a profile whose archive holds Portal 2's store item, and open it once to load it.

    :param home: The data folder.
    :param steamid: The profile's SteamID64.
    :return: The profile's folder.
    """
    folder = create_profile(home, Settings(steamid=steamid, home_country="BR"))
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))
    with open_profile(folder):
        pass
    return folder
