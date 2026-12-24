"""Keep a profile's Twitch app, keys and tokens, each checked first by the service it serves."""

from contextlib import suppress
from typing import TYPE_CHECKING

from steam_manager.cloud.google import access_token, read_key
from steam_manager.cloud.model import CloudError
from steam_manager.cloud.notion import Notion
from steam_manager.credentials import (
    DamagedGoogleKeyError,
    DamagedItadKeyError,
    DamagedTwitchAppError,
    recall_google_key,
    recall_itad_key,
    recall_notion_token,
    recall_twitch_app,
    remember_google_key,
    remember_itad_key,
    remember_notion_token,
    remember_twitch_app,
)
from steam_manager.igdb import TwitchApp, TwitchRefusedError, app_token, revoke_token
from steam_manager.itad import ItadKey, ItadRefusedError, ItadUncheckedError, check_key
from steam_manager.transport import FetchError

if TYPE_CHECKING:
    from steam_manager.actions.context import Context
    from steam_manager.credentials import Credentials

__all__ = [
    "KeyRefusedError",
    "check_client_id",
    "google_key_store",
    "itad_key_store",
    "keep_google_key",
    "keep_itad_key",
    "keep_notion_token",
    "keep_twitch_app",
    "notion_token_store",
    "twitch_app_store",
]


class KeyRefusedError(Exception):
    """A Twitch app, a key or a token wasn't kept: it says why, never what it was."""


def _printable(text: str, named: str) -> None:
    """
    Refuse text an HTTP header can't carry: httpx2 sends headers as ASCII.

    :param text: The client ID, the key or the token.
    :param named: What it is, for the message.
    :raise KeyRefusedError: When it holds a character that isn't printable ASCII.
    """
    if not (text.isascii() and text.isprintable()):
        message = (
            f"the {named} holds a character that isn't printable ASCII, as a file saved as "
            "UTF-16 or with a byte order mark does: nothing was kept"
        )
        raise KeyRefusedError(message)


def twitch_app_store(context: Context, steamid: int) -> Credentials:
    """
    Open the credential store, failing unless it can keep the profile's Twitch app.

    A damaged entry passes: keeping a Twitch app again is how it is replaced.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :return: The store.
    :raise CredentialStoreError: When there is no store, or it can't be read.
    """
    store = context.credentials()
    with suppress(DamagedTwitchAppError):
        recall_twitch_app(store, steamid)
    return store


def check_client_id(client_id: str) -> None:
    """
    Refuse a client ID that is empty, or that the header each IGDB request sends it in can't carry.

    :param client_id: The client ID, without surrounding spaces.
    :raise KeyRefusedError: When it is refused.
    """
    if not client_id:
        message = "no client ID was given"
        raise KeyRefusedError(message)
    _printable(client_id, "client ID")


async def keep_twitch_app(context: Context, steamid: int, client_id: str, secret: str) -> None:
    """
    Keep the Twitch app a profile asks IGDB with, once Twitch accepts its client ID and secret.

    The token that checked them is ended once they are kept: ending it can wait out Twitch's
    retries, and an interruption then loses nothing.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :param client_id: The Twitch app's client ID.
    :param secret: Its client secret.
    :raise KeyRefusedError: When either is refused, here or by Twitch, or Twitch doesn't answer.
    :raise CredentialStoreError: When the store can't keep it.
    """
    store = twitch_app_store(context, steamid)
    check_client_id(client_id := client_id.strip())
    if not (secret := secret.strip()):
        message = "no client secret was given"
        raise KeyRefusedError(message)
    app = TwitchApp(client_id, secret)
    try:
        async with context.connect() as transport:
            token = await app_token(transport, app)
            remember_twitch_app(store, steamid, app)
            await revoke_token(transport, app, token)
    except TwitchRefusedError as error:
        message = f"{error}: nothing was kept"
        raise KeyRefusedError(message) from error
    except FetchError as error:
        message = f"Twitch didn't answer ({error}): nothing was kept"
        raise KeyRefusedError(message) from error


