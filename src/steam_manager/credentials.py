"""Keep a profile's sign-in and keys in the system's credential store, and nowhere else."""

import json
import logging
import secrets
from contextlib import nullcontext
from dataclasses import dataclass, field, replace
from datetime import timedelta
from functools import partial
from http import HTTPStatus
from typing import TYPE_CHECKING, Final, Protocol

import keyring.errors
from pydantic import ValidationError

from steam_manager.cloud.google import ServiceKey
from steam_manager.igdb import TwitchApp
from steam_manager.itad import ItadKey
from steam_manager.steam.account import private_apps
from steam_manager.steam.client import Logon
from steam_manager.steam.signin import Renewal, SignInError, renew_access, revoke, token_claims
from steam_manager.transport import FetchError, RequestFailedError

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager
    from datetime import datetime

    from steam_manager.transport import Transport

__all__ = [
    "ACCESS_SERVICE",
    "CELL_SERVICE",
    "GOOGLE_SERVICE",
    "IGDB_SERVICE",
    "ITAD_SERVICE",
    "MACHINE_SERVICE",
    "NOTION_SERVICE",
    "SERVICE",
    "CredentialStoreError",
    "Credentials",
    "DamagedGoogleKeyError",
    "DamagedItadKeyError",
    "DamagedSignInError",
    "DamagedTwitchAppError",
    "NoCredentialStoreError",
    "SignIn",
    "access_token",
    "check_token",
    "forget",
    "forget_google_key",
    "forget_itad_key",
    "forget_machine_id",
    "forget_notion_token",
    "forget_twitch_app",
    "keep",
    "kept_logon",
    "machine_id",
    "recall",
    "recall_google_key",
    "recall_itad_key",
    "recall_notion_token",
    "recall_twitch_app",
    "remember",
    "remember_google_key",
    "remember_itad_key",
    "remember_notion_token",
    "remember_twitch_app",
]

SERVICE: Final = "steam-manager"
"""The service every sign-in belongs to; its user name is the profile's SteamID64."""
MACHINE_SERVICE: Final = "steam-manager-machine"
"""The service every machine ID belongs to; its user name is the profile's SteamID64."""
CELL_SERVICE: Final = "steam-manager-cell"
"""The service every cell ID belongs to; its user name is the profile's SteamID64."""
ACCESS_SERVICE: Final = "steam-manager-access"
"""The service every kept access token belongs to; its user name is the profile's SteamID64."""
IGDB_SERVICE: Final = "steam-manager-igdb"
"""The service every Twitch app belongs to; its user name is the profile's SteamID64."""
ITAD_SERVICE: Final = "steam-manager-itad"
"""The service every IsThereAnyDeal key belongs to; its user name is the profile's SteamID64."""
NOTION_SERVICE: Final = "steam-manager-notion"
"""The service every Notion token belongs to; its user name is the profile's SteamID64."""
GOOGLE_SERVICE: Final = "steam-manager-google"
"""The service each service account's key belongs to, in parts named ``<SteamID64>:<number>``."""
_ACCESS: Final = "an access token"
_MACHINE_ID: Final = "a machine ID"
_CELL_ID: Final = "a cell ID"
_TWITCH_APP: Final = "a Twitch app"
_ITAD_KEY: Final = "an IsThereAnyDeal key"
_NOTION: Final = "a Notion token"
_GOOGLE: Final = "a service account's key"
_PART: Final = 1280
"""The most characters an entry holds: Windows keeps 2,560 bytes, and keyring writes UTF-16."""
_LASTS: Final = timedelta(hours=6)
"""How long a kept access token must still last to serve: longer than a run needs one."""

_LOGGER: Final = logging.getLogger(__name__)


class Credentials(Protocol):
    """A credential store, as keyring's backends are."""

    def get_password(self, service: str, username: str) -> str | None:
        """
        Read an entry.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :return: Its secret, or ``None`` when there is none.
        """

    def set_password(self, service: str, username: str, password: str) -> None:
        """
        Write an entry, replacing any.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        :param password: Its secret.
        """

    def delete_password(self, service: str, username: str) -> None:
        """
        Delete an entry.

        :param service: The service it belongs to.
        :param username: The user it belongs to.
        """


