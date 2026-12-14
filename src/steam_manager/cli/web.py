"""The ``web`` command: the profiles' tables and reports in the browser, on this computer alone."""

import socket
import threading
import time
import webbrowser
from importlib import import_module
from typing import TYPE_CHECKING, Annotated, Final

from cyclopts import Parameter, validators
lazy import uvicorn

from steam_manager.actions.summaries import load_summary
from steam_manager.browse.grid import open_reader
from steam_manager.cli.common import fail, shown_opening
from steam_manager.db.engine import open_database
from steam_manager.loader import LoadReport
from steam_manager.profiles import DATABASE_FILE, list_profiles, open_profile
lazy from steam_manager.web.app import WebProfile, make_web_app

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence
    from contextlib import AbstractContextManager
    from pathlib import Path

    from cyclopts import App

    from steam_manager.actions.context import Context
    from steam_manager.profiles import Settings

__all__ = ["register"]

HOST: Final = "127.0.0.1"
"""The address the server listens on: this computer's own, which no other computer reaches."""
_EXTRA: Final = ("steam_manager.web.app", "uvicorn")
"""The modules the web extra makes importable."""


def _open_when_started(server: uvicorn.Server, url: str, stopped: threading.Event) -> None:
    """
    Open the browser once the server answers, unless it stops first without having started.

    :param server: The server.
    :param url: The address to open.
    :param stopped: Set when the server has stopped.
    """
    while not (server.started or stopped.is_set()):
        time.sleep(0.05)
    if server.started:
        webbrowser.open(url)


def _opened(
    home: Path, found: Iterable[Settings], opening: Callable[[], AbstractContextManager[object]]
) -> list[WebProfile]:
    """
    Open each profile as other commands do, saying what it loaded, then read it from then on.

    :param home: The data folder.
    :param found: The profiles' settings.
    :param opening: Shows each open as a part.
    :return: The profiles, each read through a read-only engine, and written through another.
    """
    profiles: list[WebProfile] = []
    for settings in found:
        folder = home / str(settings.steamid)
        with open_profile(folder, opening=opening) as opened:
            if opened.report != LoadReport():
                print("\n".join(load_summary(opened.report)))
        path = folder / DATABASE_FILE
        profiles.append(WebProfile(folder, settings, open_reader(path), open_database(path)))
    return profiles


def _serve(
    profiles: Sequence[WebProfile], listening: socket.socket, *, browser: bool, context: Context
) -> None:
    """
    Serve the profiles until Ctrl-C, opening the browser once the server answers.

    :param profiles: The profiles.
    :param listening: The socket to serve on, bound to this computer's address.
    :param browser: Whether to open the browser.
    :param context: What the command runs with, and so the syncs the server starts.
    """
    url = f"http://{HOST}:{listening.getsockname()[1]}/"
    app = make_web_app(profiles, context)
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, log_level="warning"))
    stopped = threading.Event()
    opener = threading.Thread(target=_open_when_started, args=(server, url, stopped), daemon=True)
    if browser:
        opener.start()
    # Flushed: through a pipe, the address would otherwise wait in the buffer until the end.
    print(f"Serving on {url} (Ctrl-C stops it)", flush=True)
    try:
        server.run(sockets=[listening])
    finally:
        stopped.set()
        if opener.is_alive():
            opener.join()
        # A second Ctrl-C ends the server without its shutdown, which stops a running sync.
        app.state.stop_syncs()


def register(app: App, context: Context) -> None:
    """
    Add ``web`` to the command line.

    :param app: The command line.
    :param context: What it runs with.
    """

    @app.command
    def web(
        *,
        port: Annotated[int, Parameter(validator=validators.Number(gte=0, lte=65535))] = 8765,
        no_browser: bool = False,
    ) -> int:
        """
        Serve the profiles' tables and reports in the browser, on this computer alone.

        Each profile is opened first, which loads what its archive holds that's new; after
        that, the server changes your tracking statuses and custom lists, and runs the syncs its
        Sync page starts, one at a time. Ctrl-C stops it, and the sync it runs as the command's.

        :param port: The port to listen on.
        :param no_browser: Don't open the browser.
        :return: The exit code.
        """
        try:
            for module in _EXTRA:
                import_module(module)
        except ImportError:
            return fail("the web interface needs the web extra: install steam-manager[web]")
        found, errors = list_profiles(context.home)
        for error in errors:
            fail(str(error))
        if not found:
            return fail("no profile yet: add one with `steam-manager profile add`")
        try:
            # Bound here, not by uvicorn, so a taken port is refused before the profiles open.
            listening = socket.create_server((HOST, port))
        except PermissionError:  # as a privileged port, or one the system reserves
            return fail(f"port {port} is refused to this program: choose another with --port")
        except OSError:
            return fail(f"port {port} is taken: choose another with --port")
        with listening:
            profiles = _opened(context.home, found, shown_opening(context))
            try:
                _serve(profiles, listening, browser=not no_browser, context=context)
            finally:
                for profile in profiles:
                    profile.reader.dispose()
                    profile.writer.dispose()
        return 0
