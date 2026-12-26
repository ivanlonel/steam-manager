"""Speak Steam's sign-in: a QR code the mobile app approves, or a password Steam Guard confirms."""

import base64
import json
import logging
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import IntEnum
from typing import TYPE_CHECKING, Final

from steam_manager.steam import _client_pb2 as pb
from steam_manager.steam.client import DEVICE_NAME, LogonRefusedError, SteamClient, os_type
from steam_manager.transport import RequestFailedError

if TYPE_CHECKING:
    from steam_manager.steam.client import Logon
    from steam_manager.transport import Transport

__all__ = [
    "INTERVAL",
    "Approval",
    "Claims",
    "Guard",
    "PasswordChallenge",
    "QrChallenge",
    "Renewal",
    "SignInError",
    "begin_password",
    "begin_qr",
    "poll_password",
    "poll_qr",
    "renew_access",
    "revoke",
    "submit_code",
    "token_claims",
]

INTERVAL: Final = 1.0
"""The least seconds to leave between two sign-in calls; polls leave what Steam asks for."""
AUTH: Final = "Authentication"
"""The service of the methods that sign in, renew a sign-in and end it."""
WEBSITE: Final = "Client"
"""What a sign-in is for, as SteamKit's Steam client says it."""
OK: Final = 1
"""The result (``EResult``) of a call Steam carried out; any other is a refusal."""
ACCEPTED_CODES: Final = frozenset({OK, 29})
"""The results of a code Steam took. 29 (DuplicateRequest) is what the spike's right code got, the
mobile app having seen the sign-in, and the poll then approved it."""
WRONG_CODES: Final = frozenset({65, 88})
"""The results of a wrong email code (65) or mobile app code (88); another may follow."""
OVER: Final = frozenset({5, 15, 26, 27, 121})
"""The results that say a sign-in is over: InvalidPassword, AccessDenied, Revoked, Expired and
InvalidSignature. ArchiSteamFarm drops its own on the first two and Expired."""
_THROTTLED: Final = 84
"""The result (RateLimitExceeded) of too many sign-in attempts."""
_REFUSALS: Final = {
    5: "Steam refused the account name or password",
    _THROTTLED: "Steam refused: too many sign-in attempts from this address; try again later",
}
"""What a refused sign-in says, by its result."""

_LOGGER: Final = logging.getLogger(__name__)


class SignInError(Exception):
    """Steam ended or refused a sign-in, or a text isn't a sign-in token; never holds a token."""


class Guard(IntEnum):
    """A way Steam Guard confirms a password sign-in (``EAuthSessionGuardType``)."""

    NONE = 1
    """Nothing to confirm: the account has no Steam Guard."""
    EMAIL_CODE = 2
    """A code Steam emails."""
    DEVICE_CODE = 3
    """A code the Steam Mobile App shows."""
    DEVICE_CONFIRMATION = 4
    """An approval in the Steam Mobile App."""
    EMAIL_CONFIRMATION = 5
    """A link Steam emails."""


@dataclass(frozen=True, slots=True)
class QrChallenge:
    """A sign-in waiting for the mobile app to scan its code and approve it."""

    client_id: int
    """Which sign-in a poll asks about; it changes whenever Steam renews the code."""
    request_id: bytes = field(repr=False)
    """Proves a poll comes from whoever began the sign-in, so it is hidden like a token."""
    url: str
    """What the QR code holds."""
    interval: float
    """The seconds Steam asks to leave between polls."""


@dataclass(frozen=True, slots=True)
class PasswordChallenge:
    """A password sign-in Steam began, waiting for Steam Guard to confirm it."""

    client_id: int
    """Which sign-in a code or a poll is about."""
    request_id: bytes = field(repr=False)
    """Proves a poll comes from whoever began the sign-in, so it is hidden like a token."""
    interval: float
    """The seconds Steam asks to leave between polls."""
    steamid: int
    """The SteamID64 of the account the name belongs to."""
    guards: frozenset[int]
    """Each confirmation Steam takes, as an ``EAuthSessionGuardType`` number; any one will do."""


@dataclass(frozen=True, slots=True)
class Approval:
    """What one poll brought: nothing yet, a renewed code, or what an approval gives."""

    refresh_token: str = field(default="", repr=False)
    """The refresh token, once the sign-in is approved; empty until then."""
    account_name: str = field(default="", repr=False)
    """The name the account signs in with, which comes with the refresh token."""
    challenge: QrChallenge | None = None
    """The challenge to show and poll from now on, when Steam renewed the code."""


