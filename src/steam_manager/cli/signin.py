"""The ``signin`` and ``signout`` commands: keep a profile's sign-in, and end it."""

from contextlib import contextmanager
from typing import TYPE_CHECKING, Final

import segno
from rich.console import Console
from rich.live import Live
from rich.text import Text

from steam_manager.actions.signin import (
    APPROVE,
    CODE,
    LEFT_BEHIND,
    OR_APPROVED,
    SCAN,
    SIGNED_IN,
    confirmations,
    owned,
    pasted_token,
    ready,
    sign_out,
)
from steam_manager.cli.common import fail, typed
from steam_manager.credentials import CredentialStoreError, SignIn, keep, remember
from steam_manager.profiles import read_settings
from steam_manager.steam.client import Logon, SteamClient
from steam_manager.steam.signin import (
    Approval,
    SignInError,
    begin_password,
    begin_qr,
    poll_password,
    poll_qr,
    submit_code,
)
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from cyclopts import App

    from steam_manager.actions.context import Context

__all__ = ["code_display", "code_lines", "register"]

PROMPT: Final = "Token (the value of store.steampowered.com's steamLoginSecure cookie): "
"""What a pasted sign-in asks of the user."""
ACCOUNT: Final = "Steam account name: "
"""What a password sign-in asks first, shown as typed."""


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


async def _end_previous(context: Context, steamid: int) -> None:
    """
    End the sign-in a new one replaces, so that none is left working out of reach.

    :param context: What the command runs with.
    :param steamid: The profile's SteamID64.
    :raise SignInError: When Steam didn't end it, or can't be asked to: it is then kept.
    :raise CredentialStoreError: When the store fails.
    """
    if (said := await sign_out(context, steamid)) == LEFT_BEHIND:
        print(said)


async def _scanned(client: SteamClient, console: Console) -> Approval:
    """
    Sign in by a QR code the account's owner scans and approves, waiting until they do.

    :param client: Talks to Steam.
    :param console: Where the code shows.
    :return: What the approval gives.
    :raise SignInError: When Steam ended the sign-in.
    """
    challenge = await begin_qr(client)
    print(SCAN)
    with code_display(console) as show:
        show(challenge.url)
        approval = Approval()
        while not approval.refresh_token:
            approval = await poll_qr(client, challenge)
            if approval.challenge is not None:
                challenge = approval.challenge
                show(challenge.url)
    return approval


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


async def _typed(context: Context, client: SteamClient, steamid: int) -> Approval:
    """
    Sign in by account name and password, waiting until Steam Guard confirms it.

    The sign-in the profile had is ended once Steam accepts the password and asks for a
    confirmation this can give, so a mistyped password keeps it.

    :param context: What the command runs with.
    :param client: Talks to Steam.
    :param steamid: The profile's SteamID64.
    :return: What the approval gives.
    :raise SignInError: When nothing was typed, Steam refused the sign-in or a code, the name is
        another account's, or Steam asks for a confirmation this can't give, or none.
    :raise FetchError: When Steam can't be reached.
    :raise CredentialStoreError: When the store fails as the earlier sign-in ends.
    """
    name = _asked(ACCOUNT, "account name")
    if not (password := context.read_secret("Password: ")):
        message = "no password was given"
        raise SignInError(message)
    challenge = await begin_password(client, account_name=name, password=password)
    guard, approval = confirmations(challenge, steamid)
    await _end_previous(context, steamid)
    if guard is not None:
        # Offered an approval too, the app asks for it while this asks for the code (seen on
        # 2026-12-07): Enter once it is given waits for it.
        prompt = f"{CODE[guard]}{OR_APPROVED[approval] if approval is not None else ''}: "
        while code := _asked(prompt, "code", empty=approval is not None).upper():
            if await submit_code(client, challenge, code, guard):
                break
            print("Steam refused that code; try again.")
    elif approval is not None:
        print(APPROVE[approval])
    brought = Approval()
    while not brought.refresh_token:
        brought = await poll_password(client, challenge)
    return brought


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
        context = self._context
        steamid = read_settings(context.profile(profile)).steamid
        store = context.credentials()
        try:
            machine = ready(store, steamid)
            if token:
                pasted = pasted_token(context.read_secret(PROMPT), steamid, now=context.now())
                await _end_previous(context, steamid)
                remember(store, steamid, SignIn(pasted, renewable=False))
            else:
                if not password:
                    await _end_previous(context, steamid)
                async with context.connect() as transport:
                    # ponytail: sign_out opens a second transport meanwhile; pass this one in if
                    # pacing the two ever matters.
                    async with SteamClient(transport) as client:
                        if password:
                            approval = await _typed(context, client, steamid)
                        else:
                            approval = await _scanned(client, Console(_environ=context.environ))
                    logon = Logon(steamid, approval.refresh_token, machine, approval.account_name)
                    await owned(transport, logon)
                    await keep(transport, store, logon)
        except (CredentialStoreError, SignInError, FetchError) as error:
            return fail(str(error))
        print(SIGNED_IN)
        return 0

    async def signout(self, *, profile: str | None = None) -> int:
        """
        Sign a profile out: end its sign-in at Steam, then forget it.

        :param profile: The profile's SteamID; the only one when there is one.
        :return: The exit code.
        """
        steamid = read_settings(self._context.profile(profile)).steamid
        try:
            said = await sign_out(self._context, steamid)
        except (CredentialStoreError, SignInError) as error:
            return fail(str(error))
        print(said)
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
