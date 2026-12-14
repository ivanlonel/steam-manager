"""Ending a profile's sign-in, for the commands and the server."""

from typing import TYPE_CHECKING

from steam_manager.credentials import DamagedSignInError, forget, recall
from steam_manager.steam.signin import SignInError, revoke

if TYPE_CHECKING:
    from steam_manager.actions.context import Context

__all__ = ["sign_out"]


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
