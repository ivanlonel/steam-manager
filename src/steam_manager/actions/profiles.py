"""What the commands and the server say about a profile: its sign-in, its keys, its settings."""

from typing import TYPE_CHECKING, Final

from steam_manager.credentials import (
    CredentialStoreError,
    recall,
    recall_itad_key,
    recall_twitch_app,
)
from steam_manager.steam.signin import SignInError, token_claims

if TYPE_CHECKING:
    from datetime import datetime

    from pydantic import ValidationError

    from steam_manager.credentials import Credentials
    from steam_manager.profiles import Settings

__all__ = ["NO_ITAD_KEY", "igdb_line", "invalid", "itad_line", "sign_in_line"]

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
