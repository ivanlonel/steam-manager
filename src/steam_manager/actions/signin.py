"""Signing a profile in and out, for the commands and the server."""

from typing import TYPE_CHECKING, Final
from urllib.parse import unquote

from steam_manager.credentials import DamagedSignInError, check_token, forget, recall
from steam_manager.steam.signin import Guard, SignInError, revoke, token_claims
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from datetime import datetime

    from steam_manager.actions.context import Context
    from steam_manager.steam.signin import PasswordChallenge
    from steam_manager.transport import Transport

__all__ = [
    "APPROVE",
    "CODE",
    "OR_APPROVED",
    "SCAN",
    "SIGNED_IN",
    "confirmations",
    "discard",
    "owned",
    "pasted_token",
    "sign_out",
]

SCAN: Final = (
    "Scan this code with the Steam Mobile App (Steam Guard, then the QR icon) and approve."
)
"""What a QR sign-in asks of the user."""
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
SIGNED_IN: Final = "Signed in; the sign-in is kept in the system's credential store."
"""What a sign-in says once it is kept."""


async def sign_out(context: Context, steamid: int) -> bool:
    """
    End a profile's sign-in at Steam, then forget it.

    A pasted token is only forgotten: it can't be revoked from here, and expires within a day.

    :param context: What the command or the server runs with.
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


def confirmations(challenge: PasswordChallenge, steamid: int) -> tuple[Guard | None, Guard | None]:
    """
    Choose how a password sign-in is confirmed: the code to ask for, and the approval to wait for.

    :param challenge: What Steam answered the account name and password with.
    :param steamid: The profile's SteamID64.
    :return: The kind of code to ask for, and the approval Steam takes instead, each the first
        :data:`CODE` or :data:`APPROVE` lists, or ``None``; both ``None`` when there is
        nothing to confirm.
    :raise SignInError: When the name is another account's, or Steam offers no confirmation, or
        only ones this can't give.
    """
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
    return next(iter(codes), None), next(iter(approvals), None)


def pasted_token(text: str, steamid: int, *, now: datetime) -> str:
    """
    Read the token in a pasted ``steamLoginSecure`` cookie, and check it can serve the profile.

    :param text: The cookie's value, ``<steamid>||<token>``, URL-encoded or not, or a bare token.
    :param steamid: The profile's SteamID64.
    :param now: The current time, in UTC.
    :return: The token.
    :raise SignInError: When it isn't a token, or is another account's, or expired.
    """
    token = unquote(text.strip()).rpartition("||")[2]
    check_token(token, steamid, now=now)
    return token


async def discard(transport: Transport, refresh: str, steamid: int, *, why: str) -> None:
    """
    End at Steam a new sign-in that isn't kept.

    :param transport: Talks to Steam.
    :param refresh: The sign-in's refresh token.
    :param steamid: Its account's SteamID64.
    :param why: Why it isn't kept, beginning the error.
    :raise SignInError: When Steam didn't end it, or didn't answer; it says how to end it.
    """
    try:
        await revoke(transport, refresh_token=refresh, steamid=steamid)
    except (SignInError, FetchError) as error:
        message = (
            f"{why}, and ending its sign-in failed ({error}): remove steam-manager from "
            "that account's authorized devices on Steam"
        )
        raise SignInError(message) from error


async def owned(transport: Transport, refresh: str, steamid: int) -> str:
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
        await discard(transport, refresh, owner, why=wrong)
        message = f"{wrong}: nothing was kept"
        raise SignInError(message)
    return refresh
