"""Speak Steam's sign-in: a QR code the mobile app approves, or a password Steam Guard confirms."""

import base64
import json
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import IntEnum
from typing import TYPE_CHECKING, Any, Final

from steam_manager.steam.webapi import WEB_API, call, has_response

if TYPE_CHECKING:
    import httpx2

    from steam_manager.transport import Transport

__all__ = [
    "DEVICE_NAME",
    "INTERVAL",
    "MOBILE_APP",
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

DEVICE_NAME: Final = "steam-manager"
"""The name Steam shows for the sign-in among the account's authorized devices."""
MOBILE_APP: Final = 3
"""``EAuthTokenPlatformType`` of the mobile app: since 2025-04-30 the only kind of sign-in Steam
renews over HTTPS."""
INTERVAL: Final = 1.0
"""The seconds to leave between sign-in requests other than polls."""
AUTH: Final = "IAuthenticationService"
"""The Web API interface of sign-in."""
OK: Final = "1"
"""The ``x-eresult`` header of an answer Steam carried out; any other is a refusal."""
ACCEPTED_CODES: Final = frozenset({OK, "29"})
"""The ``x-eresult`` of a code Steam took. 29 (DuplicateRequest) is what the spike's right code
got, the mobile app having seen the sign-in, and the poll then approved it."""
WRONG_CODES: Final = frozenset({"65", "88"})
"""The ``x-eresult`` of a wrong email code (65) or mobile app code (88); another may follow."""
_REFUSALS: Final = {
    "5": "Steam refused the account name or password",
    "84": "Steam refused: too many sign-in attempts from this address; try again later",
}
"""What a refused password sign-in says, by its ``x-eresult``."""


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

    client_id: str
    """Which sign-in a poll asks about; it changes whenever Steam renews the code."""
    request_id: str = field(repr=False)
    """Proves a poll comes from whoever began the sign-in, so it is hidden like a token."""
    url: str
    """What the QR code holds."""
    interval: float
    """The seconds Steam asks to leave between polls."""


@dataclass(frozen=True, slots=True)
class PasswordChallenge:
    """A password sign-in Steam began, waiting for Steam Guard to confirm it."""

    client_id: str
    """Which sign-in a code or a poll is about."""
    request_id: str = field(repr=False)
    """Proves a poll comes from whoever began the sign-in, so it is hidden like a token."""
    interval: float
    """The seconds Steam asks to leave between polls."""
    steamid: int
    """The SteamID64 of the account the name belongs to."""
    guards: frozenset[int]
    """Each confirmation Steam takes, as an ``EAuthSessionGuardType`` number; any one will do."""


@dataclass(frozen=True, slots=True)
class Approval:
    """What one poll brought: nothing yet, a renewed code, or the refresh token."""

    refresh_token: str | None = field(default=None, repr=False)
    """The refresh token, once the sign-in is approved."""
    challenge: QrChallenge | None = None
    """The challenge to show and poll from now on, when Steam renewed the code."""


@dataclass(frozen=True, slots=True)
class Renewal:
    """What renewing a sign-in brought: an access token, and at times a new refresh token."""

    access_token: str = field(repr=False)
    """The access token, which lasts a day."""
    refresh_token: str | None = field(default=None, repr=False)
    """The refresh token that replaces the one sent, when Steam gave one."""


@dataclass(frozen=True, slots=True)
class Claims:
    """What a token says about itself."""

    steamid: int
    """The SteamID64 of the account it belongs to."""
    expires: datetime
    """When it stops working, in UTC."""


def _carried_out(response: httpx2.Response) -> bool:
    """
    Tell whether Steam carried out a sign-in request.

    :param response: Steam's answer, with a ``response`` object.
    :return: Whether its ``x-eresult`` is 1.
    """
    eresult: str | None = response.headers.get("x-eresult")
    return eresult == OK


async def begin_qr(transport: Transport) -> QrChallenge:
    """
    Begin a sign-in that the Steam mobile app approves by scanning a QR code.

    :param transport: Sends the request.
    :return: The challenge to show and poll.
    """
    response = await call(
        transport,
        AUTH,
        "BeginAuthSessionViaQR",
        interval=INTERVAL,
        post=True,
        input_json={"device_friendly_name": DEVICE_NAME, "platform_type": MOBILE_APP},
    )
    body = response.json()["response"]
    return QrChallenge(
        client_id=str(body["client_id"]),
        request_id=body["request_id"],
        url=body["challenge_url"],
        interval=float(body["interval"]),
    )


async def _poll(
    transport: Transport, client_id: str, request_id: str, interval: float
) -> dict[str, Any]:
    """
    Ask once, after the interval, whether a sign-in was approved.

    :param transport: Sends the request.
    :param client_id: Which sign-in.
    :param request_id: Proves the poll comes from whoever began it.
    :param interval: The seconds to leave after the previous request.
    :return: Steam's ``response`` object.
    :raise SignInError: When Steam ended the sign-in: declined, or not approved in time.
    """
    response = await call(
        transport,
        AUTH,
        "PollAuthSessionStatus",
        interval=interval,
        post=True,
        input_json={"client_id": client_id, "request_id": request_id},
    )
    if not _carried_out(response):
        message = "the sign-in wasn't approved in time"
        raise SignInError(message)
    body: dict[str, Any] = response.json()["response"]
    return body


async def poll_qr(transport: Transport, challenge: QrChallenge) -> Approval:
    """
    Ask once, after the challenge's interval, whether the sign-in was approved.

    :param transport: Sends the request.
    :param challenge: The sign-in, as begun or as last renewed.
    :return: What the poll brought.
    :raise SignInError: When Steam ended the sign-in: declined, or not approved in time.
    """
    body = await _poll(transport, challenge.client_id, challenge.request_id, challenge.interval)
    renewed = None
    if "new_challenge_url" in body:
        renewed = QrChallenge(
            client_id=str(body["new_client_id"]),
            request_id=challenge.request_id,
            url=body["new_challenge_url"],
            interval=challenge.interval,
        )
    return Approval(refresh_token=body.get("refresh_token"), challenge=renewed)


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


def _refused(response: httpx2.Response) -> SignInError:
    """
    Say why Steam refused a password sign-in, by its result alone.

    :param response: Steam's refusal.
    :return: The error, which never quotes what was typed.
    """
    eresult = response.headers.get("x-eresult")
    return SignInError(
        f"{_REFUSALS.get(eresult or '', 'Steam refused the sign-in')} (EResult {eresult})"
    )


async def begin_password(
    transport: Transport, *, account_name: str, password: str
) -> PasswordChallenge:
    """
    Begin a sign-in by account name and password, as the mobile app's, for Steam Guard to confirm.

    :param transport: Sends the requests.
    :param account_name: The name the account signs in with.
    :param password: Its password, sent only encrypted by Steam's key.
    :return: The sign-in, waiting for its confirmation.
    :raise SignInError: When Steam refuses the account name, the password or the sign-in, or
        the password is longer than Steam's key can carry; then nothing but the key is asked.
    """
    key = await call(
        transport,
        AUTH,
        "GetPasswordRSAPublicKey",
        interval=INTERVAL,
        input_json={"account_name": account_name},
    )
    if not _carried_out(key):
        raise _refused(key)
    rsa = key.json()["response"]
    # Plain form fields, not input_json: the one form the spike of 2026-12-06 saw begin a sign-in.
    response = await transport.post(
        f"{WEB_API}/{AUTH}/BeginAuthSessionViaCredentials/v1/",
        interval=INTERVAL,
        data={
            "device_friendly_name": DEVICE_NAME,
            "platform_type": str(MOBILE_APP),
            "account_name": account_name,
            "encrypted_password": _encrypted(password, rsa["publickey_mod"], rsa["publickey_exp"]),
            "encryption_timestamp": str(rsa["timestamp"]),
            "remember_login": "true",
            "persistence": "1",  # ESessionPersistence: persistent
            "website_id": "Mobile",
        },
        check=has_response,
    )
    if not _carried_out(response):
        raise _refused(response)
    body = response.json()["response"]
    return PasswordChallenge(
        client_id=str(body["client_id"]),
        request_id=body["request_id"],
        interval=float(body["interval"]),
        steamid=int(body["steamid"]),
        guards=frozenset(
            int(allowed["confirmation_type"]) for allowed in body.get("allowed_confirmations", [])
        ),
    )


async def submit_code(
    transport: Transport, challenge: PasswordChallenge, code: str, guard: Guard
) -> bool:
    """
    Send a Steam Guard code that confirms a password sign-in.

    :param transport: Sends the request.
    :param challenge: The sign-in.
    :param code: The code, as the email or the mobile app gave it.
    :param guard: Which of the two gave it.
    :return: Whether Steam took it; after a wrong one, the sign-in waits for another.
    :raise SignInError: When Steam refuses it otherwise, such as for a sign-in it ended.
    """
    response = await call(
        transport,
        AUTH,
        "UpdateAuthSessionWithSteamGuardCode",
        interval=INTERVAL,
        post=True,
        input_json={
            "client_id": challenge.client_id,
            "steamid": str(challenge.steamid),
            "code": code,
            "code_type": int(guard),
        },
    )
    eresult = response.headers.get("x-eresult")
    if eresult in WRONG_CODES:
        return False
    if eresult in ACCEPTED_CODES:
        return True
    refusal = _REFUSALS["84"] if eresult == "84" else "Steam refused the code"
    message = f"{refusal} (EResult {eresult})"
    raise SignInError(message)


async def poll_password(transport: Transport, challenge: PasswordChallenge) -> str | None:
    """
    Ask once, after the challenge's interval, whether Steam Guard confirmed a password sign-in.

    :param transport: Sends the request.
    :param challenge: The sign-in.
    :return: The refresh token, or ``None`` while it waits.
    :raise SignInError: When Steam ended the sign-in: declined, or not confirmed in time.
    """
    body = await _poll(transport, challenge.client_id, challenge.request_id, challenge.interval)
    token: str | None = body.get("refresh_token")
    return token


async def renew_access(
    transport: Transport, *, refresh_token: str, steamid: int, replace: bool = False
) -> Renewal:
    """
    Get a new access token with a refresh token, and let Steam replace that one if asked to.

    Steam decides when it does. The refresh token sent then stops working, as
    DoctorMcKay/node-steam-session found, so the new one must be kept.

    :param transport: Sends the request.
    :param refresh_token: The sign-in's refresh token.
    :param steamid: The account it belongs to.
    :param replace: Whether Steam may replace the refresh token; else it stays as it is.
    :return: The access token, and the new refresh token when Steam gave one.
    :raise SignInError: When Steam refuses the refresh token: it expired or was revoked.
    """
    response = await call(
        transport,
        AUTH,
        "GenerateAccessTokenForApp",
        interval=INTERVAL,
        post=True,
        input_json={
            "refresh_token": refresh_token,
            "steamid": str(steamid),
            "renewal_type": int(replace),  # ETokenRenewalType: 0 none, 1 allow
        },
    )
    body = response.json()["response"]
    token: str | None = body.get("access_token")
    if not _carried_out(response) or token is None:
        message = "Steam no longer accepts this sign-in, which expired or was revoked"
        raise SignInError(message)
    return Renewal(token, body.get("refresh_token") or None)


async def revoke(transport: Transport, *, refresh_token: str, steamid: int) -> None:
    """
    End a sign-in at Steam, so its refresh token renews nothing any more.

    A sign-in Steam no longer renews is over already, and is left as it is.

    :param transport: Sends the requests.
    :param refresh_token: The sign-in's refresh token.
    :param steamid: The account it belongs to.
    :raise SignInError: When Steam doesn't revoke a sign-in it still renews.
    """
    try:
        renewal = await renew_access(transport, refresh_token=refresh_token, steamid=steamid)
    except SignInError:
        return  # Steam accepts it no more: there is nothing left to revoke
    # RevokeRefreshToken would want the token's numeric id, which its jti isn't (EResult 8).
    response = await call(
        transport,
        AUTH,
        "RevokeToken",
        interval=INTERVAL,
        post=True,
        params={"access_token": renewal.access_token},
        input_json={"token": refresh_token, "revoke_action": 1},  # 1: permanently
    )
    if not _carried_out(response):
        message = f"Steam didn't revoke the sign-in (EResult {response.headers.get('x-eresult')})"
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
        )
    except ValueError, KeyError, TypeError, OverflowError, OSError:
        # The cause is dropped: its message could quote the text, which may be a token.
        message = "that isn't a Steam sign-in token"
        raise SignInError(message) from None
