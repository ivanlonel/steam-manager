"""Tests for Steam's sign-in: the QR session, renewing its access token and reading claims."""

import asyncio
import json
from datetime import UTC, datetime
from typing import Final
from urllib.parse import parse_qs
lazy from collections.abc import Callable, Mapping

import httpx
import pytest

from steam_manager.steam.signin import (
    Approval,
    QrChallenge,
    Renewal,
    SignInError,
    begin_qr,
    poll_qr,
    renew_access,
    revoke,
    token_claims,
)
from tests._fakes import FakeClock, transport_for
from tests.steam_manager._steam import recorded
from tests.steam_manager._tokens import fake_token

STEAMID: Final = 76561197960287930
"""Steam's documented example SteamID64."""
EXPIRES: Final = datetime(2027, 6, 1, tzinfo=UTC)
"""When the refresh token expires."""
REFRESH: Final = fake_token(STEAMID, EXPIRES, audience=("web", "renew", "derive", "mobile"))
"""A refresh token, as an approved sign-in gives one."""
REPLACEMENT: Final = fake_token(
    STEAMID, datetime(2027, 12, 1, tzinfo=UTC), audience=("web", "renew", "derive", "mobile")
)
"""The refresh token Steam puts in the place of :data:`REFRESH`."""
ACCESS: Final = fake_token(STEAMID, datetime(2026, 12, 2, tzinfo=UTC), audience=("web", "mobile"))
"""An access token."""
CHALLENGE: Final = QrChallenge(
    client_id="1000000000000000001",
    request_id="c2lnbi1pbi1yZXF1ZXN0",
    url="https://s.team/q/1/1000000000000000001",
    interval=5.0,
)
"""The challenge ``signin/begin_qr.json`` starts."""


def signin_answer(name: str) -> str:
    """
    Read a recorded sign-in answer, with fake tokens where Steam's were.

    :param name: The fixture's name under ``signin/``, without ``.json``.
    :return: The answer's JSON text.
    """
    text = json.dumps(recorded(f"signin/{name}.json"))
    return text.replace("REFRESH_TOKEN", REFRESH).replace("ACCESS_TOKEN", ACCESS)


def steam(
    *bodies: str, eresult: str = "1"
) -> tuple[Callable[[httpx.Request], httpx.Response], list[httpx.Request]]:
    r"""
    Make a handler that answers with *bodies* in turn, repeating the last.

    :param \*bodies: The answers' JSON texts.
    :param eresult: The ``x-eresult`` header of every answer.
    :return: The handler, and the requests it received.
    """
    requests: list[httpx.Request] = []
    remaining = list(bodies)

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return httpx.Response(200, text=body, headers={"x-eresult": eresult})

    return handler, requests


def posted(request: httpx.Request) -> Mapping[str, object]:
    """
    Read the input a request posted.

    :param request: A POST of the Web API.
    :return: Its ``input_json``, parsed.
    """
    assert request.method == "POST"
    form = parse_qs(request.content.decode())
    inputs: Mapping[str, object] = json.loads(form["input_json"][0])
    return inputs


def test_begin_qr_asks_for_a_mobile_app_session() -> None:
    """The session is a mobile app's, the only kind Steam renews over HTTPS."""
    handler, requests = steam(signin_answer("begin_qr"))

    challenge = asyncio.run(begin_qr(transport_for(handler, FakeClock())))

    assert requests[0].url.path == "/IAuthenticationService/BeginAuthSessionViaQR/v1/"
    assert posted(requests[0]) == {"device_friendly_name": "steam-manager", "platform_type": 3}
    assert challenge == CHALLENGE


def test_polls_are_spaced_by_the_challenges_interval() -> None:
    """Each poll waits the interval Steam asked for, counted from the previous answer."""
    clock = FakeClock()
    handler, _ = steam(signin_answer("begin_qr"), signin_answer("poll_pending"))
    transport = transport_for(handler, clock)

    async def begin_and_poll_twice() -> None:
        challenge = await begin_qr(transport)
        await poll_qr(transport, challenge)
        await poll_qr(transport, challenge)

    asyncio.run(begin_and_poll_twice())

    assert clock.sleeps == [5.0, 5.0]


def test_poll_returns_nothing_until_approved() -> None:
    """While nobody has approved, a poll brings neither a token nor a new code."""
    handler, requests = steam(signin_answer("poll_pending"))

    approval = asyncio.run(poll_qr(transport_for(handler, FakeClock()), CHALLENGE))

    assert approval == Approval()
    assert requests[0].url.path == "/IAuthenticationService/PollAuthSessionStatus/v1/"
    assert posted(requests[0]) == {
        "client_id": "1000000000000000001",
        "request_id": "c2lnbi1pbi1yZXF1ZXN0",
    }


def test_poll_returns_the_new_code_when_steam_renews_it() -> None:
    """Steam renews the code every 20 s or so; later polls send its new client id."""
    handler, _ = steam(signin_answer("poll_new_url"))

    approval = asyncio.run(poll_qr(transport_for(handler, FakeClock()), CHALLENGE))

    assert approval.challenge == QrChallenge(
        client_id="1000000000000000002",
        request_id="c2lnbi1pbi1yZXF1ZXN0",
        url="https://s.team/q/1/1000000000000000002",
        interval=5.0,
    )
    assert approval.refresh_token is None


def test_poll_returns_the_refresh_token_once_approved() -> None:
    """An approved sign-in gives the refresh token; the account name is never kept."""
    handler, _ = steam(signin_answer("poll_approved"))

    approval = asyncio.run(poll_qr(transport_for(handler, FakeClock()), CHALLENGE))

    assert approval.refresh_token == REFRESH
    assert "example_account" not in repr(approval)


