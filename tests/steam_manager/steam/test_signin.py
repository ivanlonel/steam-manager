"""Tests for Steam's sign-in: by QR code or password, renewing its access token, its claims."""

import asyncio
import base64
import json
from datetime import UTC, datetime
from typing import Final
from urllib.parse import parse_qs
lazy from collections.abc import Callable, Mapping

import httpx2
import pytest

from steam_manager.steam.signin import (
    Approval,
    Guard,
    PasswordChallenge,
    QrChallenge,
    Renewal,
    SignInError,
    begin_password,
    begin_qr,
    poll_password,
    poll_qr,
    renew_access,
    revoke,
    submit_code,
    token_claims,
)
from tests._fakes import FakeClock, transport_for
from tests.steam_manager._steam import recorded
from tests.steam_manager._tokens import MODULUS, P, Q, fake_token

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
PRIVATE: Final = pow(65537, -1, (P - 1) * (Q - 1))
"""The test key's private exponent, which undoes the public one."""
TYPED: Final = "secret-pässwörd"
"""A password, not all of it ASCII."""
PASSWORD_CHALLENGE: Final = PasswordChallenge(
    client_id="1000000000000000003",
    request_id="cGFzc3dvcmQtcmVxdWVzdA==",
    interval=5.0,
    steamid=STEAMID,
    guards=frozenset({Guard.DEVICE_CODE, Guard.DEVICE_CONFIRMATION}),
)
"""The challenge ``signin/begin_password.json`` starts."""
THROTTLED: Final = (
    "Steam refused: too many sign-in attempts from this address; try again later (EResult 84)"
)
"""What a sign-in Steam throttles says."""


def signin_answer(name: str) -> str:
    """
    Read a recorded sign-in answer, with fake tokens where Steam's were.

    :param name: The fixture's name under ``signin/``, without ``.json``.
    :return: The answer's JSON text.
    """
    text = json.dumps(recorded(f"signin/{name}.json"))
    text = text.replace("REFRESH_TOKEN", REFRESH).replace("ACCESS_TOKEN", ACCESS)
    return text.replace("MODULUS", f"{MODULUS:x}")


def replying(
    *replies: tuple[str, str],
) -> tuple[Callable[[httpx2.Request], httpx2.Response], list[httpx2.Request]]:
    r"""
    Make a handler that answers each request with the next reply.

    :param \*replies: Each answer's JSON text and ``x-eresult`` header.
    :return: The handler, and the requests it received.
    """
    requests: list[httpx2.Request] = []
    remaining = list(replies)

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        text, eresult = remaining.pop(0)
        return httpx2.Response(200, text=text, headers={"x-eresult": eresult})

    return handler, requests


def steam(
    *bodies: str, eresult: str = "1"
) -> tuple[Callable[[httpx2.Request], httpx2.Response], list[httpx2.Request]]:
    r"""
    Make a handler that answers with *bodies* in turn, repeating the last.

    :param \*bodies: The answers' JSON texts.
    :param eresult: The ``x-eresult`` header of every answer.
    :return: The handler, and the requests it received.
    """
    requests: list[httpx2.Request] = []
    remaining = list(bodies)

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        body = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return httpx2.Response(200, text=body, headers={"x-eresult": eresult})

    return handler, requests


def posted(request: httpx2.Request) -> Mapping[str, object]:
    """
    Read the input a request posted.

    :param request: A POST of the Web API.
    :return: Its ``input_json``, parsed.
    """
    assert request.method == "POST"
    form = parse_qs(request.content.decode())
    inputs: Mapping[str, object] = json.loads(form["input_json"][0])
    return inputs


def form_of(request: httpx2.Request) -> Mapping[str, str]:
    """
    Read the plain form fields a request posted.

    :param request: A POST of the Web API.
    :return: Each field's value.
    """
    assert request.method == "POST"
    return {name: values[0] for name, values in parse_qs(request.content.decode()).items()}


def decrypted(sent: str) -> bytes:
    """
    Undo the test key's encryption.

    :param sent: What was encrypted, as base64.
    :return: The padded block that was encrypted.
    """
    size = (MODULUS.bit_length() + 7) // 8
    return pow(int.from_bytes(base64.b64decode(sent)), PRIVATE, MODULUS).to_bytes(size)


