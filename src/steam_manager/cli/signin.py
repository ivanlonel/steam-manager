"""The ``signin`` and ``signout`` commands: keep a profile's sign-in, and end it."""

from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote

import segno
from rich.console import Console
from rich.live import Live
from rich.text import Text

from steam_manager.cli.common import fail
from steam_manager.credentials import (
    CredentialStoreError,
    DamagedSignInError,
    SignIn,
    check_token,
    forget,
    recall,
    remember,
)
from steam_manager.profiles import read_settings
from steam_manager.steam.signin import SignInError, begin_qr, poll_qr, revoke, token_claims
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from cyclopts import App

    from steam_manager.cli.common import Context
    from steam_manager.transport import Transport

__all__ = ["code_display", "code_lines", "register", "sign_out"]

SCAN: Final = (
    "Scan this code with the Steam Mobile App (Steam Guard, then the QR icon) and approve."
)
"""What a QR sign-in asks of the user."""
PROMPT: Final = "Token (the value of store.steampowered.com's steamLoginSecure cookie): "
"""What a pasted sign-in asks of the user."""


def code_lines(url: str) -> list[str]:
    """
    Draw a QR code in text, two rows of modules per line, with its quiet zone.

    :param url: What the code holds.
    :return: Its lines, a dark module drawn as a block's half and a light one as a space.
    """
    rows = [list(row) for row in segno.make_qr(url).matrix_iter()]
    rows += [[0] * len(rows[0])] * (len(rows) % 2)
    return [
        "".join(
            " ▀▄█"[bool(top) + 2 * bool(bottom)] for top, bottom in zip(upper, lower, strict=True)
        )
        for upper, lower in zip(rows[0::2], rows[1::2], strict=True)
    ]


def _code(url: str) -> Text:
    """
    Draw a QR code pure black on pure white, which no terminal theme remaps, as scanners want.

    :param url: What the code holds.
    :return: The code.
    """
    return Text("\n".join(code_lines(url)), style="#000000 on #FFFFFF")


@contextmanager
def code_display(console: Console) -> Generator[Callable[[str], None]]:
    """
    Show QR codes, each one Steam renews in place of the last.

    On a terminal the code is redrawn in place, and lines written to standard error meanwhile,
    such as a retry's warning, show above it. Elsewhere each code follows the last.

    :param console: Where the codes show.
    :yield: Shows a code, given what it holds.
    """
    # rich calls a pipe a terminal when FORCE_COLOR is set; a pipe can't move back up.
    if console.is_terminal and console.file.isatty():
        # A code taller than the terminal is drawn whole, not cropped: cut, it can't be scanned.
        with Live(
            console=console, auto_refresh=False, redirect_stderr=True, vertical_overflow="visible"
        ) as live:
            yield lambda url: live.update(_code(url), refresh=True)
        return
    shown = False

    def show(url: str) -> None:
        nonlocal shown
        if shown:
            console.print("Steam renewed the code; scan this one:", highlight=False)
        shown = True
        console.print(_code(url))

    yield show


async def _scanned(transport: Transport, steamid: int, console: Console) -> str:
    """
    Sign in by a QR code the account's owner scans and approves, waiting until they do.

    :param transport: Talks to Steam.
    :param steamid: The profile's SteamID64.
    :param console: Where the code shows.
    :return: The refresh token.
    :raise SignInError: When Steam ended the sign-in, or another account approved it.
    """
    challenge = await begin_qr(transport)
    print(SCAN)
    with code_display(console) as show:
        show(challenge.url)
        refresh = None
        while refresh is None:
            approval = await poll_qr(transport, challenge)
            refresh = approval.refresh_token
            if approval.challenge is not None:
                challenge = approval.challenge
                show(challenge.url)
    owner = token_claims(refresh).steamid
    if owner != steamid:
        wrong = f"the account that approved is {owner}, not this profile's {steamid}"
        try:
            await revoke(transport, refresh_token=refresh, steamid=owner)
        except (SignInError, FetchError) as error:
            message = (
                f"{wrong}, and ending its sign-in failed ({error}): remove steam-manager from "
                "that account's authorized devices on Steam"
            )
            raise SignInError(message) from error
        message = f"{wrong}: nothing was kept"
        raise SignInError(message)
    return refresh


