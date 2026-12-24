"""Adding and removing profiles, and what the commands and the server say about one."""

import asyncio
import shutil
from typing import TYPE_CHECKING, Final
lazy from pathlib import Path  # the docs read the annotations

from steam_manager.actions.signin import LEFT_BEHIND, sign_out
from steam_manager.credentials import (
    CredentialStoreError,
    NoCredentialStoreError,
    forget_google_key,
    forget_itad_key,
    forget_machine_id,
    forget_notion_token,
    forget_twitch_app,
    recall,
    recall_google_key,
    recall_itad_key,
    recall_notion_token,
    recall_twitch_app,
)
from steam_manager.profiles import create_profile
from steam_manager.steam.community import ProfileNotFoundError, resolve_steamid
from steam_manager.steam.signin import SignInError, token_claims
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from datetime import datetime

    from pydantic import ValidationError

    from steam_manager.actions.context import Context
    from steam_manager.credentials import Credentials
    from steam_manager.profiles import Settings

__all__ = [
    "NO_ITAD_KEY",
    "ProfileChangeError",
    "add_profile",
    "google_line",
    "igdb_line",
    "invalid",
    "itad_line",
    "notion_line",
    "remove_profile",
    "sign_in_line",
]

NO_ITAD_KEY: Final = "IsThereAnyDeal: on, but no key is kept"
"""What :func:`itad_line` says of a profile that asks IsThereAnyDeal without a key to ask with."""


def invalid(error: ValidationError) -> str:
    """
    Say which settings are wrong and why.

    :param error: The validation error.
    :return: Each failure's setting and message, such as ``home_country: Value error, …``.
    """
    return "; ".join(
        f"{'.'.join(map(str, failure['loc']))}: {failure['msg']}"
        for failure in error.errors(include_url=False, include_context=False, include_input=False)
    )


def sign_in_line(store: Credentials, steamid: int, now: datetime) -> str:
    """
    Say whether a profile is signed in, and until when.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param now: The current time, in UTC.
    :return: The line ``profile show`` prints, and the Profile page shows.
    """
    try:
        sign_in = recall(store, steamid)
    except CredentialStoreError as error:
        return f"Signed in: unknown, {error}"
    if sign_in is None:
        return "Signed in: no"
    try:
        expires = token_claims(sign_in.token).expires
    except SignInError as error:
        return f"Signed in: unknown, {error}"
    if sign_in.old:
        return "Signed in: no, an earlier version's sign-in is no longer used: sign in again"
    if not sign_in.renewable and expires <= now:
        return f"Signed in: no, the pasted token expired at {expires:%Y-%m-%d %H:%M} UTC"
    return f"Signed in: until {expires:%Y-%m-%d %H:%M} UTC"


def igdb_line(store: Credentials, steamid: int) -> str:
    """
    Say whether a profile asks IGDB: whether it keeps a Twitch app.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The line ``profile show`` prints, and the Profile page shows.
    """
    try:
        app = recall_twitch_app(store, steamid)
    except CredentialStoreError as error:
        return f"IGDB: unknown, {error}"
    return "IGDB: off" if app is None else "IGDB: on"


def itad_line(store: Credentials, settings: Settings) -> str:
    """
    Say whether a profile asks IsThereAnyDeal: whether the setting is on, and a key is kept.

    :param store: The credential store.
    :param settings: The profile's settings.
    :return: The line ``profile show`` prints, and the Profile page shows.
    """
    try:
        key = recall_itad_key(store, settings.steamid)
    except CredentialStoreError as error:
        # Off, the profile asks nothing, whether a key is kept or not.
        return "IsThereAnyDeal: off" if not settings.itad else f"IsThereAnyDeal: unknown, {error}"
    if not settings.itad:
        return "IsThereAnyDeal: off" if key is None else "IsThereAnyDeal: off, a key is kept"
    if key is None:
        return NO_ITAD_KEY
    return "IsThereAnyDeal: on"


class ProfileChangeError(Exception):
    """Adding or removing a profile failed; the message says why, and what was kept."""


async def add_profile(context: Context, account: str, settings: Settings) -> Path:
    """
    Add a profile for a Steam account, whose profile must be public.

    :param context: What the command or the server runs with.
    :param account: The account's SteamID64, its profile URL, or the name its custom URL ends in.
    :param settings: The profile's settings, already checked; their SteamID, a stand-in, is
        replaced by the account's.
    :return: The new profile's folder.
    :raise ProfileChangeError: When the account isn't found, Steam doesn't answer, or the account
        has a profile already.
    """
    try:
        async with context.connect() as transport:
            steamid = await resolve_steamid(transport, account)
        return create_profile(context.home, settings.model_copy(update={"steamid": steamid}))
    except (ProfileNotFoundError, FetchError) as error:
        raise ProfileChangeError(str(error)) from error
    except FileExistsError as error:
        message = f"the account has a profile already: {error.filename}"
        raise ProfileChangeError(message) from error


def notion_line(store: Credentials, steamid: int) -> str:
    """
    Say whether a profile keeps a Notion token.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The line ``profile show`` prints, and the Profile page shows.
    """
    try:
        token = recall_notion_token(store, steamid)
    except CredentialStoreError as error:
        return f"Notion: unknown, {error}"
    return f"Notion: {'no' if token is None else 'a'} token is kept"


def google_line(store: Credentials, steamid: int) -> str:
    """
    Say whether a profile keeps a Google service account's key, and whose.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The line ``profile show`` prints, and the Profile page shows: the account's email,
        never the key.
    """
    try:
        key = recall_google_key(store, steamid)
    except CredentialStoreError as error:
        return f"Google Sheets: unknown, {error}"
    if key is None:
        return "Google Sheets: no service account's key is kept"
    return f"Google Sheets: the key of {key.client_email} is kept"


async def remove_profile(context: Context, folder: Path) -> str:
    """
    Remove a profile: sign it out, forget its keys and tokens, delete its folder.

    :param context: What the command or the server runs with.
    :param folder: The profile's folder.
    :return: What to say: that it was removed, and what an earlier version's sign-in leaves.
    :raise ProfileChangeError: When another program holds the folder's files, or the sign-out or
        the credential store fails; the profile is kept, signed in and with its keys in the first
        case.
    """
    steamid = int(folder.name)  # named by its folder, whose settings may be what is broken
    # Moved aside first: on Windows a file another program holds open makes the move fail before
    # anything changes, instead of leaving half a profile, or one signed out with no keys.
    doomed = folder.with_name(f".{folder.name}.removing")
    try:
        await asyncio.to_thread(folder.rename, doomed)
    except OSError as error:
        reason = error.strerror or error
        message = f"can't remove {folder}: {reason}; close what has its files open"
        raise ProfileChangeError(message) from error
    said = f"Removed {folder}."
    try:
        if await sign_out(context, steamid) == LEFT_BEHIND:
            said += f" {LEFT_BEHIND}"
        forget_machine_id(context.credentials(), steamid)
        forget_twitch_app(context.credentials(), steamid)
        forget_itad_key(context.credentials(), steamid)
        forget_notion_token(context.credentials(), steamid)
        forget_google_key(context.credentials(), steamid)
    except NoCredentialStoreError:
        pass  # nowhere to keep a sign-in, a Twitch app or a key, so none to end
    except (CredentialStoreError, SignInError) as error:
        await asyncio.to_thread(doomed.rename, folder)
        message = f"{error}; {folder} was kept"
        raise ProfileChangeError(message) from error
    await asyncio.to_thread(shutil.rmtree, doomed)
    return said