@dataclass(frozen=True, slots=True)
class Renewal:
    """What renewing a sign-in brought: an access token, and at times a new refresh token."""

    access_token: str = field(repr=False)
    """The access token, which lasts a day."""
    refresh_token: str | None = field(default=None, repr=False)
    """The refresh token that replaces the one sent, when Steam gave one."""
    cell_id: int = 0
    """The cell ID its logon was answered with, for the next one to name."""
    licenses: pb.CMsgClientLicenseList | None = field(default=None, repr=False)
    """The account's licenses, which its logon brought, with their packages' access tokens."""


@dataclass(frozen=True, slots=True)
class Claims:
    """What a token says about itself."""

    steamid: int
    """The SteamID64 of the account it belongs to."""
    expires: datetime
    """When it stops working, in UTC."""
    audience: frozenset[str]
    """What it is good for: a Steam client's sign-in holds ``client``."""


def _device() -> pb.CAuthentication_DeviceDetails:
    """
    Describe this program the way the account's authorized devices list it: a Steam client.

    :return: The description.
    """
    return pb.CAuthentication_DeviceDetails(
        device_friendly_name=DEVICE_NAME,
        platform_type=1,  # EAuthTokenPlatformType: SteamClient
        os_type=os_type(),
    )


def _refused(eresult: int) -> SignInError:
    """
    Say why Steam refused to begin a sign-in, by its result alone.

    :param eresult: Steam's result.
    :return: The error, which never quotes what was typed.
    """
    return SignInError(
        f"{_REFUSALS.get(eresult, 'Steam refused the sign-in')} (EResult {eresult})"
    )


async def begin_qr(client: SteamClient) -> QrChallenge:
    """
    Begin a sign-in that the Steam mobile app approves by scanning a QR code.

    :param client: A connection nobody is logged on.
    :return: The challenge to show and poll.
    :raise SignInError: When Steam refuses, as it does an address that tried too often.
    """
    reply = await client.call(
        f"{AUTH}.BeginAuthSessionViaQR",
        pb.CAuthentication_BeginAuthSessionViaQR_Request(
            device_details=_device(), website_id=WEBSITE
        ),
        pb.CAuthentication_BeginAuthSessionViaQR_Response,
        interval=INTERVAL,
    )
    if reply.eresult != OK:
        raise _refused(reply.eresult)
    begun = reply.body
    return QrChallenge(begun.client_id, begun.request_id, begun.challenge_url, begun.interval)


async def _poll(
    client: SteamClient, challenge: QrChallenge | PasswordChallenge
) -> pb.CAuthentication_PollAuthSessionStatus_Response:
    """
    Ask once, after the challenge's interval, whether a sign-in was approved.

    :param client: The connection.
    :param challenge: The sign-in.
    :return: What Steam answered.
    :raise SignInError: When Steam ended the sign-in: declined, or not approved in time; or when
        it doesn't name the account that approved.
    """
    reply = await client.call(
        f"{AUTH}.PollAuthSessionStatus",
        pb.CAuthentication_PollAuthSessionStatus_Request(
            client_id=challenge.client_id, request_id=challenge.request_id
        ),
        pb.CAuthentication_PollAuthSessionStatus_Response,
        interval=max(challenge.interval, INTERVAL),
    )
    if reply.eresult != OK:
        message = "the sign-in wasn't approved in time"
        raise SignInError(message)
    if reply.body.refresh_token and not reply.body.account_name:
        # Every logon names its account, the one that would end this sign-in too.
        message = (
            "Steam approved the sign-in without naming its account, so it can't be used: remove "
            "steam-manager from the account's authorized devices on Steam"
        )
        raise SignInError(message)
    return reply.body


async def poll_qr(client: SteamClient, challenge: QrChallenge) -> Approval:
    """
    Ask once, after the challenge's interval, whether the sign-in was approved.

    :param client: The connection.
    :param challenge: The sign-in, as begun or as last renewed.
    :return: What the poll brought.
    :raise SignInError: When Steam ended the sign-in: declined, or not approved in time; or when
        it doesn't name the account that approved.
    """
    brought = await _poll(client, challenge)
    renewed = None
    if brought.new_challenge_url:
        renewed = QrChallenge(
            client_id=brought.new_client_id,
            request_id=challenge.request_id,
            url=brought.new_challenge_url,
            interval=challenge.interval,
        )
    return Approval(
        refresh_token=brought.refresh_token,
        account_name=brought.account_name,
        challenge=renewed,
    )