class CredentialStoreError(Exception):
    """The credential store is missing or failed; the message never quotes it."""


class NoCredentialStoreError(CredentialStoreError):
    """The system has no credential store, so no sign-in can have been kept in it."""


class DamagedSignInError(CredentialStoreError):
    """A profile's entry in the store isn't a sign-in as this program keeps one."""

    def __init__(self, steamid: int) -> None:
        """
        Name the profile whose entry is damaged, never quoting the entry: it can hold a token.

        :param steamid: The profile's SteamID64.
        """
        super().__init__(f"the sign-in kept for {steamid} is damaged: run steam-manager signout")


class DamagedTwitchAppError(CredentialStoreError):
    """A profile's Twitch app in the store isn't one as this program keeps it."""

    def __init__(self, steamid: int) -> None:
        """
        Name the profile whose entry is damaged, never quoting the entry: it can hold a secret.

        :param steamid: The profile's SteamID64.
        """
        super().__init__(
            f"the Twitch app kept for {steamid} is damaged: run steam-manager igdb keep"
        )


class DamagedGoogleKeyError(CredentialStoreError):
    """A profile's service account's key in the store isn't one as this program keeps it."""

    def __init__(self, steamid: int) -> None:
        """
        Name the profile whose entry is damaged, never quoting the entry: it holds a private key.

        :param steamid: The profile's SteamID64.
        """
        super().__init__(
            f"the service account's key kept for {steamid} is damaged: run steam-manager google "
            "keep <key file>"
        )


class DamagedItadKeyError(CredentialStoreError):
    """A profile's IsThereAnyDeal key in the store is blank, so no key at all."""

    def __init__(self, steamid: int) -> None:
        """
        Name the profile whose entry is damaged.

        :param steamid: The profile's SteamID64.
        """
        super().__init__(
            f"the IsThereAnyDeal key kept for {steamid} is damaged: run steam-manager itad keep"
        )


@dataclass(frozen=True, slots=True)
class SignIn:
    """What a profile keeps of its sign-in."""

    token: str = field(repr=False)
    """A refresh token from a QR or password sign-in, or a pasted access token."""
    renewable: bool
    """Whether the token is a refresh token, which buys access tokens until it expires."""
    account_name: str = field(default="", repr=False)
    """The name the account signs in with, which its logons send; empty for a pasted token."""

    @property
    def old(self) -> bool:
        """
        Whether an earlier version made it, as the mobile app, or it isn't a token at all.

        One without the account's name is an earlier version's too. Such a sign-in is never sent
        to Steam again.
        """
        if not self.renewable:
            return False
        try:
            return not self.account_name or "client" not in token_claims(self.token).audience
        except SignInError:
            return True


def _using[T](attempt: Callable[[], T], keeps: str = "a sign-in") -> T:
    """
    Run a request to the credential store, turning its failures into one error.

    :param attempt: The request.
    :param keeps: What the store would keep, named when there is none.
    :return: What it returned.
    :raise NoCredentialStoreError: When the system has no store.
    :raise CredentialStoreError: When the store failed.
    """
    try:
        return attempt()
    except keyring.errors.NoKeyringError:
        message = (
            f"this system has no credential store steam-manager can use, so it can't keep {keeps}"
        )
        raise NoCredentialStoreError(message) from None
    # Any error: a backend can raise its own, unwrapped by keyring, such as Windows'
    # pywintypes.error with no logon session (OpenSSH, a scheduled task).
    except Exception as error:  # noqa: BLE001  # a store's failure of any kind is one error
        # Only the kind: the store's own message could quote what it was given.
        message = f"the system's credential store failed ({type(error).__name__})"
    raise CredentialStoreError(message) from None