def itad_key_store(context: Context, steamid: int) -> Credentials:
    """
    Open the credential store, failing unless it can keep the profile's IsThereAnyDeal key.

    A damaged entry passes: keeping a key again is how it is replaced.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :return: The store.
    :raise CredentialStoreError: When there is no store, or it can't be read.
    """
    store = context.credentials()
    with suppress(DamagedItadKeyError):
        recall_itad_key(store, steamid)
    return store


async def keep_itad_key(context: Context, steamid: int, key: str) -> None:
    """
    Keep the key a profile asks IsThereAnyDeal with, once IsThereAnyDeal accepts it.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :param key: The key.
    :raise KeyRefusedError: When it is refused, here or by IsThereAnyDeal, or IsThereAnyDeal
        doesn't answer.
    :raise CredentialStoreError: When the store can't keep it.
    """
    store = itad_key_store(context, steamid)
    if not (key := key.strip()):
        message = "no key was given"
        raise KeyRefusedError(message)
    _printable(key, "key")
    checked = ItadKey(key)
    try:
        async with context.connect() as transport:
            await check_key(transport, checked)
    except (ItadRefusedError, ItadUncheckedError) as error:
        message = f"{error}: nothing was kept"
        raise KeyRefusedError(message) from error
    except FetchError as error:
        message = f"IsThereAnyDeal didn't answer ({error}): nothing was kept"
        raise KeyRefusedError(message) from error
    remember_itad_key(store, steamid, checked)


def notion_token_store(context: Context, steamid: int) -> Credentials:
    """
    Open the credential store, failing unless it can keep the profile's Notion token.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :return: The store.
    :raise CredentialStoreError: When there is no store, or it can't be read.
    """
    store = context.credentials()
    recall_notion_token(store, steamid)
    return store


async def keep_notion_token(context: Context, steamid: int, token: str) -> str:
    """
    Keep the token a profile reaches its cloud copies in Notion with, once Notion accepts it.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :param token: The token.
    :return: The name of the workspace it reaches, or nothing when Notion doesn't name it.
    :raise KeyRefusedError: When it is refused, here or by Notion, or Notion doesn't answer.
    :raise CredentialStoreError: When the store can't keep it.
    """
    store = notion_token_store(context, steamid)
    if not (token := token.strip()):
        message = "no token was given"
        raise KeyRefusedError(message)
    _printable(token, "token")
    try:
        async with context.connect() as transport:
            workspace = await Notion(transport, token).owner()
    except CloudError as error:
        message = f"{error}: nothing was kept"
        raise KeyRefusedError(message) from error
    except FetchError as error:
        message = f"Notion didn't answer ({error}): nothing was kept"
        raise KeyRefusedError(message) from error
    remember_notion_token(store, steamid, token)
    return workspace


def google_key_store(context: Context, steamid: int) -> Credentials:
    """
    Open the credential store, failing unless it can keep the profile's service account's key.

    A damaged entry passes: keeping a key again is how it is replaced.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :return: The store.
    :raise CredentialStoreError: When there is no store, or it can't be read.
    """
    store = context.credentials()
    with suppress(DamagedGoogleKeyError):
        recall_google_key(store, steamid)
    return store


async def keep_google_key(
    context: Context, steamid: int, content: str | bytes, *, named: str
) -> str:
    """
    Keep the key a profile reaches its cloud copies in Google Sheets with, once Google takes it.

    :param context: What the action runs with.
    :param steamid: The profile's SteamID64.
    :param content: What the key file the Google Cloud console downloads holds.
    :param named: What to call the file when it isn't such a key, such as its path.
    :return: The service account's email address, which each spreadsheet is shared with.
    :raise KeyRefusedError: When the file isn't a service account's key, Google refuses it, or
        Google doesn't answer.
    :raise CredentialStoreError: When the store can't keep it.
    """
    store = google_key_store(context, steamid)
    try:
        key = read_key(content, named)
    except CloudError as error:
        raise KeyRefusedError(str(error)) from error
    try:
        async with context.connect() as transport:
            await access_token(transport, key, context.now())
    except CloudError as error:
        message = f"{error}: nothing was kept"
        raise KeyRefusedError(message) from error
    except FetchError as error:
        message = f"Google didn't answer ({error}): nothing was kept"
        raise KeyRefusedError(message) from error
    remember_google_key(store, steamid, key)
    return key.client_email
