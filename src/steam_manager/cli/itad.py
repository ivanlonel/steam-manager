"""The ``itad`` commands: keep and forget the key a profile asks IsThereAnyDeal with."""

from contextlib import suppress
from typing import TYPE_CHECKING, Final

from cyclopts import App

from steam_manager.cli.common import fail
from steam_manager.credentials import (
    CredentialStoreError,
    DamagedItadKeyError,
    forget_itad_key,
    recall_itad_key,
    remember_itad_key,
)
from steam_manager.itad import ItadKey, ItadRefusedError, ItadUncheckedError, check_key
from steam_manager.profiles import SETTINGS_FILE, read_settings
from steam_manager.transport import FetchError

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
        store = self._context.credentials()
        try:
            # A store that can't keep the key fails before it is asked; a damaged entry is
            # replaced.
            with suppress(DamagedItadKeyError):
                recall_itad_key(store, settings.steamid)
            if not (typed := self._context.read_secret(KEY).strip()):
                return fail("no key was given")
            # httpx2 sends headers as ASCII: anything else would end in a traceback, or be kept.
            if not (typed.isascii() and typed.isprintable()):
                return fail(
                    "the key holds a character that isn't printable ASCII, as a file saved as "
                    "UTF-16 or with a byte order mark does: nothing was kept"
                )
            key = ItadKey(typed)
            refusal = await self._refusal(key)
            if refusal is not None:
                return fail(refusal)
            remember_itad_key(store, settings.steamid, key)
        except CredentialStoreError as error:
            return fail(str(error))
        hint = (
            ""
            if settings.itad
            else f' Set "itad": true in the profile\'s {SETTINGS_FILE} to have each sync ask '
            "for prices."
        )
        print(f"Kept the IsThereAnyDeal key for {settings.steamid}.{hint}")
        return 0

    async def _refusal(self, key: ItadKey) -> str | None:
        """
        Have IsThereAnyDeal check a key.

        :param key: The key.
        :return: Why it can't be kept, or ``None`` when IsThereAnyDeal accepts it.
        """
        try:
            async with self._context.connect() as transport:
                await check_key(transport, key)
        except (ItadRefusedError, ItadUncheckedError) as error:
            return f"{error}: nothing was kept"
        except FetchError as error:
            return f"IsThereAnyDeal didn't answer ({error}): nothing was kept"
        return None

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
