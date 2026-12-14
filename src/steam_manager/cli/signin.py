"""The ``signin`` and ``signout`` commands: keep a profile's sign-in, and end it."""

from contextlib import contextmanager, suppress
from typing import TYPE_CHECKING, Final
from urllib.parse import unquote

import segno
from rich.console import Console
from rich.live import Live
from rich.text import Text

from steam_manager.cli.common import fail, typed
from steam_manager.credentials import (
    CredentialStoreError,
    DamagedSignInError,
    SignIn,
    check_token,
    forget,
    keep,
    recall,
    remember,
)
from steam_manager.profiles import read_settings
from steam_manager.steam.signin import (
    Guard,
    SignInError,
    begin_password,
    begin_qr,
    poll_password,
    poll_qr,
    revoke,
    submit_code,
    token_claims,
)
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from cyclopts import App

    from steam_manager.actions.context import Context
    from steam_manager.transport import Transport

__all__ = ["code_display", "code_lines", "register", "sign_out"]

SCAN: Final = (
    "Scan this code with the Steam Mobile App (Steam Guard, then the QR icon) and approve."
)
"""What a QR sign-in asks of the user."""
PROMPT: Final = "Token (the value of store.steampowered.com's steamLoginSecure cookie): "
"""What a pasted sign-in asks of the user."""
ACCOUNT: Final = "Steam account name: "
"""What a password sign-in asks first, shown as typed."""
CODE: Final = {
    Guard.EMAIL_CODE: "Steam Guard code from the email Steam sent",
    Guard.DEVICE_CODE: "Steam Guard code from the Steam Mobile App",
}
"""What a password sign-in asks for each kind of Steam Guard code, in the order it prefers them."""
OR_APPROVED: Final = {
    Guard.DEVICE_CONFIRMATION: ", or Enter once approved in the app",
    Guard.EMAIL_CONFIRMATION: ", or Enter once approved by the email's link",
}
"""What a code's prompt adds for each approval Steam would take instead."""
APPROVE: Final = {
    Guard.DEVICE_CONFIRMATION: "Approve the sign-in in the Steam Mobile App.",
    Guard.EMAIL_CONFIRMATION: "Approve the sign-in by the link in the email Steam sent.",
}
"""What a password sign-in says when Steam Guard takes an approval instead of a code."""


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
    return await _owned(transport, refresh, steamid)


async def _owned(transport: Transport, refresh: str, steamid: int) -> str:
    """
    Check that a new sign-in is the profile's account's, ending it at Steam when it isn't.

    :param transport: Talks to Steam.
    :param refresh: The new sign-in's refresh token.
    :param steamid: The profile's SteamID64.
    :return: The refresh token, the profile's account's.
    :raise SignInError: When another account approved: its sign-in is ended, or the error says
        how to end it.
    """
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


def _asked(prompt: str, what: str, *, empty: bool = False) -> str:
    """
    Ask the user for something shown as it is typed, such as the account name.

    :param prompt: What to ask.
    :param what: What it is, for the error.
    :param empty: Whether Enter alone is an answer.
    :return: The answer, without surrounding spaces.
    :raise SignInError: When the input ended, or nothing was typed where Enter alone isn't one.
    """
    answer = typed(prompt)
    if answer is None or (not answer and not empty):
        message = f"no {what} was given"
        raise SignInError(message)
    return answer


async def _typed(context: Context, transport: Transport, steamid: int) -> str:
    """
    Sign in by account name and password, waiting until Steam Guard confirms it.

    The sign-in the profile had is ended once Steam accepts the password and asks for a
    confirmation this can give, so a mistyped password keeps it.

    :param context: What the command runs with.
    :param transport: Talks to Steam.
    :param steamid: The profile's SteamID64.
    :return: The refresh token.
    :raise SignInError: When nothing was typed, Steam refused the sign-in or a code, the name is
        another account's, or Steam asks for a confirmation this can't give, or none.
    :raise FetchError: When Steam can't be reached.
    :raise CredentialStoreError: When the store fails as the earlier sign-in ends.
    """
    name = _asked(ACCOUNT, "account name")
    if not (password := context.read_secret("Password: ")):
        message = "no password was given"
        raise SignInError(message)
    challenge = await begin_password(transport, account_name=name, password=password)
    if challenge.steamid != steamid:
        message = (
            f"the account name is account {challenge.steamid}'s, not this profile's {steamid}: "
            "nothing was kept"
        )
        raise SignInError(message)
    codes = [guard for guard in CODE if guard in challenge.guards]
    approvals = [guard for guard in APPROVE if guard in challenge.guards]
    if not challenge.guards:
        message = "Steam offered no way to confirm the sign-in"
        raise SignInError(message)
    if not codes and not approvals and Guard.NONE not in challenge.guards:
        numbers = ", ".join(map(str, sorted(challenge.guards)))
        message = (
            "Steam asks for a confirmation steam-manager can't give "
            f"(EAuthSessionGuardType {numbers})"
        )
        raise SignInError(message)
    await sign_out(context, steamid)  # none left working out of reach
    if codes:
        guard = codes[0]
        # Offered an approval too, the app asks for it while this asks for the code (seen on
        # 2026-12-07): Enter once it is given waits for it.
        prompt = f"{CODE[guard]}{OR_APPROVED[approvals[0]] if approvals else ''}: "
        while code := _asked(prompt, "code", empty=bool(approvals)).upper():
            if await submit_code(transport, challenge, code, guard):
                break
            print("Steam refused that code; try again.")
    elif approvals:
        print(APPROVE[approvals[0]])
    refresh = None
    while refresh is None:
        refresh = await poll_password(transport, challenge)
    return await _owned(transport, refresh, steamid)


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

    async def signin(
        self, *, profile: str | None = None, token: bool = False, password: bool = False
    ) -> int:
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
        :param password: Sign in with the account name and password instead, then a Steam Guard
            code when Steam asks for one. The password is typed unseen; none of them is an
            argument. The sign-in renews itself as a QR code's does. The one the profile had ends
            once Steam accepts the password.
        :return: The exit code.
        """
        if token and password:
            return fail("--token and --password can't be used together")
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
            elif password:
                async with self._context.connect() as transport:
                    # ponytail: sign_out opens a second client meanwhile; pass this transport in
                    # if pacing the two ever matters.
                    refresh = await _typed(self._context, transport, steamid)
                    await keep(transport, store, steamid, refresh)
            else:
                await sign_out(self._context, steamid)  # none left working out of reach
                console = Console(_environ=self._context.environ)
                async with self._context.connect() as transport:
                    refresh = await _scanned(transport, steamid, console)
                    await keep(transport, store, steamid, refresh)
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