def _forget(store: Credentials, service: str, steamid: int, keeps: str) -> bool:
    """
    Delete a profile's entry of one service.

    :param store: The credential store.
    :param service: The service.
    :param steamid: The profile's SteamID64.
    :param keeps: What the entry is, named when there is no store.
    :return: Whether there was one, damaged or not.
    """
    if _using(lambda: store.get_password(service, str(steamid)), keeps) is None:
        return False
    _using(lambda: store.delete_password(service, str(steamid)), keeps)
    return True


def remember(store: Credentials, steamid: int, sign_in: SignIn) -> None:
    """
    Keep a profile's sign-in, replacing any it had, whose access token is dropped.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param sign_in: The sign-in.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    _forget(store, ACCESS_SERVICE, steamid, "a sign-in")
    entry = json.dumps(
        {
            "token": sign_in.token,
            "renewable": sign_in.renewable,
            "account_name": sign_in.account_name,
        }
    )
    _using(lambda: store.set_password(SERVICE, str(steamid), entry))


def recall(store: Credentials, steamid: int) -> SignIn | None:
    """
    Read a profile's sign-in.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The sign-in, or ``None`` when the profile has none.
    :raise DamagedSignInError: When its entry isn't a sign-in as this program keeps one.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    entry = _using(lambda: store.get_password(SERVICE, str(steamid)))
    if entry is None:
        return None
    try:
        kept = json.loads(entry)
        token, renewable = kept["token"], kept["renewable"]
        account_name = kept.get("account_name", "")  # an earlier version kept none
    except ValueError, TypeError, KeyError:
        raise DamagedSignInError(steamid) from None
    if not (isinstance(token, str) and isinstance(renewable, bool)):
        raise DamagedSignInError(steamid)
    if not isinstance(account_name, str):
        raise DamagedSignInError(steamid)
    return SignIn(token, renewable=renewable, account_name=account_name)


def forget(store: Credentials, steamid: int) -> bool:
    """
    Forget a profile's sign-in, and the access token kept beside it.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: Whether it had one, damaged or not.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    _forget(store, ACCESS_SERVICE, steamid, "a sign-in")
    return _forget(store, SERVICE, steamid, "a sign-in")


def machine_id(store: Credentials, steamid: int) -> str:
    """
    Read what tells this computer apart from the account's others at Steam, or make it once.

    It outlives a sign-out: the next sign-in is from the same computer.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The machine ID, 32 random characters.
    :raise CredentialStoreError: When the store is missing or failed, such as at keeping a new one.
    """
    kept = _using(lambda: store.get_password(MACHINE_SERVICE, str(steamid)), _MACHINE_ID)
    if kept:
        return kept
    made = secrets.token_hex(16)
    _using(lambda: store.set_password(MACHINE_SERVICE, str(steamid), made), _MACHINE_ID)
    return made


def forget_machine_id(store: Credentials, steamid: int) -> bool:
    """
    Forget a profile's machine ID, and the cell ID kept beside it, as its removal does.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: Whether it had a machine ID.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    _forget(store, CELL_SERVICE, steamid, _CELL_ID)
    return _forget(store, MACHINE_SERVICE, steamid, _MACHINE_ID)


def _cell_id(store: Credentials, steamid: int) -> int:
    """
    Read the cell ID Steam last gave a profile's logon.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The cell ID; 0 before Steam gave one, or when the entry isn't one a logon can name.
    """
    kept = _using(lambda: store.get_password(CELL_SERVICE, str(steamid)), _CELL_ID) or ""
    return int(kept) if kept.isdecimal() and int(kept) < 2**32 else 0  # a uint32


def kept_logon(store: Credentials, steamid: int, sign_in: SignIn) -> Logon:
    """
    Make the logon of a profile's sign-in, from this computer as Steam last saw it.

    :param store: The credential store, which keeps the machine ID and the cell ID.
    :param steamid: The profile's SteamID64.
    :param sign_in: The profile's sign-in.
    :return: The logon.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    return Logon(
        steamid,
        sign_in.token,
        machine_id(store, steamid),
        sign_in.account_name,
        _cell_id(store, steamid),
    )


def remember_twitch_app(store: Credentials, steamid: int, app: TwitchApp) -> None:
    """
    Keep a profile's Twitch app, replacing any it had.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param app: The Twitch app.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    entry = json.dumps({"client_id": app.client_id, "client_secret": app.client_secret})
    _using(lambda: store.set_password(IGDB_SERVICE, str(steamid), entry), _TWITCH_APP)


