"""Tests for building the command line and the transport it talks to Steam through."""

import asyncio
import io
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING, NoReturn

import pytest
from sqlalchemy.exc import IntegrityError, OperationalError

from steam_manager.actions.context import PROFILE_ENV
from steam_manager.archive import ARCHIVE_VERSION, Archive
from steam_manager.cli import ask_secret, connect_to_steam, main
from steam_manager.db.engine import open_database
from steam_manager.db.steam_schema import ensure_steam_schema
from steam_manager.db.user_schema import upgrade_user_tables
from steam_manager.profiles import ARCHIVE_FILE, DATABASE_FILE, SETTINGS_FILE
from steam_manager.steam import library_collections
from steam_manager.transport import Transport
from tests._fakes import MemoryStore
from tests.steam_manager._accounts import GABEN, NO_STORE, add_profile
from tests.steam_manager._locks import write_locked
from tests.steam_manager._steam_folder import keep_file
from tests.steam_manager.cli.conftest import Terminal

if TYPE_CHECKING:
    from pathlib import Path

    from steam_manager.credentials import Credentials


def test_connect_opens_the_applications_transport() -> None:
    """The real connection is a transport around the application's client, closed after."""

    async def opened() -> bool:
        async with connect_to_steam() as transport:
            return isinstance(transport, Transport)

    assert asyncio.run(opened())


def run_main(
    monkeypatch: pytest.MonkeyPatch, home: Path, *tokens: str, store: Credentials = NO_STORE
) -> int | str | None:
    r"""
    Run :func:`main` as the installed script runs it, in the data folder *home*.

    :param monkeypatch: Sets the process's arguments and environment.
    :param home: The data folder.
    :param \*tokens: The command line, without the program's name.
    :param store: The credential store, never the real one: by default, none at all.
    :return: The code it exits with.
    """
    monkeypatch.setenv("STEAM_MANAGER_HOME", str(home))
    monkeypatch.delenv(PROFILE_ENV, raising=False)
    monkeypatch.setattr("keyring.get_keyring", lambda: store)
    monkeypatch.setattr("sys.argv", ["steam-manager", *tokens])
    with pytest.raises(SystemExit) as caught:
        main()
    return caught.value.code


