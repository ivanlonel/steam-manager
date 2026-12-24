"""Hold a SQLite file's write lock, or race for it, as other processes writing to it do."""

import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager, suppress
from threading import Barrier, BrokenBarrierError
from typing import TYPE_CHECKING

from sqlalchemy import Engine, event

from steam_manager.db.engine import open_database

if TYPE_CHECKING:
    from collections.abc import Callable, Generator
    from pathlib import Path


@contextmanager
def write_locked(path: Path, *, seconds: float | None = None) -> Generator[None]:
    """
    Hold a file's write lock while the block runs, or for its first *seconds* at most.

    :param path: The file, created empty when missing.
    :param seconds: How long to hold it; the whole block when ``None``.
    :yield: Nothing: the lock is held.
    """
    with closing(sqlite3.connect(path, isolation_level=None, check_same_thread=False)) as held:
        held.execute("BEGIN IMMEDIATE")
        if seconds is None:
            yield
            return
        release = threading.Timer(seconds, held.rollback)
        release.start()
        try:
            yield
        finally:
            release.cancel()
            release.join()


def impatient(engine: Engine) -> None:
    """
    Make a database's connections wait a tenth of a second for the write lock, then fail.

    :param engine: The database, whose idle connections are closed.
    """
    event.listen(
        engine, "connect", lambda connection, _: connection.execute("PRAGMA busy_timeout = 100")
    )
    engine.dispose()


def race(path: Path, upgrade: Callable[[Engine], bool], contested: str) -> list[bool]:
    """
    Upgrade a database in two threads at once, as two processes opening it together do.

    Both have found it old when they go for the write lock. The first to hold it lingers at the
    contested statement, so the other waits for its turn and must check again.

    :param path: The database file.
    :param upgrade: Upgrades a database, telling whether it changed anything.
    :param contested: How the statement the first lingers at starts, such as ``DROP TABLE``.
    :return: What each upgrade returned, sorted.
    """
    starting = Barrier(2, timeout=10)
    lingering = Barrier(2, timeout=0.5)

    def meet(*arguments: object) -> None:
        statement = str(arguments[2]).lstrip()
        if statement.startswith("BEGIN IMMEDIATE"):
            starting.wait()
        elif statement.startswith(contested):
            with suppress(BrokenBarrierError):
                lingering.wait()

    def run(_: int) -> bool:
        engine = open_database(path)
        try:
            return upgrade(engine)
        finally:
            engine.dispose()

    event.listen(Engine, "before_cursor_execute", meet)
    try:
        with ThreadPoolExecutor(2) as pool:
            return sorted(pool.map(run, range(2)))
    finally:
        event.remove(Engine, "before_cursor_execute", meet)