def recall_twitch_app(store: Credentials, steamid: int) -> TwitchApp | None:
    """
    Read a profile's Twitch app.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The Twitch app, or ``None`` when the profile keeps none.
    :raise DamagedTwitchAppError: When its entry isn't a Twitch app as this program keeps one.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    entry = _using(lambda: store.get_password(IGDB_SERVICE, str(steamid)), _TWITCH_APP)
    if entry is None:
        return None
    try:
        kept = json.loads(entry)
        client_id, client_secret = kept["client_id"], kept["client_secret"]
    except ValueError, TypeError, KeyError:
        raise DamagedTwitchAppError(steamid) from None
    # Blank, as a hand edit can leave them, is no Twitch app's client ID or secret.
    if not (isinstance(client_id, str) and isinstance(client_secret, str)):
        raise DamagedTwitchAppError(steamid)
    if not (client_id.strip() and client_secret.strip()):
        raise DamagedTwitchAppError(steamid)
    return TwitchApp(client_id, client_secret)


def forget_twitch_app(store: Credentials, steamid: int) -> bool:
    """
    Forget a profile's Twitch app, which turns IGDB off for it.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: Whether it had one, damaged or not.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    return _forget(store, IGDB_SERVICE, steamid, _TWITCH_APP)


def remember_itad_key(store: Credentials, steamid: int, key: ItadKey) -> None:
    """
    Keep a profile's IsThereAnyDeal key, replacing any it had.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param key: The key.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    _using(lambda: store.set_password(ITAD_SERVICE, str(steamid), key.key), _ITAD_KEY)


def recall_itad_key(store: Credentials, steamid: int) -> ItadKey | None:
    """
    Read a profile's IsThereAnyDeal key.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The key, or ``None`` when the profile keeps none.
    :raise DamagedItadKeyError: When its entry is blank, as a hand edit can leave it.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    entry = _using(lambda: store.get_password(ITAD_SERVICE, str(steamid)), _ITAD_KEY)
    if entry is None:
        return None
    if not entry.strip():
        raise DamagedItadKeyError(steamid)
    return ItadKey(entry)


def forget_itad_key(store: Credentials, steamid: int) -> bool:
    """
    Forget a profile's IsThereAnyDeal key.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: Whether it had one, damaged or not.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    return _forget(store, ITAD_SERVICE, steamid, _ITAD_KEY)


def remember_notion_token(store: Credentials, steamid: int, token: str) -> None:
    """
    Keep a profile's Notion token, replacing any it had.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param token: The token.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    _using(lambda: store.set_password(NOTION_SERVICE, str(steamid), token), _NOTION)


def recall_notion_token(store: Credentials, steamid: int) -> str | None:
    """
    Read a profile's Notion token.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The token, or ``None`` when the profile keeps none, or a blank one, as a hand edit
        can leave it.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    entry = _using(lambda: store.get_password(NOTION_SERVICE, str(steamid)), _NOTION)
    return (entry or "").strip() or None


def forget_notion_token(store: Credentials, steamid: int) -> bool:
    """
    Forget a profile's Notion token, which Notion accepts until its owner revokes it there.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: Whether it had one, blank or not.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    return _forget(store, NOTION_SERVICE, steamid, _NOTION)


def _forget_parts(store: Credentials, steamid: int, first: int = 1) -> bool:
    """
    Delete a profile's parts of its service account's key, from one on.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param first: The number of the first part to delete.
    :return: Whether there was one.
    """
    number = first
    while _using(partial(store.get_password, GOOGLE_SERVICE, f"{steamid}:{number}"), _GOOGLE):
        _using(partial(store.delete_password, GOOGLE_SERVICE, f"{steamid}:{number}"), _GOOGLE)
        number += 1
    return number > first