def begun(*replies: tuple[str, str]) -> tuple[PasswordChallenge, list[httpx2.Request]]:
    r"""
    Begin a password sign-in against Steam's replies.

    :param \*replies: Each answer's JSON text and ``x-eresult`` header.
    :return: The challenge, and the requests sent.
    """
    handler, requests = replying(*replies)
    challenge = asyncio.run(
        begin_password(
            transport_for(handler, FakeClock()), account_name="secret-name", password=TYPED
        )
    )
    return challenge, requests


def begins() -> tuple[tuple[str, str], tuple[str, str]]:
    """
    Reply to a password sign-in as Steam did, accepting it.

    :return: The key's answer, then the sign-in's.
    """
    return (signin_answer("rsa_key"), "1"), (signin_answer("begin_password"), "1")


def test_begin_password_encrypts_the_password_with_steams_key() -> None:
    """The password goes encrypted by Steam's key, in UTF-8 and padded as PKCS #1 v1.5 asks."""
    _, requests = begun(*begins())

    assert requests[0].method == "GET"
    assert requests[0].url.path == "/IAuthenticationService/GetPasswordRSAPublicKey/v1/"
    assert json.loads(requests[0].url.params["input_json"]) == {"account_name": "secret-name"}
    assert requests[1].url.path == "/IAuthenticationService/BeginAuthSessionViaCredentials/v1/"
    form = dict(form_of(requests[1]))
    block = decrypted(form.pop("encrypted_password"))
    end = block.index(0, 2)
    assert block[:2] == b"\x00\x02"
    assert end - 2 >= 8
    assert block[end + 1 :] == TYPED.encode()
    assert form == {
        "device_friendly_name": "steam-manager",
        "platform_type": "3",
        "account_name": "secret-name",
        "encryption_timestamp": "438355200000",
        "remember_login": "true",
        "persistence": "1",
        "website_id": "Mobile",
    }


def test_each_encryption_is_padded_anew() -> None:
    """The padding is random, so one password never sends the same text twice."""
    _, first = begun(*begins())
    _, second = begun(*begins())

    assert form_of(first[1])["encrypted_password"] != form_of(second[1])["encrypted_password"]


def test_begin_password_returns_the_challenge() -> None:
    """Steam names the account and the confirmations, any one of which completes the sign-in."""
    challenge, _ = begun(*begins())

    assert challenge == PASSWORD_CHALLENGE


@pytest.mark.parametrize(
    ("eresults", "message"),
    [
        (("1", "5"), "Steam refused the account name or password (EResult 5)"),
        (("1", "84"), THROTTLED),
        (("1", "2"), "Steam refused the sign-in (EResult 2)"),
        (("84",), THROTTLED),
    ],
)
def test_a_refused_password_names_the_eresult(eresults: tuple[str, ...], message: str) -> None:
    """A refusal, of the key or of the sign-in, names Steam's result and never what was typed."""
    answers = [signin_answer("rsa_key"), signin_answer("begin_refused")]
    if len(eresults) == 1:
        answers = [signin_answer("refused")]
    with pytest.raises(SignInError) as caught:
        begun(*zip(answers, eresults, strict=True))

    assert str(caught.value) == message
    assert "secret" not in str(caught.value)


def test_submit_code_sends_the_code_and_its_kind() -> None:
    """A Steam Guard code goes with the kind of code it is, and Steam's 1 accepts it."""
    handler, requests = replying((signin_answer("code_accepted"), "1"))

    accepted = asyncio.run(
        submit_code(
            transport_for(handler, FakeClock()), PASSWORD_CHALLENGE, "BCDFG", Guard.DEVICE_CODE
        )
    )

    assert accepted
    assert (
        requests[0].url.path == "/IAuthenticationService/UpdateAuthSessionWithSteamGuardCode/v1/"
    )
    assert posted(requests[0]) == {
        "client_id": "1000000000000000003",
        "steamid": str(STEAMID),
        "code": "BCDFG",
        "code_type": 3,
    }


def test_a_code_steam_already_has_counts_as_accepted() -> None:
    """
    Steam answered the spike's right code with 29, a duplicate, and the poll then approved.

    The mobile app had seen the sign-in by then (``had_remote_interaction``).
    """
    handler, _ = replying((signin_answer("code_accepted"), "29"))

    assert asyncio.run(
        submit_code(
            transport_for(handler, FakeClock()), PASSWORD_CHALLENGE, "BCDFG", Guard.DEVICE_CODE
        )
    )


