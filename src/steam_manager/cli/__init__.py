"""The command line: ``steam-manager``, or ``python -m steam_manager``."""

import os
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING

from cyclopts import App, CycloptsError

from steam_manager import __version__
from steam_manager.archive import ArchiveVersionError
from steam_manager.cli import database, export, profile, sync
from steam_manager.cli.common import Context, ProfileChoiceError, fail
from steam_manager.profiles import SettingsError, default_home
from steam_manager.transport import Transport, make_client

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable, Mapping

    from steam_manager.cli.common import Connect

# The submodules are listed so the docs give each a page.
__all__ = [
    "common",
    "connect_to_steam",
    "database",
    "export",
    "main",
    "make_app",
    "output",
    "profile",
    "sync",
]


def make_app(*, environ: Mapping[str, str], connect: Connect, now: Callable[[], datetime]) -> App:
    """
    Build the command line.

    :param environ: The environment, such as :data:`os.environ`.
    :param connect: Opens the transport to Steam.
    :param now: Tells the time, in UTC.
    :return: The app; calling it runs the command its tokens name.
    """
    context = Context(default_home(environ), environ, connect, now)
    app = App(
        name="steam-manager",
        help="Gather a Steam account's store and account data into a SQLite database.",
        version=__version__,
    )
    app.command(profile.commands(context))
    app.command(database.commands(context), name="*")
    app.command(sync.commands(context), name="*")
    app.command(export.commands(context), name="*")
    return app


@asynccontextmanager
async def connect_to_steam() -> AsyncGenerator[Transport]:
    """
    Open the transport the application talks to Steam through.

    :yield: The transport; its client closes when the block ends.
    """
    async with make_client() as client:
        yield Transport(client)


def main() -> None:
    """
    Run the command line on the process's arguments and environment, and exit with its code.

    An error any command can meet, such as a profile it can't choose, ends it with a line on
    standard error and code 1 instead of a traceback. A command line that can't be parsed is
    wrong input too: cyclopts prints why, and it exits 1 rather than cyclopts' 2.
    """
    app = make_app(environ=os.environ, connect=connect_to_steam, now=partial(datetime.now, UTC))
    try:
        app(sys.argv[1:], exit_on_error=False)
    except CycloptsError:
        sys.exit(1)
    except (ProfileChoiceError, ArchiveVersionError, SettingsError) as error:
        sys.exit(fail(str(error)))