async def _end(transport: Transport, refresh: str, steamid: int) -> str:
    """
    End a sign-in at Steam as best it can, as one the credential store failed to keep.

    :param transport: Talks to Steam.
    :param refresh: The sign-in's refresh token.
    :param steamid: The profile's SteamID64.
    :return: What became of it, to follow the store's error.
    """
    try:
        await revoke(transport, refresh_token=refresh, steamid=steamid)
    except SignInError, FetchError:
        return (
            "ending it at Steam failed: remove steam-manager from the account's authorized devices"
        )
    return "the new sign-in was ended at Steam"


async def sign_out(context: Context, steamid: int) -> bool:
    """
    End a profile's sign-in at Steam, then forget it.

    A pasted token is only forgotten: it can't be revoked from here, and expires within a day.

    :param context: What the command runs with.
    :param steamid: The profile's SteamID64.
    :return: Whether it was signed in; a damaged sign-in, which can't be revoked, is forgotten.
    :raise CredentialStoreError: When the store is missing or failed.
    :raise SignInError: When Steam didn't revoke the sign-in, which is then kept.
    :raise FetchError: When Steam can't be reached.
    """
    store = context.credentials()
    try:
        sign_in = recall(store, steamid)
    except DamagedSignInError:
        return forget(store, steamid)
    if sign_in is None:
        return False
    if sign_in.renewable:
        async with context.connect() as transport:
            try:
                await revoke(transport, refresh_token=sign_in.token, steamid=steamid)
            except SignInError as error:
                message = (
                    f"{error}, so it is still kept: try again, or remove steam-manager from the "
                    "account's authorized devices on Steam"
                )
                raise SignInError(message) from error
    forget(store, steamid)
    return True


class _Account:
    """The ``signin`` and ``signout`` commands, as methods sharing their context."""

    def __init__(self, context: Context) -> None:
        """
        Hold the context.

        :param context: What the commands run with.
        """
        self._context = context

    async def signin(self, *, profile: str | None = None, token: bool = False) -> int:
        """
        Sign a profile in, so each sync also reads what only its account sees, such as its library.

        The Steam Mobile App approves the sign-in by scanning a QR code; Steam then lists
        steam-manager among the account's authorized devices. The sign-in renews itself, and is
        kept in the system's credential store, nowhere else. A sign-in the profile had is ended
        first.

        :param profile: The profile's SteamID; the only one when there is one.
        :param token: Paste a token instead: the value of the ``steamLoginSecure`` cookie a
            browser signed in to store.steampowered.com keeps. It lasts at most a day and isn't
            renewed.
        :return: The exit code.
        """
        steamid = read_settings(self._context.profile(profile)).steamid
        store = self._context.credentials()
        try:
            # A store that can't keep the sign-in fails before it begins; a damaged entry is
            # replaced.
            with suppress(DamagedSignInError):
                recall(store, steamid)
            if token:
                # The cookie holds "<steamid>||<token>", URL-encoded or not; a bare token passes.
                pasted = unquote(self._context.read_secret(PROMPT).strip()).rpartition("||")[2]
                check_token(pasted, steamid, now=self._context.now())
                await sign_out(self._context, steamid)  # none left working out of reach
                remember(store, steamid, SignIn(pasted, renewable=False))
            else:
                await sign_out(self._context, steamid)  # none left working out of reach
                console = Console(_environ=self._context.environ)
                async with self._context.connect() as transport:
                    refresh = await _scanned(transport, steamid, console)
                    try:
                        remember(store, steamid, SignIn(refresh, renewable=True))
                    except CredentialStoreError as error:
                        return fail(f"{error}; {await _end(transport, refresh, steamid)}")
        except (CredentialStoreError, SignInError, FetchError) as error:
            return fail(str(error))
        print("Signed in; the sign-in is kept in the system's credential store.")
        return 0

    async def signout(self, *, profile: str | None = None) -> int:
        """
        Sign a profile out: end its sign-in at Steam, then forget it.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        steamid = read_settings(self._context.profile(profile)).steamid
        try:
            signed_in = await sign_out(self._context, steamid)
        except (CredentialStoreError, SignInError, FetchError) as error:
            return fail(str(error))
        print("Signed out." if signed_in else "Not signed in.")
        return 0


def register(app: App, context: Context) -> None:
    """
    Add ``signin`` and ``signout`` to the command line.

    :param app: The command line.
    :param context: What they run with.
    """
    account = _Account(context)
    app.command(account.signin)
    app.command(account.signout)
