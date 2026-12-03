"""Tests for opening the profile database."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from sqlalchemy import exc, text

from steam_manager.db.engine import is_busy, open_database
from tests.steam_manager._locks import write_locked


def test_an_old_sqlite_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The reports need SQLite 3.44; an older one is named, not left to fail on a statement."""
    monkeypatch.setattr(sqlite3, "sqlite_version_info", (3, 40, 1))
    monkeypatch.setattr(sqlite3, "sqlite_version", "3.40.1")

    with pytest.raises(RuntimeError, match=r"SQLite 3\.40\.1 .* 3\.44"):
        open_database(tmp_path / "steam.sqlite")


def test_the_database_runs_in_wal_mode(tmp_path: Path) -> None:
    """WAL lets the web interface read while a sync writes."""
    engine = open_database(tmp_path / "steam.sqlite")

    with engine.connect() as first, engine.connect() as second:
        first.execute(text("SELECT 1"))
        mode = second.execute(text("PRAGMA journal_mode")).scalar_one()
    engine.dispose()

    assert mode == "wal"


def test_open_database_checks_wal(caplog: pytest.LogCaptureFixture) -> None:
    """A file that keeps another journal mode, as on a network share, is used with a warning."""
    engine = open_database(Path(":memory:"))

    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
    engine.dispose()

    assert "journal mode is memory, not WAL" in caplog.text


def test_the_journal_mode_is_warned_about_once(caplog: pytest.LogCaptureFixture) -> None:
    """A sync opens many connections: only opening the file warns, not each of them."""
    engine = open_database(Path(":memory:"))

    def connect() -> None:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))

    connect()
    with ThreadPoolExecutor(1) as pool:  # in memory, each thread has a connection of its own
        pool.submit(connect).result()
    engine.dispose()

    assert caplog.text.count("not WAL") == 1


def test_a_database_another_process_holds_is_waited_for(tmp_path: Path) -> None:
    """Switching a new file to WAL waits for another process instead of failing at once."""
    path = tmp_path / "steam.sqlite"

    with write_locked(path, seconds=0.3):
        engine = open_database(path)

    with engine.connect() as connection:
        assert connection.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"
    engine.dispose()


def test_a_database_held_for_long_fails_as_busy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The wait ends: a file another process never lets go of is an error that says so."""
    path = tmp_path / "steam.sqlite"
    monkeypatch.setattr("steam_manager.db.engine.WAL_WAIT", 0.1)

    with write_locked(path), pytest.raises(exc.OperationalError) as caught:
        open_database(path)

    assert is_busy(caught.value)


def test_only_a_lock_is_busy(tmp_path: Path) -> None:
    """A statement SQLite can't run is no lock: waiting and trying again wouldn't help."""
    engine = open_database(tmp_path / "steam.sqlite")

    with engine.connect() as connection, pytest.raises(exc.OperationalError) as caught:
        connection.execute(text("SELECT 1 FROM missing"))
    engine.dispose()

    assert not is_busy(caught.value)


def test_foreign_keys_are_enforced(tmp_path: Path) -> None:
    """A row pointing at a missing parent is refused."""
    engine = open_database(tmp_path / "steam.sqlite")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE parent (id INTEGER PRIMARY KEY) STRICT"))
        connection.execute(
            text("CREATE TABLE child (parent INTEGER REFERENCES parent (id)) STRICT")
        )

    with pytest.raises(exc.IntegrityError), engine.begin() as connection:
        connection.execute(text("INSERT INTO child VALUES (620)"))
    engine.dispose()


def test_each_connection_gets_the_pragmas(tmp_path: Path) -> None:
    """Foreign keys are a per-connection setting in SQLite: every connection turns them on."""
    engine = open_database(tmp_path / "steam.sqlite")

    with engine.connect() as first, engine.connect() as second:
        values = [
            connection.execute(text("PRAGMA foreign_keys")).scalar_one()
            for connection in (first, second)
        ]
    engine.dispose()

    assert values == [1, 1]
