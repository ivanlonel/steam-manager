"""The ``itad`` commands: keep and forget the key a profile asks IsThereAnyDeal with."""

from typing import TYPE_CHECKING, Final

from cyclopts import App

from steam_manager.actions.keys import KeyRefusedError, itad_key_store, keep_itad_key
from steam_manager.cli.common import fail
from steam_manager.credentials import CredentialStoreError, forget_itad_key
from steam_manager.profiles import SETTINGS_FILE, read_settings

if TYPE_CHECKING:
    from steam_manager.actions.context import Context

__all__ = ["KEY", "register"]

KEY: Final = "IsThereAnyDeal API key: "
"""What ``itad keep`` asks, unseen."""


class _Itad:
    """The ``itad`` commands, as methods sharing their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    async def keep(self, *, profile: str | None = None) -> int:
        """
        Keep the key a profile asks IsThereAnyDeal with, so each sync can ask for prices.

        It asks for the key, typed unseen; it is never an argument. IsThereAnyDeal checks it
        before it is kept, in the system's credential store, nowhere else. Without a terminal, it
        is the first line of standard input.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        settings = read_settings(self._context.profile(profile))
        try:
            # A store that can't keep the key fails before it is asked.
            itad_key_store(self._context, settings.steamid)
            await keep_itad_key(self._context, settings.steamid, self._context.read_secret(KEY))
        except (KeyRefusedError, CredentialStoreError) as error:
            return fail(str(error))
        hint = (
            ""
            if settings.itad
            else f' Set "itad": true in the profile\'s {SETTINGS_FILE} to have each sync ask '
            "for prices."
        )
        print(f"Kept the IsThereAnyDeal key for {settings.steamid}.{hint}")
        return 0

    def forget(self, *, profile: str | None = None) -> int:
        """
        Forget a profile's IsThereAnyDeal key.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        settings = read_settings(self._context.profile(profile))
        try:
            forgot = forget_itad_key(self._context.credentials(), settings.steamid)
        except CredentialStoreError as error:
            return fail(str(error))
        if not forgot:
            print(f"No IsThereAnyDeal key was kept for {settings.steamid}.")
            return 0
        hint = (
            ' Set "itad": false too, or each sync exits 1 asking for one.' if settings.itad else ""
        )
        print(f"Forgot the IsThereAnyDeal key kept for {settings.steamid}.{hint}")
        return 0


def register(app: App, context: Context) -> None:
    """
    Add the ``itad`` commands to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    itad = _Itad(context)
    commands = App(name="itad", help="Keep or forget the key a profile asks IsThereAnyDeal with.")
    commands.command(itad.keep)
    commands.command(itad.forget)
    app.command(commands)
