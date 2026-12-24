"""The ``google`` commands: keep and forget the key of a profile's service account."""

import asyncio
from typing import TYPE_CHECKING
lazy from pathlib import Path  # cyclopts reads the annotations of a command

from cyclopts import App

from steam_manager.actions.keys import KeyRefusedError, google_key_store, keep_google_key
from steam_manager.cli.common import fail
from steam_manager.credentials import CredentialStoreError, forget_google_key
from steam_manager.profiles import read_settings

if TYPE_CHECKING:
    from steam_manager.actions.context import Context

__all__ = ["register"]


class _Google:
    """The ``google`` commands, as methods sharing their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    async def keep(self, key_file: Path, *, profile: str | None = None) -> int:
        """
        Keep the key of the service account a profile reaches its copies in Google Sheets with.

        Google checks it before it is kept, in the system's credential store, nowhere else; the
        file can be deleted then. It prints the service account's email address, which each
        spreadsheet is shared with, as an editor.

        :param key_file: The service account's key, the JSON file the Google Cloud console
            downloads.
        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        settings = read_settings(self._context.profile(profile))
        try:
            # A store that can't keep the key fails before the file is read.
            google_key_store(self._context, settings.steamid)
            content = await asyncio.to_thread(key_file.read_bytes)
        except CredentialStoreError as error:
            return fail(str(error))
        except OSError as error:
            return fail(f"can't read {key_file} ({error.strerror})")
        try:
            email = await keep_google_key(
                self._context, settings.steamid, content, named=str(key_file)
            )
        except (KeyRefusedError, CredentialStoreError) as error:
            return fail(str(error))
        print(
            f"Kept the service account's key for {settings.steamid}. Share each spreadsheet with "
            f"{email}, as an editor."
        )
        return 0

    def forget(self, *, profile: str | None = None) -> int:
        """
        Forget a profile's service account's key.

        Google accepts it until you delete it in the Google Cloud console.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        settings = read_settings(self._context.profile(profile))
        try:
            forgot = forget_google_key(self._context.credentials(), settings.steamid)
        except CredentialStoreError as error:
            return fail(str(error))
        if not forgot:
            print(f"No service account's key was kept for {settings.steamid}.")
            return 0
        print(
            f"Forgot the service account's key kept for {settings.steamid}. Google accepts it "
            "until you delete it in the Google Cloud console."
        )
        return 0


def register(app: App, context: Context) -> None:
    """
    Add the ``google`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    google = _Google(context)
    commands = App(
        name="google",
        help="Keep or forget the key of the service account a profile reaches Google Sheets with.",
    )
    commands.command(google.keep)
    commands.command(google.forget)
    app.command(commands)