def remember_google_key(store: Credentials, steamid: int, key: ServiceKey) -> None:
    """
    Keep a profile's service account's key, replacing any it had.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param key: The key.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    entry = json.dumps(
        {
            "client_email": key.client_email,
            "private_key": key.private_key.get_secret_value(),
            "private_key_id": key.private_key_id,
        }
    )
    parts = [entry[start : start + _PART] for start in range(0, len(entry), _PART)]
    for number, part in enumerate(parts, 1):
        _using(partial(store.set_password, GOOGLE_SERVICE, f"{steamid}:{number}", part), _GOOGLE)
    _forget_parts(store, steamid, len(parts) + 1)


def recall_google_key(store: Credentials, steamid: int) -> ServiceKey | None:
    """
    Read a profile's service account's key.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: The key, or ``None`` when the profile keeps none.
    :raise DamagedGoogleKeyError: When its parts aren't a key as this program keeps one.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    parts: list[str] = []
    while part := _using(
        partial(store.get_password, GOOGLE_SERVICE, f"{steamid}:{len(parts) + 1}"), _GOOGLE
    ):
        parts.append(part)
    if not parts:
        return None
    try:
        return ServiceKey.model_validate_json("".join(parts))
    except ValidationError:
        raise DamagedGoogleKeyError(steamid) from None


def forget_google_key(store: Credentials, steamid: int) -> bool:
    """
    Forget a profile's service account's key, which Google accepts until it is deleted there.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :return: Whether it had one, damaged or not.
    :raise CredentialStoreError: When the store is missing or failed.
    """
    return _forget_parts(store, steamid)


async def keep(
    transport: Transport,
    store: Credentials,
    logon: Logon,
    *,
    replaces: SignIn | None = None,
) -> bool:
    """
    Keep a refresh token Steam just gave, or end it at Steam when it can't be kept.

    :param transport: Reaches Steam, for the revocation.
    :param store: The credential store.
    :param logon: The profile's account, with the refresh token.
    :param replaces: The sign-in it replaces, if any. Once the store holds another, or none, a
        command signed the profile in again, or out, and the refresh token is ended.
    :return: Whether it was kept.
    :raise CredentialStoreError: When the store failed, or Steam didn't end a refresh token not
        kept; it says whether the sign-in was ended.
    """
    failure: CredentialStoreError | None = None
    try:
        # ponytail: no lock, so a command that writes between this read and the write is undone.
        if replaces is None or recall(store, logon.steamid) == replaces:
            sign_in = SignIn(logon.refresh_token, renewable=True, account_name=logon.account_name)
            remember(store, logon.steamid, sign_in)
            return True
    except CredentialStoreError as error:
        failure = error
    try:
        await revoke(transport, logon)
    except SignInError, FetchError:
        message = (
            f"{failure or 'the profile was signed out, or in again, meanwhile'}; ending the "
            "sign-in at Steam failed: remove steam-manager from the account's authorized devices"
        )
        raise CredentialStoreError(message) from None
    if failure is not None:
        # Never a NoCredentialStoreError: a sign-in there was, and it is lost.
        message = f"{failure}; the sign-in was ended at Steam"
        raise CredentialStoreError(message) from None
    return False


def check_token(token: str, steamid: int, *, now: datetime) -> None:
    """
    Check that a pasted token can serve a profile: it is its account's, and hasn't expired.

    :param token: The token.
    :param steamid: The profile's SteamID64.
    :param now: The current time, in UTC.
    :raise SignInError: When it isn't a token, or is another account's, or expired.
    """
    claims = token_claims(token)
    if claims.steamid != steamid:
        message = f"the token belongs to account {claims.steamid}, not this profile's {steamid}"
        raise SignInError(message)
    if claims.expires <= now:
        message = f"the token expired at {claims.expires:%Y-%m-%d %H:%M} UTC: copy a new one"
        raise SignInError(message)