def _encrypted(password: str, modulus: str, exponent: str) -> str:
    """
    Encrypt a password with Steam's RSA key, padded by PKCS #1 v1.5 as Steam asks.

    :param password: The password.
    :param modulus: The key's modulus, in hexadecimal.
    :param exponent: The key's public exponent, in hexadecimal.
    :return: The encrypted password, in base64.
    :raise SignInError: When the password is longer than the key can carry with its padding.
    """
    # ponytail: textbook PKCS #1 v1.5 from the standard library. Only the user's own password goes
    # through it, on their own machine, so the timing of pow tells nobody else anything.
    key = int(modulus, 16)
    size = (key.bit_length() + 7) // 8
    message = password.encode()
    if len(message) > (limit := size - 11):  # PKCS #1 v1.5 pads with at least 11 bytes
        refusal = f"the password is longer than the {limit} bytes Steam's key can carry"
        raise SignInError(refusal)
    padding = bytes(secrets.choice(range(1, 256)) for _ in range(size - len(message) - 3))
    block = int.from_bytes(b"\x00\x02" + padding + b"\x00" + message)
    return base64.b64encode(pow(block, int(exponent, 16), key).to_bytes(size)).decode()


async def begin_password(
    client: SteamClient, *, account_name: str, password: str
) -> PasswordChallenge:
    """
    Begin a sign-in by account name and password, for Steam Guard to confirm.

    When Steam's answer is lost, the retry begins a second sign-in, the one that goes on: the
    first is never approved, and lapses.

    :param client: A connection nobody is logged on.
    :param account_name: The name the account signs in with.
    :param password: Its password, sent only encrypted by Steam's key.
    :return: The sign-in, waiting for its confirmation.
    :raise SignInError: When Steam refuses the account name, the password or the sign-in, or
        the password is longer than Steam's key can carry; then nothing but the key is asked.
    """
    key = await client.call(
        f"{AUTH}.GetPasswordRSAPublicKey",
        pb.CAuthentication_GetPasswordRSAPublicKey_Request(account_name=account_name),
        pb.CAuthentication_GetPasswordRSAPublicKey_Response,
        interval=INTERVAL,
    )
    if key.eresult != OK:
        raise _refused(key.eresult)
    reply = await client.call(
        f"{AUTH}.BeginAuthSessionViaCredentials",
        pb.CAuthentication_BeginAuthSessionViaCredentials_Request(
            account_name=account_name,
            encrypted_password=_encrypted(
                password, key.body.publickey_mod, key.body.publickey_exp
            ),
            encryption_timestamp=key.body.timestamp,
            persistence=1,  # ESessionPersistence: persistent
            website_id=WEBSITE,
            device_details=_device(),
        ),
        pb.CAuthentication_BeginAuthSessionViaCredentials_Response,
        interval=INTERVAL,
    )
    if reply.eresult != OK:
        raise _refused(reply.eresult)
    begun = reply.body
    return PasswordChallenge(
        client_id=begun.client_id,
        request_id=begun.request_id,
        interval=begun.interval,
        steamid=begun.steamid,
        guards=frozenset(allowed.confirmation_type for allowed in begun.allowed_confirmations),
    )


async def submit_code(
    client: SteamClient, challenge: PasswordChallenge, code: str, guard: Guard
) -> bool:
    """
    Send a Steam Guard code that confirms a password sign-in.

    :param client: The connection.
    :param challenge: The sign-in.
    :param code: The code, as the email or the mobile app gave it.
    :param guard: Which of the two gave it.
    :return: Whether Steam took it; after a wrong one, the sign-in waits for another.
    :raise SignInError: When Steam refuses it otherwise, such as for a sign-in it ended.
    """
    reply = await client.call(
        f"{AUTH}.UpdateAuthSessionWithSteamGuardCode",
        pb.CAuthentication_UpdateAuthSessionWithSteamGuardCode_Request(
            client_id=challenge.client_id,
            steamid=challenge.steamid,
            code=code,
            code_type=int(guard),
        ),
        pb.CAuthentication_UpdateAuthSessionWithSteamGuardCode_Response,
        interval=INTERVAL,
    )
    if reply.eresult in WRONG_CODES:
        return False
    if reply.eresult in ACCEPTED_CODES:
        return True
    refusal = _REFUSALS[_THROTTLED] if reply.eresult == _THROTTLED else "Steam refused the code"
    message = f"{refusal} (EResult {reply.eresult})"
    raise SignInError(message)


async def poll_password(client: SteamClient, challenge: PasswordChallenge) -> Approval:
    """
    Ask once, after the challenge's interval, whether Steam Guard confirmed a password sign-in.

    :param client: The connection.
    :param challenge: The sign-in.
    :return: What the poll brought.
    :raise SignInError: When Steam ended the sign-in: declined, or not confirmed in time; or when
        it doesn't name the account.
    """
    brought = await _poll(client, challenge)
    return Approval(refresh_token=brought.refresh_token, account_name=brought.account_name)


