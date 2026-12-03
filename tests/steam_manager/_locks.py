"""Hold a SQLite file's write lock, as another process writing to it does."""

import sqlite3
import threading
from contextlib import closing, contextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path


@contextmanager
def write_locked(path: Path, *, seconds: float | None = None) -> Generator[None]:
    """
    Hold a file's write lock while the block runs, or for its first *seconds*.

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
            release.join()
