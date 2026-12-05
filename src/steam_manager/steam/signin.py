"""Speak Steam's sign-in: a QR code the mobile app approves, and the tokens it gives."""

import base64
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from steam_manager.steam.webapi import call

if TYPE_CHECKING:
    import httpx

    from steam_manager.transport import Transport

__all__ = [
    "DEVICE_NAME",
    "INTERVAL",
    "MOBILE_APP",
    "Approval",
    "Claims",
    "QrChallenge",
    "Renewal",
    "SignInError",
    "begin_qr",
    "poll_qr",
    "renew_access",
    "revoke",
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


class SignInError(Exception):
    """Steam ended or refused a sign-in, or a text isn't a sign-in token; never holds a token."""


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


def _carried_out(response: httpx.Response) -> bool:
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


async def poll_qr(transport: Transport, challenge: QrChallenge) -> Approval:
    """
    Ask once, after the challenge's interval, whether the sign-in was approved.

    :param transport: Sends the request.
    :param challenge: The sign-in, as begun or as last renewed.
    :return: What the poll brought.
    :raise SignInError: When Steam ended the sign-in: declined, or not approved in time.
    """
    response = await call(
        transport,
        AUTH,
        "PollAuthSessionStatus",
        interval=challenge.interval,
        post=True,
        input_json={"client_id": challenge.client_id, "request_id": challenge.request_id},
    )
    if not _carried_out(response):
        message = "the sign-in wasn't approved in time"
        raise SignInError(message)
    body = response.json()["response"]
    renewed = None
    if "new_challenge_url" in body:
        renewed = QrChallenge(
            client_id=str(body["new_client_id"]),
            request_id=challenge.request_id,
            url=body["new_challenge_url"],
            interval=challenge.interval,
        )
    return Approval(refresh_token=body.get("refresh_token"), challenge=renewed)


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
