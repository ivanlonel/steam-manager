"""The command line: ``steam-manager``, or ``python -m steam_manager``."""

import getpass
import os
import sqlite3
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

import keyring
from cyclopts import App, CycloptsError, Parameter
from sqlalchemy.exc import DatabaseError, OperationalError

from steam_manager import __version__
from steam_manager.archive import ArchiveLayoutError, ArchiveVersionError
from steam_manager.cli import (
    database,
    export,
    igdb,
    itad,
    lists,
    profile,
    signin,
    sync,
    tracking,
    web,
)
from steam_manager.cli.common import Context, ProfileChoiceError, fail
from steam_manager.db.engine import is_busy
from steam_manager.db.user_schema import DatabaseVersionError
from steam_manager.profiles import SettingsError, default_home
from steam_manager.transport import Transport, make_client

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Mapping

    from steam_manager.cli.common import Connect
    from steam_manager.credentials import Credentials

# The submodules are listed so the docs give each a page.
__all__ = [
    "ask_secret",
    "common",
    "connect_to_steam",
    "database",
    "export",
    "igdb",
    "itad",
    "lists",
    "main",
    "make_app",
    "output",
    "profile",
    "signin",
    "sync",
    "tracking",
    "web",
]


def make_app(
    *,
    environ: Mapping[str, str],
    connect: Connect,
    now: Callable[[], datetime],
    credentials: Callable[[], Credentials],
    read_secret: Callable[[str], str],
) -> App:
    """
    Build the command line.

    :param environ: The environment, such as :data:`os.environ`.
    :param connect: Opens the transport to Steam.
    :param now: Tells the time, in UTC.
    :param credentials: Opens the system's credential store, where sign-ins, Twitch apps and
        IsThereAnyDeal keys are kept.
    :param read_secret: Asks the user for a secret after a prompt, without showing it.
    :return: The app; calling it runs the command its tokens name.
    """
    context = Context(default_home(environ), environ, connect, now, credentials, read_secret)
    app = App(
        name="steam-manager",
        help="Gather a Steam account's store and account data into a SQLite database.",
        version=__version__,
        # A negative flag, such as --no-yes, would only restate an option's default.
        default_parameter=Parameter(negative_bool=(), negative_iterable=()),
    )
    app.command(profile.commands(context))
    for module in (database, signin, sync, tracking, lists, export, igdb, itad, web):
        module.register(app, context)
    return app


@asynccontextmanager
async def connect_to_steam() -> AsyncGenerator[Transport]:
    """
    Open the transport the application talks to Steam through.

    :yield: The transport; its client closes when the block ends.
    """
    async with make_client() as client:
        yield Transport(client)


def ask_secret(prompt: str) -> str:
    """
    Ask the user for a secret: typed without echo at a terminal, else the first line piped in.

    :param prompt: What to ask, shown at a terminal.
    :return: The secret, without its line break; empty when the input ended.
    """
    if sys.stdin.isatty():
        try:
            return getpass.getpass(prompt)
        except EOFError:  # input that ended, as with Ctrl-D: no answer, as from a pipe
            return ""
    return sys.stdin.readline().rstrip("\r\n")


def main() -> None:
    """
    Run the command line on the process's arguments and environment, and exit with its code.

    An error any command can meet, such as a profile it can't choose, ends it with a line on
    standard error and code 1 instead of a traceback. A command line that can't be parsed is
    wrong input too: cyclopts prints why, and it exits 1 rather than cyclopts' 2.

    :raise sqlalchemy.exc.OperationalError: When the database fails for anything but another
        program's lock: a bug, to be seen whole.
    :raise sqlalchemy.exc.DatabaseError: When SQLite refuses a statement, as an integrity
        error does, rather than a file that isn't SQLite: a bug, to be seen whole.
    """
    try:
        app = make_app(
            environ=os.environ,
            connect=connect_to_steam,
            now=partial(datetime.now, UTC),
            credentials=keyring.get_keyring,
            read_secret=ask_secret,
        )
        app(sys.argv[1:], exit_on_error=False)
    except CycloptsError:
        sys.exit(1)
    except (
        ProfileChoiceError,
        ArchiveVersionError,
        ArchiveLayoutError,
        DatabaseVersionError,
        SettingsError,
    ) as error:
        sys.exit(fail(str(error)))
    except OperationalError as error:
        if not is_busy(error):
            raise
        # Never the error's own text: it holds the statement and its parameters.
        message = "another program is writing this profile's files: try again once it ends"
        sys.exit(fail(message))
    except DatabaseError as error:
        # Exactly the driver's DatabaseError: a subclass, such as IntegrityError, is a bug.
        exact = type(error.orig) is sqlite3.DatabaseError  # pylint: disable=unidiomatic-typecheck  # not a subclass
        if not exact:
            raise
        # The driver's text alone, such as "file is not a database": the error's holds the SQL.
        message = f"this profile's archive or database can't be read as SQLite ({error.orig})"
        sys.exit(fail(message))