@pytest.mark.parametrize("eresult", ["65", "88"])
def test_a_wrong_code_is_not_accepted(eresult: str) -> None:
    """A wrong email code (65) or mobile app code (88) leaves the sign-in waiting for another."""
    handler, _ = replying((signin_answer("code_refused"), eresult))

    assert not asyncio.run(
        submit_code(
            transport_for(handler, FakeClock()), PASSWORD_CHALLENGE, "BBBBB", Guard.EMAIL_CODE
        )
    )


def test_a_throttled_code_says_so() -> None:
    """Too many codes from one address get the rate limit's words, as a throttled password does."""
    handler, _ = replying((signin_answer("refused"), "84"))

    with pytest.raises(SignInError) as caught:
        asyncio.run(
            submit_code(
                transport_for(handler, FakeClock()), PASSWORD_CHALLENGE, "BCDFG", Guard.DEVICE_CODE
            )
        )

    assert str(caught.value) == THROTTLED


def test_a_password_longer_than_the_key_holds_is_refused_before_the_sign_in() -> None:
    """
    A password the key can't carry whole is refused before it is sent, naming the limit.

    The limit is in bytes: one byte over it, as a last character of two bytes makes it, is
    refused, and the limit itself fits.
    """
    limit = (MODULUS.bit_length() + 7) // 8 - 11
    handler, requests = replying(*begins())
    fits, _ = replying(*begins())
    over = "x" * (limit - 1) + "é"  # limit characters, one byte more

    with pytest.raises(SignInError) as caught:
        asyncio.run(
            begin_password(transport_for(handler, FakeClock()), account_name="a", password=over)
        )
    asyncio.run(
        begin_password(transport_for(fits, FakeClock()), account_name="a", password="x" * limit)
    )

    assert str(caught.value) == (
        f"the password is longer than the {limit} bytes Steam's key can carry"
    )
    assert [request.url.path for request in requests] == [
        "/IAuthenticationService/GetPasswordRSAPublicKey/v1/"
    ]


@pytest.mark.parametrize("eresult", ["9", "5"])
def test_another_refusal_of_a_code_raises(eresult: str) -> None:
    """
    Any other refusal of a code ends the sign-in, naming Steam's result.

    EResult 5 too, which refuses the account name or password at the start: here it is the code.
    """
    handler, _ = replying((signin_answer("refused"), eresult))

    with pytest.raises(SignInError, match=rf"^Steam refused the code \(EResult {eresult}\)$"):
        asyncio.run(
            submit_code(
                transport_for(handler, FakeClock()), PASSWORD_CHALLENGE, "BCDFG", Guard.DEVICE_CODE
            )
        )


def test_poll_password_returns_the_refresh_token_once_approved() -> None:
    """Polls ask about the password sign-in, bringing nothing, then the refresh token."""
    handler, requests = replying(
        (signin_answer("poll_pending"), "1"), (signin_answer("poll_approved"), "1")
    )
    transport = transport_for(handler, FakeClock())

    async def poll_twice() -> list[str | None]:
        return [
            await poll_password(transport, PASSWORD_CHALLENGE),
            await poll_password(transport, PASSWORD_CHALLENGE),
        ]

    assert asyncio.run(poll_twice()) == [None, REFRESH]
    assert requests[0].url.path == "/IAuthenticationService/PollAuthSessionStatus/v1/"
    assert posted(requests[0]) == {
        "client_id": "1000000000000000003",
        "request_id": "cGFzc3dvcmQtcmVxdWVzdA==",
    }


def test_poll_password_raises_when_the_sign_in_is_over() -> None:
    """A password sign-in Steam ended raises as a QR one does."""
    handler, _ = replying((signin_answer("refused"), "9"))

    with pytest.raises(SignInError, match="wasn't approved in time"):
        asyncio.run(poll_password(transport_for(handler, FakeClock()), PASSWORD_CHALLENGE))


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

    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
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
        + repr(PASSWORD_CHALLENGE)
    )

    assert not [token for token in (REFRESH, ACCESS, REPLACEMENT) if token in shown]
    assert CHALLENGE.request_id not in shown
    assert PASSWORD_CHALLENGE.request_id not in shown