async def renew_access(transport: Transport, logon: Logon, *, replace: bool = False) -> Renewal:
    """
    Get a new access token with a refresh token, and let Steam replace that one if asked to.

    Steam renews a client's sign-in only over a connection it logged on. It decides when to
    replace the refresh token. The one sent then stops working, as DoctorMcKay/node-steam-session
    found, so the new one must be kept. When the answer that holds it is lost, Steam can refuse
    the old one the retry logs on with; giving up would lose the sign-in too. The sign-in of an
    account Steam has locked is neither renewed nor replaced.

    :param transport: Reaches Steam.
    :param logon: The sign-in, on this computer.
    :param replace: Whether Steam may replace the refresh token; else it stays as it is.
    :return: The access token, the new refresh token when Steam gave one, the cell ID, and the
        licenses unless Steam sent none, which a warning says.
    :raise SignInError: When Steam no longer accepts the sign-in: it expired or was revoked.
    :raise AccountLockedError: When Steam has locked the account. The sign-in may still be good.
    :raise LogonRefusedError: When Steam refuses to log on for another reason, such as too many
        attempts. The sign-in may still be good.
    :raise RequestFailedError: When Steam doesn't answer, or refuses the renewal for another
        reason.
    """
    method = f"{AUTH}.GenerateAccessTokenForApp"
    over = "Steam no longer accepts this sign-in, which expired or was revoked"
    try:
        async with SteamClient(transport, logon) as client:
            reply = await client.call(
                method,
                pb.CAuthentication_AccessToken_GenerateForApp_Request(
                    refresh_token=logon.refresh_token,
                    steamid=logon.steamid,
                    renewal_type=int(replace),  # ETokenRenewalType: 0 none, 1 allow
                ),
                pb.CAuthentication_AccessToken_GenerateForApp_Response,
                interval=INTERVAL,
            )
            licenses = client.licenses
    except LogonRefusedError as error:
        if error.eresult in OVER:
            raise SignInError(over) from None
        raise
    if reply.eresult in OVER:
        raise SignInError(over)
    if not reply.body.access_token:
        reason = "no access token" if reply.eresult == OK else f"EResult {reply.eresult}"
        raise RequestFailedError(
            method="CALL", endpoint=method, status=None, reason=reason, attempts=1
        )
    if licenses is None:
        _LOGGER.warning("Steam didn't send the account's licenses")
    return Renewal(
        reply.body.access_token, reply.body.refresh_token or None, client.cell_id, licenses
    )


async def revoke(transport: Transport, logon: Logon) -> None:
    """
    End a sign-in at Steam, so its refresh token renews nothing any more.

    A sign-in Steam no longer accepts is over already, and is left as it is. So is one whose
    session Steam ends before it answers: the next logon finds the sign-in over. The sign-in of an
    account Steam has locked is ended all the same.

    :param transport: Reaches Steam.
    :param logon: The sign-in, on this computer.
    :raise SignInError: When Steam doesn't revoke a sign-in it still accepts.
    :raise AccountLockedError: When Steam refuses the logon because it has locked the account.
    :raise LogonRefusedError: When Steam refuses to log on for another reason, such as too many
        attempts.
    """
    try:
        async with SteamClient(transport, logon) as client:
            reply = await client.call(
                f"{AUTH}.RevokeToken",
                pb.CAuthentication_Token_Revoke_Request(
                    token=logon.refresh_token, revoke_action=1
                ),  # EAuthTokenRevokeAction: permanent
                pb.CAuthentication_Token_Revoke_Response,
                interval=INTERVAL,
                even_locked=True,
            )
    except LogonRefusedError as error:
        if error.eresult in OVER:
            return  # Steam accepts it no more: there is nothing left to revoke
        raise
    if reply.eresult != OK:
        message = f"Steam didn't revoke the sign-in (EResult {reply.eresult})"
        raise SignInError(message)


def token_claims(token: str) -> Claims:
    """
    Read what a token says about itself, without checking its signature.

    :param token: A token, as Steam issues them: a JWT.
    :return: Its claims.
    :raise SignInError: When it isn't a JWT naming an account and an expiry.
    """
    try:
        _, payload, _ = token.split(".")
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        return Claims(
            steamid=int(claims["sub"]),
            expires=datetime.fromtimestamp(claims["exp"], UTC),
            audience=frozenset(claims.get("aud", ())),
        )
    except ValueError, KeyError, TypeError, OverflowError, OSError:
        # The cause is dropped: its message could quote the text, which may be a token.
        message = "that isn't a Steam sign-in token"
        raise SignInError(message) from None