def _keep_renewal(store: Credentials, steamid: int, renewal: Renewal, sign_in: SignIn) -> None:
    """
    Keep a renewal's access token, for the day it lasts, and its cell ID, for the next logon.

    The run goes on without one the store refuses, and the other is kept all the same.

    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param renewal: The renewal.
    :param sign_in: The sign-in it renewed. Once the store holds another, or none, a command
        signed the profile in again, or out, and nothing is kept.
    """
    for service, entry, loss in (
        (
            ACCESS_SERVICE,
            renewal.access_token,
            "the access token can't be kept, so the next command logs on to Steam again",
        ),
        (
            CELL_SERVICE,
            str(renewal.cell_id),
            "the cell ID can't be kept, so the next logon names an earlier one",
        ),
    ):
        try:
            if recall(store, steamid) == sign_in:
                _using(partial(store.set_password, service, str(steamid), entry))
        except CredentialStoreError as error:
            _LOGGER.warning("%s: %s", loss, error)


async def _kept_access(
    transport: Transport, store: Credentials, steamid: int, *, now: datetime
) -> str | None:
    """
    Read the access token an earlier renewal gave, once Steam says that it still takes it.

    :param transport: Asks Steam.
    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param now: The current time, in UTC.
    :return: The token, or ``None`` when none is kept that can serve.
    :raise FetchError: When Steam doesn't answer, which says nothing about the token.
    """
    token = _using(lambda: store.get_password(ACCESS_SERVICE, str(steamid)), _ACCESS)
    if token is None:
        return None
    try:
        check_token(token, steamid, now=now + _LASTS)
        await private_apps(transport, steamid, token)
    except SignInError:
        return None
    except RequestFailedError as error:
        if error.status in {HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN}:
            return None
        raise
    return token


async def access_token(
    transport: Transport,
    store: Credentials,
    steamid: int,
    *,
    now: datetime,
    renewing: Callable[[], AbstractContextManager[object]] = nullcontext,
    renewed: Callable[[Renewal], object] = lambda _renewal: None,
) -> str | None:
    """
    Get an access token for a profile's sync, from its sign-in.

    A renewal is a logon, and gives a token that lasts a day: it is kept, and serves until its
    last hours. A renewal lets Steam replace the refresh token too, and keeps the new one: without
    it, the sign-in would end about seven months after it was made. A sign-in an earlier version
    made is never used: nothing is sent.

    :param transport: Reaches Steam, to ask about the kept token or for the renewal.
    :param store: The credential store.
    :param steamid: The profile's SteamID64.
    :param now: The current time, in UTC.
    :param renewing: Gives the block a renewal runs in, as a progress shows it.
    :param renewed: Told what a renewal brought, the licenses among it, once its token is kept.
    :return: The access token, or ``None`` when the profile isn't signed in.
    :raise CredentialStoreError: When the store is missing or failed, such as at keeping a new
        refresh token, which is then ended at Steam.
    :raise SignInError: When Steam no longer accepts the sign-in, or an earlier version made it,
        or a pasted token can't serve.
    :raise FetchError: When Steam doesn't answer, refuses for now, or has locked the account; the
        sign-in is kept.
    """
    while (sign_in := recall(store, steamid)) is not None and sign_in.renewable:
        if sign_in.old:
            message = (
                "the sign-in kept is an earlier version's, which steam-manager no longer uses"
            )
            raise SignInError(message)
        kept = await _kept_access(transport, store, steamid, now=now)
        if kept is not None:
            return kept
        logon = kept_logon(store, steamid, sign_in)
        with renewing():
            renewal = await renew_access(transport, logon, replace=True)
            new = renewal.refresh_token or sign_in.token
            logon = replace(logon, refresh_token=new, cell_id=renewal.cell_id)
            if new == sign_in.token or await keep(transport, store, logon, replaces=sign_in):
                _keep_renewal(store, steamid, renewal, replace(sign_in, token=new))
                renewed(renewal)
                return renewal.access_token
        # Another command signed the profile out, or in again, meanwhile: look again.
    if sign_in is None:
        return None
    check_token(sign_in.token, steamid, now=now)
    return sign_in.token
