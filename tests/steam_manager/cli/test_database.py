"""Tests for the commands about a profile's files: rebuild, status and db."""

import sqlite3
from contextlib import closing
from datetime import timedelta
from typing import TYPE_CHECKING

from steam_manager.actions.summaries import HEALTHY
from steam_manager.answers import Kind
from steam_manager.archive import Archive
from steam_manager.profiles import ARCHIVE_FILE, DATABASE_FILE, open_profile
from tests.steam_manager._accounts import GABEN, NOW, add_profile
from tests.steam_manager.loader._archive import put, recorded

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from tests.steam_manager.cli.conftest import Run


def test_db_path_prints_the_file_without_opening_it(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The path is printed, and no database is created to print it."""
    folder = add_profile(home)

    assert run("db", "path") == 0

    assert capsys.readouterr().out.strip() == str(folder / DATABASE_FILE)
    assert not (folder / DATABASE_FILE).exists()


def test_db_check_passes_a_healthy_database(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A database as opening leaves it passes both checks."""
    folder = add_profile(home)
    with open_profile(folder):
        pass

    assert run("db", "check") == 0
    assert capsys.readouterr().out.splitlines()[-1].endswith("ok")


def test_db_check_names_a_broken_reference(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A row pointing at a row that doesn't exist fails the check, naming its table."""
    folder = add_profile(home)
    with open_profile(folder):
        pass
    with closing(sqlite3.connect(folder / DATABASE_FILE)) as connection:
        connection.execute("INSERT INTO app_tag (appid, tagid) VALUES (620, 9)")
        connection.commit()

    assert run("db", "check") == 1
    # The row points at an app and a tag, neither there: two broken references.
    assert "foreign_key_check: broken in app_tag (2)" in capsys.readouterr().out


def test_db_check_needs_a_database(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Checking a profile that has no database yet says so, and creates none."""
    folder = add_profile(home)

    assert run("db", "check") == 1
    assert "no database" in capsys.readouterr().err
    assert not (folder / DATABASE_FILE).exists()


def test_check_on_a_file_that_isnt_sqlite_fails_cleanly(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A database file that isn't SQLite, such as one overwritten by hand, is an error line."""
    path = add_profile(home) / DATABASE_FILE
    path.write_bytes(b"not a database\n" * 20)

    assert run("db", "check") == 1

    error = capsys.readouterr().err
    assert error == f"error: can't read {path} as a SQLite database: file is not a database\n"


def test_rebuild_shows_the_opening_as_a_part(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rebuild, which loads the whole archive, shows that as a part, opening."""
    add_profile(home)

    assert run("rebuild") == 0

    assert capsys.readouterr().err.splitlines() == ["opening: done"]


def test_rebuild_loads_the_archive_again_and_summarizes(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A rebuild loads the whole archive again and says what it found."""
    folder = add_profile(home)
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", recorded("store_item/620-BR.json"))

    assert run("rebuild") == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0].startswith("Loaded ")
    assert lines[0] != "Loaded 0 rows into 0 tables."
    assert lines[-1] == HEALTHY


def test_status_counts_and_ages_each_kind(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Each kind and country shows its answers, the newest, and how many a sync would fetch."""
    folder = add_profile(home)
    with Archive(folder / ARCHIVE_FILE) as archive:
        put(archive, Kind.STORE_ITEM, "620", "BR", "{}", at=NOW - timedelta(days=2))
        put(archive, Kind.STORE_ITEM, "570", "BR", "{}", at=NOW - timedelta(hours=1))
        put(archive, Kind.STORE_ITEM_LIGHT, "10", "BR", "{}", at=NOW - timedelta(days=30))
        put(archive, Kind.LIBRARY_COLLECTIONS, str(GABEN), "", "{}", at=NOW - timedelta(days=9))

    assert run("status") == 0

    rows = [line.split() for line in capsys.readouterr().out.splitlines()]
    assert rows[0] == ["kind", "country", "archived", "newest", "stale"]
    assert rows[1:] == [
        ["library_collections", "-", "1", "2026-11-19", "12:00", "UTC", "-"],
        ["store_item", "BR", "2", "2026-11-28", "11:00", "UTC", "1"],
        ["store_item_light", "BR", "1", "2026-10-29", "12:00", "UTC", "-"],
    ]
    assert not (folder / DATABASE_FILE).exists()


def test_status_without_answers_says_how_to_get_them(
    run: Run, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A profile that never synced is told to, and gets no archive for asking."""
    folder = add_profile(home)

    assert run("status") == 0
    assert "steam-manager sync" in capsys.readouterr().out
    assert not (folder / ARCHIVE_FILE).exists()