def test_poll_raises_when_the_session_is_over() -> None:
    """A session Steam ended, declined or expired, answers with an eresult other than 1."""
    handler, _ = steam(signin_answer("refused"), eresult="9")

    with pytest.raises(SignInError, match="wasn't approved in time"):
        asyncio.run(poll_qr(transport_for(handler, FakeClock()), CHALLENGE))


def test_renew_access_returns_a_new_access_token() -> None:
    """The refresh token buys an access token, and stays as it is (renewal type 0)."""
    handler, requests = steam(signin_answer("renewal"))

    renewal = asyncio.run(
        renew_access(transport_for(handler, FakeClock()), refresh_token=REFRESH, steamid=STEAMID)
    )

    assert renewal == Renewal(ACCESS)
    assert requests[0].url.path == "/IAuthenticationService/GenerateAccessTokenForApp/v1/"
    assert posted(requests[0]) == {
        "refresh_token": REFRESH,
        "steamid": str(STEAMID),
        "renewal_type": 0,
    }


def test_renew_access_returns_the_refresh_token_that_replaces_it() -> None:
    """
    Asked to (renewal type 1), Steam can replace the refresh token, and sends the new one.

    The answer follows Steam's protobuf: the spike's new sign-in was never given a replacement.
    """
    body = {"response": {"access_token": ACCESS, "refresh_token": REPLACEMENT}}
    handler, requests = steam(json.dumps(body))

    renewal = asyncio.run(
        renew_access(
            transport_for(handler, FakeClock()),
            refresh_token=REFRESH,
            steamid=STEAMID,
            replace=True,
        )
    )

    assert renewal == Renewal(ACCESS, REPLACEMENT)
    assert posted(requests[0]) == {
        "refresh_token": REFRESH,
        "steamid": str(STEAMID),
        "renewal_type": 1,
    }


@pytest.mark.parametrize("given", [{}, {"refresh_token": ""}])
def test_a_replacement_steam_doesnt_give_is_none(given: Mapping[str, str]) -> None:
    """Steam decides when to replace a refresh token: a new sign-in only gets an access token."""
    handler, _ = steam(json.dumps({"response": {"access_token": ACCESS, **given}}))

    renewal = asyncio.run(
        renew_access(
            transport_for(handler, FakeClock()),
            refresh_token=REFRESH,
            steamid=STEAMID,
            replace=True,
        )
    )

    assert renewal == Renewal(ACCESS, None)


def test_a_refused_refresh_token_raises_sign_in_error_at_once() -> None:
    """A revoked or expired sign-in gets 200, an empty response and eresult 15: no retry."""
    handler, requests = steam(signin_answer("refused"), eresult="15")

    with pytest.raises(SignInError, match=r"expired or was revoked$") as caught:
        asyncio.run(
            renew_access(
                transport_for(handler, FakeClock()), refresh_token=REFRESH, steamid=STEAMID
            )
        )

    assert len(requests) == 1
    assert REFRESH not in str(caught.value)


def test_revoke_ends_the_sign_in() -> None:
    """
    Sign-out revokes the refresh token itself, with an access token it renews first.

    That renewal never lets Steam replace the token, which would leave the new one working.
    """
    handler, requests = steam(signin_answer("renewal"), signin_answer("refused"))

    asyncio.run(
        revoke(transport_for(handler, FakeClock()), refresh_token=REFRESH, steamid=STEAMID)
    )

    assert posted(requests[0])["renewal_type"] == 0
    assert requests[1].url.path == "/IAuthenticationService/RevokeToken/v1/"
    assert requests[1].url.params["access_token"] == ACCESS
    assert posted(requests[1]) == {"token": REFRESH, "revoke_action": 1}


def test_revoking_a_sign_in_steam_no_longer_accepts_asks_nothing_more() -> None:
    """A refresh token Steam refuses to renew is already dead: there is nothing to revoke."""
    handler, requests = steam(signin_answer("refused"), eresult="15")

    asyncio.run(
        revoke(transport_for(handler, FakeClock()), refresh_token=REFRESH, steamid=STEAMID)
    )

    assert len(requests) == 1


def test_a_refused_revocation_raises() -> None:
    """A sign-out Steam didn't carry out is an error naming Steam's result, never the token."""
    eresults = iter(["1", "8"])

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text=signin_answer("renewal"), headers={"x-eresult": next(eresults)}
        )

    with pytest.raises(SignInError, match=r"didn't revoke the sign-in \(EResult 8\)") as caught:
        asyncio.run(
            revoke(transport_for(handler, FakeClock()), refresh_token=REFRESH, steamid=STEAMID)
        )

    assert REFRESH not in str(caught.value)


def test_token_claims_reads_the_account_and_expiry() -> None:
    """A token says whose it is and when it expires."""
    claims = token_claims(REFRESH)

    assert (claims.steamid, claims.expires) == (STEAMID, EXPIRES)


@pytest.mark.parametrize(
    "text",
    [
        "secret-not-a-token",
        "secret-a.secret-b.secret-c",
        "eyJhbGciOiJub25lIn0.eyJleHAiOjF9.secret-c",  # no sub
    ],
)
def test_text_that_isnt_a_token_raises_without_echoing_it(text: str) -> None:
    """Anything but a JWT with an account and an expiry is refused, and never shown back."""
    with pytest.raises(SignInError) as caught:
        token_claims(text)

    assert "secret" not in str(caught.value)


def test_repr_never_shows_a_token() -> None:
    """A token or a request id, which polls for one, never shows in a repr."""
    shown = (
        repr(Approval(refresh_token=REFRESH))
        + repr(CHALLENGE)
        + repr(Renewal(ACCESS, REPLACEMENT))
    )

    assert not [token for token in (REFRESH, ACCESS, REPLACEMENT) if token in shown]
    assert CHALLENGE.request_id not in shown
