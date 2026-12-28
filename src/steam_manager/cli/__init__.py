"""The command line: ``steam-manager``, or ``python -m steam_manager``."""

import getpass
import os
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

import keyring
from cyclopts import App, CycloptsError, Parameter

from steam_manager import __version__
from steam_manager.actions.context import Context, reported
from steam_manager.cli import (
    cloud,
    database,
    export,
    google,
    igdb,
    itad,
    lists,
    notion,
    profile,
    signin,
    sync,
    tracking,
    web,
    writes,
)
from steam_manager.cli.common import fail
from steam_manager.profiles import default_home
from steam_manager.steam import library_collections
from steam_manager.transport import Transport, make_client

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Iterable, Mapping
    from pathlib import Path

    from steam_manager.actions.context import Connect
    from steam_manager.credentials import Credentials

# The submodules are listed so the docs give each a page.
__all__ = [
    "ask_secret",
    "cloud",
    "common",
    "connect_to_steam",
    "database",
    "export",
    "google",
    "igdb",
    "itad",
    "lists",
    "main",
    "make_app",
    "notion",
    "output",
    "profile",
    "signin",
    "sync",
    "tracking",
    "web",
    "writes",
]


def make_app(
    *,
    environ: Mapping[str, str],
    connect: Connect,
    now: Callable[[], datetime],
    credentials: Callable[[], Credentials],
    read_secret: Callable[[str], str],
    steam_folders: Callable[[], Iterable[Path]],
) -> App:
    """
    Build the command line.

    :param environ: The environment, such as :data:`os.environ`.
    :param connect: Opens the transport to Steam.
    :param now: Tells the time, in UTC.
    :param credentials: Opens the system's credential store, where sign-ins, Twitch apps,
        IsThereAnyDeal keys, Notion tokens and service accounts' keys are kept.
    :param read_secret: Asks the user for a secret after a prompt, without showing it.
    :param steam_folders: Tells where the Steam client's folder can be on this computer.
    :return: The app; calling it runs the command its tokens name.
    """
    context = Context(
        default_home(environ),
        environ,
        connect,
        now,
        credentials,
        read_secret,
        steam_folders=steam_folders,
    )
    app = App(
        name="steam-manager",
        help="Gather a Steam account's store and account data into a SQLite database.",
        version=__version__,
        # A negative flag, such as --no-yes, would only restate an option's default.
        default_parameter=Parameter(negative_bool=(), negative_iterable=()),
    )
    app.command(profile.commands(context))
    modules = (
        database,
        signin,
        sync,
        tracking,
        lists,
        export,
        igdb,
        itad,
        notion,
        google,
        cloud,
        web,
        writes,
    )
    for module in modules:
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
            steam_folders=library_collections.steam_folders,
        )
        app(sys.argv[1:], exit_on_error=False)
    except CycloptsError:
        sys.exit(1)
    except Exception as error:
        message = reported(error)
        if message is None:
            raise
        sys.exit(fail(message))