def test_main_reports_a_profile_it_cant_choose(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A first run is told how to add a profile, in one line and code 1, not a traceback."""
    assert run_main(monkeypatch, home, "profile", "show") == 1
    assert capsys.readouterr().err.startswith("error: no profile yet")


def test_main_reports_an_archive_from_a_newer_release(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An archive this release can't read says what to do, in one line and code 1."""
    folder = add_profile(home)
    Archive(folder / ARCHIVE_FILE).close()
    with closing(sqlite3.connect(folder / ARCHIVE_FILE)) as connection:
        connection.execute(f"PRAGMA user_version = {ARCHIVE_VERSION + 1}")

    assert run_main(monkeypatch, home, "status") == 1
    assert "Upgrade steam-manager" in capsys.readouterr().err


def test_main_reports_an_archive_that_isnt_one(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A SQLite file with other tables where the archive goes is named, in one line and code 1."""
    folder = add_profile(home)
    with closing(sqlite3.connect(folder / ARCHIVE_FILE)) as connection:
        connection.execute("CREATE TABLE note (text TEXT)")

    assert run_main(monkeypatch, home, "status") == 1
    assert capsys.readouterr().err == (
        f"error: {folder / ARCHIVE_FILE} isn't an archive: it holds note."
        " Move it elsewhere: the next sync starts a new archive.\n"
    )


@pytest.mark.parametrize("command", [("status",), ("rebuild",), ("db", "check")])
def test_main_reports_files_another_program_is_writing(
    monkeypatch: pytest.MonkeyPatch,
    home: Path,
    capsys: pytest.CaptureFixture[str],
    command: tuple[str, ...],
) -> None:
    """A file held for too long is one line and code 1, without the SQL that met it."""
    monkeypatch.setattr("steam_manager.db.engine.WAL_WAIT", 0.1)
    path = add_profile(home) / (DATABASE_FILE if command == ("db", "check") else ARCHIVE_FILE)
    Archive(path).close()
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("PRAGMA journal_mode = DELETE")  # so that opening it needs the lock

    with write_locked(path):
        assert run_main(monkeypatch, home, *command) == 1

    assert capsys.readouterr().err == (
        "error: another program is writing this profile's files: try again once it ends\n"
    )


@pytest.mark.parametrize(
    ("name", "command"),
    [
        (ARCHIVE_FILE, ("status",)),
        (DATABASE_FILE, ("export", "app")),
        (DATABASE_FILE, ("rebuild",)),
    ],
)
def test_main_reports_a_file_that_isnt_sqlite(
    monkeypatch: pytest.MonkeyPatch,
    home: Path,
    capsys: pytest.CaptureFixture[str],
    name: str,
    command: tuple[str, ...],
) -> None:
    """A profile file that isn't SQLite at all is one line and code 1, not a traceback."""
    (add_profile(home) / name).write_bytes(b"not a database, " * 512)

    assert run_main(monkeypatch, home, *command) == 1

    assert capsys.readouterr().err == (
        "error: this profile's archive or database can't be read as SQLite"
        " (file is not a database)\n"
    )


def test_main_lets_any_other_database_error_through(
    monkeypatch: pytest.MonkeyPatch, home: Path
) -> None:
    """Only a lock is another program's: any other error SQLite reports is a bug to see whole."""
    path = add_profile(home) / ARCHIVE_FILE
    Archive(path).close()
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("DROP TABLE answer")

    with pytest.raises(OperationalError, match="no such table"):
        run_main(monkeypatch, home, "status")


def test_main_lets_an_integrity_error_through(monkeypatch: pytest.MonkeyPatch, home: Path) -> None:
    """A statement SQLite refuses, unlike a file it can't read, is a bug to see whole."""
    refused = IntegrityError("INSERT", {}, sqlite3.IntegrityError("UNIQUE constraint failed"))

    def refusing(**_kwargs: object) -> NoReturn:
        raise refused

    monkeypatch.setattr("steam_manager.cli.make_app", refusing)

    with pytest.raises(IntegrityError):
        run_main(monkeypatch, home, "status")


def test_main_exits_with_the_commands_code(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A command that succeeds exits 0."""
    add_profile(home)

    assert run_main(monkeypatch, home, "profile", "list") == 0
    assert capsys.readouterr().err == ""


def test_main_looks_for_the_steam_of_this_computer(
    monkeypatch: pytest.MonkeyPatch,
    home: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The installed program reads the collections of the Steam client that is here."""
    add_profile(home)
    keep_file(tmp_path / "steam", GABEN)
    monkeypatch.setattr(library_collections, "steam_folders", lambda: [tmp_path / "steam"])

    assert run_main(monkeypatch, home, "sync", "collections") == 0

    assert "library_collections 1" in capsys.readouterr().out


def test_main_names_a_settings_file_it_cant_read(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A settings file broken by hand is named, in one line and code 1."""
    folder = add_profile(home)
    (folder / SETTINGS_FILE).write_text('{"steamid": 1,}', encoding="utf-8")

    assert run_main(monkeypatch, home, "profile", "show") == 1
    error = capsys.readouterr().err
    assert error.startswith(f"error: {folder / SETTINGS_FILE}: ")
    assert error.count("\n") == 1


def test_ask_secret_hides_what_is_typed_at_a_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """At a terminal the secret is read without echo, so it shows on no screen."""
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr("getpass.getpass", lambda prompt: f"typed after {prompt}")

    assert ask_secret("Token: ") == "typed after Token: "


def test_ask_secret_reads_a_line_piped_in(monkeypatch: pytest.MonkeyPatch) -> None:
    """Piped in, the secret is the first line, without its line break."""
    monkeypatch.setattr("sys.stdin", io.StringIO("the token\nmore\n"))

    assert ask_secret("Token: ") == "the token"


def test_an_unknown_command_lists_every_command(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown command is answered with every command, not only the profile commands."""
    monkeypatch.setenv("COLUMNS", "200")
    assert run_main(monkeypatch, home, "nope") == 1
    error = capsys.readouterr().err
    # cyclopts names the first eight and an ellipsis.
    for name in ("profile", "rebuild", "status", "db", "signin", "signout", "sync", "catalog"):
        assert name in error


@pytest.mark.parametrize(
    "command", [("profile", "remove"), ("profile", "add"), ("sync",), ("catalog", "fetch")]
)
def test_help_shows_no_negative_flag(
    monkeypatch: pytest.MonkeyPatch,
    home: Path,
    capsys: pytest.CaptureFixture[str],
    command: tuple[str, ...],
) -> None:
    """No option offers a negative form, which would read as a second option doing the same."""
    monkeypatch.setenv("COLUMNS", "200")
    assert run_main(monkeypatch, home, *command, "--help") in {0, None}
    shown = capsys.readouterr().out
    assert "--no-" not in shown
    assert "--empty-steps" not in shown
    assert "[default: ()]" not in shown


def test_main_exits_1_on_a_command_line_it_cant_parse(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """An unknown command is wrong input: code 1, with cyclopts' message."""
    assert run_main(monkeypatch, home, "no-such-command") == 1
    assert "no-such-command" in capsys.readouterr().err


def test_main_reports_a_database_from_a_newer_release(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A database a newer release migrated is one line and code 1, and none of it changes."""
    folder = add_profile(home)
    engine = open_database(folder / DATABASE_FILE)
    upgrade_user_tables(engine)
    ensure_steam_schema(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("INSERT INTO app (appid) VALUES (620)")
        connection.exec_driver_sql("UPDATE alembic_version SET version_num = '9999'")
        connection.exec_driver_sql("UPDATE steam_schema SET fingerprint = 'newer'")
    engine.dispose()

    assert run_main(monkeypatch, home, "export", "app") == 1

    # The migrations refuse it before any load, so no opening part shows.
    assert capsys.readouterr().err == (
        "error: the database was migrated by a newer release (revision 9999);"
        " upgrade steam-manager to open it\n"
    )
    with closing(sqlite3.connect(folder / DATABASE_FILE)) as connection:
        assert connection.execute("SELECT appid FROM app").fetchall() == [(620,)]


def _ended(_prompt: str) -> NoReturn:
    """
    Answer a hidden prompt as a terminal whose input ended does, with Ctrl-D on Linux.

    :param _prompt: The prompt, unused.
    :raise EOFError: Always.
    """
    raise EOFError


def test_end_of_input_at_a_hidden_prompt_is_an_empty_answer(
    monkeypatch: pytest.MonkeyPatch, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Input that ends at a hidden prompt answers nothing, so the command ends in one line."""
    monkeypatch.setattr("sys.stdin", Terminal())
    monkeypatch.setattr("getpass.getpass", _ended)
    add_profile(home)

    assert ask_secret("Token: ") == ""
    assert run_main(monkeypatch, home, "signin", "--token", store=MemoryStore()) == 1
    error = capsys.readouterr().err
    assert error.startswith("error: ")
    assert error.count("\n") == 1
