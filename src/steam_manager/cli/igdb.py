"""The ``igdb`` commands: keep and forget the Twitch app a profile asks IGDB with."""

from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, Final

from cyclopts import App

from steam_manager.cli.common import fail, typed
from steam_manager.credentials import (
    CredentialStoreError,
    DamagedTwitchAppError,
    forget_twitch_app,
    recall_twitch_app,
    remember_twitch_app,
)
from steam_manager.igdb import TwitchApp, TwitchRefusedError, app_token, revoke_token
from steam_manager.profiles import read_settings
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from collections.abc import Callable

    from steam_manager.actions.context import Context

__all__ = ["CLIENT_ID", "CLIENT_SECRET", "register"]

CLIENT_ID: Final = "Twitch app's client ID: "
"""What ``igdb keep`` asks first, shown as typed."""
CLIENT_SECRET: Final = "Client secret: "  # noqa: S105  # a prompt, not a secret
"""What ``igdb keep`` asks next, unseen."""


class _Igdb:
    """The ``igdb`` commands, as methods sharing their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    async def keep(self, *, profile: str | None = None) -> int:
        """
        Keep the Twitch app a profile asks IGDB with, so each sync asks IGDB's time to beat.

        It asks for the app's client ID, then its secret, typed unseen; neither is an argument.
        Twitch checks them before they are kept, in the system's credential store, nowhere
        else. Without a terminal, they are the first two lines of standard input.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        steamid = read_settings(self._context.profile(profile)).steamid
        store = self._context.credentials()
        try:
            # A store that can't keep the app fails before anything is asked; a damaged entry is
            # replaced.
            with suppress(DamagedTwitchAppError):
                recall_twitch_app(store, steamid)
            refusal = await self._checked(partial(remember_twitch_app, store, steamid))
            if refusal is not None:
                return fail(refusal)
        except CredentialStoreError as error:
            return fail(str(error))
        print(
            f"Kept the Twitch app for {steamid}: "
            "each sync asks IGDB about every app in the catalog."
        )
        return 0

    async def _checked(self, keep: Callable[[TwitchApp], None]) -> str | None:
        """
        Ask for a Twitch app's client ID and secret, have Twitch check them, then keep them.

        The token that checked them is ended once they are kept: ending it can wait out
        Twitch's retries, and an interruption then loses nothing.

        :param keep: Keeps the Twitch app.
        :return: Why nothing was kept, or ``None`` once it is.
        """
        if not (client_id := typed(CLIENT_ID)):
            return "no client ID was given"
        # httpx2 sends headers as ASCII, and each IGDB request sends the client ID in one.
        if not (client_id.isascii() and client_id.isprintable()):
            return (
                "the client ID holds a character that isn't printable ASCII, as a file saved as "
                "UTF-16 or with a byte order mark does: nothing was kept"
            )
        if not (secret := self._context.read_secret(CLIENT_SECRET).strip()):
            return "no client secret was given"
        app = TwitchApp(client_id, secret)
        try:
            async with self._context.connect() as transport:
                token = await app_token(transport, app)
                keep(app)
                await revoke_token(transport, app, token)
        except TwitchRefusedError as error:
            return f"{error}: nothing was kept"
        except FetchError as error:
            return f"Twitch didn't answer ({error}): nothing was kept"
        return None

    def forget(self, *, profile: str | None = None) -> int:
        """
        Forget a profile's Twitch app, which turns IGDB off for it.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        steamid = read_settings(self._context.profile(profile)).steamid
        try:
            forgot = forget_twitch_app(self._context.credentials(), steamid)
        except CredentialStoreError as error:
            return fail(str(error))
        print(
            f"Forgot the Twitch app kept for {steamid}."
            if forgot
            else f"No Twitch app was kept for {steamid}."
        )
        return 0


def register(app: App, context: Context) -> None:
    """
    Add the ``igdb`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    igdb = _Igdb(context)
    commands = App(name="igdb", help="Keep or forget the Twitch app a profile asks IGDB with.")
    commands.command(igdb.keep)
    commands.command(igdb.forget)
    app.command(commands)
