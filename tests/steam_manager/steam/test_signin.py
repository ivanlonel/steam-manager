"""Tests for Steam's sign-in: by QR code or password, renewing it, ending it, its claims."""

import asyncio
import base64
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Final
lazy from collections.abc import Awaitable, Callable, Iterator

import pytest

from steam_manager.steam import _client_pb2 as pb
from steam_manager.steam.client import (
    AccountLockedError,
    Logon,
    LogonRefusedError,
    SteamClient,
    os_type,
)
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
from steam_manager.transport import RequestFailedError
from tests._fakes import FakeClock
from tests.steam_manager._cm import (
    CALLS,
    LICENSES,
    FakeCM,
    answering,
    packed,
    reply,
    sending,
    welcoming,
)
from tests.steam_manager._tokens import MODULUS, P, Q, fake_token

if TYPE_CHECKING:
    from google.protobuf.message import Message

    from tests.steam_manager._cm import Reaction, Received

STEAMID: Final = 76561197960287930
"""Steam's documented example SteamID64."""
EXPIRES: Final = datetime(2027, 6, 1, tzinfo=UTC)
"""When the refresh token expires."""
REFRESH: Final = fake_token(STEAMID, EXPIRES, audience=("client", "web", "renew", "derive"))
"""A refresh token, as an approved sign-in gives one."""
REPLACEMENT: Final = fake_token(
    STEAMID, datetime(2027, 12, 1, tzinfo=UTC), audience=("client", "web", "renew", "derive")
)
"""The refresh token Steam puts in the place of :data:`REFRESH`."""
ACCESS: Final = fake_token(STEAMID, datetime(2026, 12, 2, tzinfo=UTC), audience=("client", "web"))
"""An access token."""
NAME: Final = "secret-name"
"""The name the account signs in with."""
LOGON: Final = Logon(STEAMID, REFRESH, "this computer", NAME)
"""The sign-in to renew or end, on this computer."""
CHALLENGE: Final = QrChallenge(
    client_id=1000000000000000001,
    request_id=b"sign-in-request",
    url="https://s.team/q/1/1000000000000000001",
    interval=5.0,
)
"""The challenge :data:`BEGUN_QR` starts."""
BEGUN_QR: Final = pb.CAuthentication_BeginAuthSessionViaQR_Response(
    client_id=1000000000000000001,
    challenge_url="https://s.team/q/1/1000000000000000001",
    request_id=b"sign-in-request",
    interval=5.0,
)
"""How Steam begins a QR sign-in."""
PRIVATE: Final = pow(65537, -1, (P - 1) * (Q - 1))
"""The test key's private exponent, which undoes the public one."""
TYPED: Final = "secret-pässwörd"
"""A password, not all of it ASCII."""
RSA_KEY: Final = pb.CAuthentication_GetPasswordRSAPublicKey_Response(
    publickey_mod=f"{MODULUS:x}", publickey_exp="010001", timestamp=438355200000
)
"""The key Steam has a password encrypted with."""
PASSWORD_CHALLENGE: Final = PasswordChallenge(
    client_id=1000000000000000003,
    request_id=b"password-request",
    interval=5.0,
    steamid=STEAMID,
    guards=frozenset({Guard.DEVICE_CODE, Guard.DEVICE_CONFIRMATION}),
)
"""The challenge :data:`BEGUN_PASSWORD` starts."""
BEGUN_PASSWORD: Final = pb.CAuthentication_BeginAuthSessionViaCredentials_Response(
    client_id=1000000000000000003,
    request_id=b"password-request",
    interval=5.0,
    allowed_confirmations=[
        pb.CAuthentication_AllowedConfirmation(confirmation_type=3),
        pb.CAuthentication_AllowedConfirmation(confirmation_type=4),
    ],
    steamid=STEAMID,
)
"""How Steam begins a password sign-in."""
APPROVED: Final = pb.CAuthentication_PollAuthSessionStatus_Response(
    refresh_token=REFRESH, account_name=NAME
)
"""What a poll brings once the sign-in is approved."""
RENEWED: Final = pb.CAuthentication_AccessToken_GenerateForApp_Response(access_token=ACCESS)
"""What a renewal brings."""
OVER: Final = (5, 15, 26, 27, 121)
"""The results of a sign-in Steam no longer accepts."""
THROTTLED: Final = (
    "Steam refused: too many sign-in attempts from this address; try again later (EResult 84)"
)
"""What a sign-in Steam throttles says."""


def replying(*replies: tuple[Message | bytes, int]) -> Reaction:
    r"""
    Answer each call with the next reply.

    :param \*replies: Each answer and its result.
    :return: The reaction.
    """
    remaining = list(replies)

    def react(received: Received) -> Iterator[bytes]:
        if received.number in CALLS:
            yield reply(received, *remaining.pop(0))

    return react


def signing_in[T](
    servers: FakeCM, run: Callable[[SteamClient], Awaitable[T]], clock: FakeClock | None = None
) -> T:
    """
    Run a sign-in over one connection, which nobody is logged on.

    :param servers: Steam's client servers.
    :param run: What to do with the connection.
    :param clock: The transport's clock, or ``None`` for one of its own.
    :return: What *run* returned.
    """

    async def main() -> T:
        async with SteamClient(servers.transport(clock)) as client:
            return await run(client)

    return asyncio.run(main())


def decrypted(sent: str) -> bytes:
    """
    Undo the test key's encryption.

    :param sent: What was encrypted, as base64.
    :return: The padded block that was encrypted.
    """
    size = (MODULUS.bit_length() + 7) // 8
    return pow(int.from_bytes(base64.b64decode(sent)), PRIVATE, MODULUS).to_bytes(size)


def begun(*replies: tuple[Message | bytes, int]) -> tuple[PasswordChallenge, FakeCM]:
    r"""
    Begin a password sign-in against Steam's replies.

    :param \*replies: Each answer and its result; Steam's, accepting it, when there is none.
    :return: The challenge, and the servers, which keep what they were sent.
    """
    servers = FakeCM(replying(*(replies or ((RSA_KEY, 1), (BEGUN_PASSWORD, 1)))))
    challenge = signing_in(
        servers, lambda client: begin_password(client, account_name="secret-name", password=TYPED)
    )
    return challenge, servers


def credentials_sent(
    servers: FakeCM,
) -> pb.CAuthentication_BeginAuthSessionViaCredentials_Request:
    """
    Read the password sign-in Steam was sent, after it gave its key.

    :param servers: Steam's client servers.
    :return: The request.
    """
    name, body = servers.calls[1]
    assert name == "Authentication.BeginAuthSessionViaCredentials#1"
    return pb.CAuthentication_BeginAuthSessionViaCredentials_Request.FromString(body)


def test_begin_password_encrypts_the_password_with_steams_key() -> None:
    """The password goes encrypted by Steam's key, in UTF-8 and padded as PKCS #1 v1.5 asks."""
    _, servers = begun()

    name, body = servers.calls[0]
    assert name == "Authentication.GetPasswordRSAPublicKey#1"
    asked = pb.CAuthentication_GetPasswordRSAPublicKey_Request.FromString(body)
    assert asked.account_name == "secret-name"
    sent = credentials_sent(servers)
    block = decrypted(sent.encrypted_password)
    end = block.index(0, 2)
    assert block[:2] == b"\x00\x02"
    assert end - 2 >= 8
    assert block[end + 1 :] == TYPED.encode()


def test_begin_password_signs_in_as_a_steam_client() -> None:
    """The sign-in is a Steam client's, which lasts, under this program's name and system."""
    _, servers = begun()

    sent = credentials_sent(servers)
    sent.ClearField("encrypted_password")
    assert sent == pb.CAuthentication_BeginAuthSessionViaCredentials_Request(
        account_name="secret-name",
        encryption_timestamp=438355200000,
        persistence=1,
        website_id="Client",
        device_details=pb.CAuthentication_DeviceDetails(
            device_friendly_name="steam-manager", platform_type=1, os_type=os_type()
        ),
    )
    assert servers.numbers == [9805, 9804, 9804]  # nobody is logged on


def test_each_encryption_is_padded_anew() -> None:
    """The padding is random, so one password never sends the same text twice."""
    _, first = begun()
    _, second = begun()

    assert (
        credentials_sent(first).encrypted_password != credentials_sent(second).encrypted_password
    )


def test_begin_password_returns_the_challenge() -> None:
    """Steam names the account and the confirmations, any one of which completes the sign-in."""
    challenge, _ = begun()

    assert challenge == PASSWORD_CHALLENGE


@pytest.mark.parametrize(
    ("replies", "message"),
    [
        (((RSA_KEY, 1), (b"", 5)), "Steam refused the account name or password (EResult 5)"),
        (((RSA_KEY, 1), (b"", 84)), THROTTLED),
        (((RSA_KEY, 1), (b"", 2)), "Steam refused the sign-in (EResult 2)"),
        (((b"", 84),), THROTTLED),
    ],
)
def test_a_refused_password_names_the_eresult(
    replies: tuple[tuple[Message | bytes, int], ...], message: str
) -> None:
    """A refusal, of the key or of the sign-in, names Steam's result and never what was typed."""
    with pytest.raises(SignInError) as caught:
        begun(*replies)

    assert str(caught.value) == message
    assert "secret" not in str(caught.value)


def submitted(eresult: int, code: str = "BCDFG") -> tuple[bool, FakeCM]:
    """
    Send a Steam Guard code of the mobile app's.

    :param eresult: The result it gets.
    :param code: The code.
    :return: Whether it was taken, and the servers, which keep what they were sent.
    """
    servers = FakeCM(answering(b"", eresult=eresult))
    taken = signing_in(
        servers, lambda client: submit_code(client, PASSWORD_CHALLENGE, code, Guard.DEVICE_CODE)
    )
    return taken, servers


def test_submit_code_sends_the_code_and_its_kind() -> None:
    """A Steam Guard code goes with the kind of code it is, and Steam's 1 accepts it."""
    taken, servers = submitted(1)

    assert taken
    name, body = servers.calls[0]
    assert name == "Authentication.UpdateAuthSessionWithSteamGuardCode#1"
    kind = pb.CAuthentication_UpdateAuthSessionWithSteamGuardCode_Request
    assert kind.FromString(body) == kind(
        client_id=1000000000000000003, steamid=STEAMID, code="BCDFG", code_type=3
    )


def test_a_code_steam_already_has_counts_as_accepted() -> None:
    """
    Steam answered the spike's right code with 29, a duplicate, and the poll then approved.

    The mobile app had seen the sign-in by then.
    """
    taken, _ = submitted(29)

    assert taken


@pytest.mark.parametrize("eresult", [65, 88])
def test_a_wrong_code_is_not_accepted(eresult: int) -> None:
    """A wrong email code (65) or mobile app code (88) leaves the sign-in waiting for another."""
    taken, _ = submitted(eresult, "BBBBB")

    assert not taken


def test_a_throttled_code_says_so() -> None:
    """Too many codes from one address get the rate limit's words, as a throttled password does."""
    with pytest.raises(SignInError) as caught:
        submitted(84)

    assert str(caught.value) == THROTTLED


def test_a_password_longer_than_the_key_holds_is_refused_before_the_sign_in() -> None:
    """
    A password the key can't carry whole is refused before it is sent, naming the limit.

    The limit is in bytes: one byte over it, as a last character of two bytes makes it, is
    refused, and the limit itself fits.
    """
    limit = (MODULUS.bit_length() + 7) // 8 - 11
    servers = FakeCM(replying((RSA_KEY, 1)))
    fits = FakeCM(replying((RSA_KEY, 1), (BEGUN_PASSWORD, 1)))
    over = "x" * (limit - 1) + "é"  # limit characters, one byte more

    with pytest.raises(SignInError) as caught:
        signing_in(servers, lambda client: begin_password(client, account_name="a", password=over))
    signing_in(fits, lambda client: begin_password(client, account_name="a", password="x" * limit))

    assert str(caught.value) == (
        f"the password is longer than the {limit} bytes Steam's key can carry"
    )
    assert [name for name, _ in servers.calls] == ["Authentication.GetPasswordRSAPublicKey#1"]


@pytest.mark.parametrize("eresult", [9, 5])
def test_another_refusal_of_a_code_raises(eresult: int) -> None:
    """
    Any other refusal of a code ends the sign-in, naming Steam's result.

    EResult 5 too, which refuses the account name or password at the start: here it is the code.
    """
    with pytest.raises(SignInError, match=rf"^Steam refused the code \(EResult {eresult}\)$"):
        submitted(eresult)


def test_poll_password_returns_the_refresh_token_and_the_name_once_approved() -> None:
    """Polls ask about the password sign-in, bringing nothing, then what its approval gives."""
    servers = FakeCM(replying((b"", 1), (APPROVED, 1)))

    async def poll_twice(client: SteamClient) -> list[Approval]:
        return [await poll_password(client, PASSWORD_CHALLENGE) for _ in range(2)]

    approved = Approval(refresh_token=REFRESH, account_name=NAME)
    assert signing_in(servers, poll_twice) == [Approval(), approved]
    name, body = servers.calls[0]
    assert name == "Authentication.PollAuthSessionStatus#1"
    kind = pb.CAuthentication_PollAuthSessionStatus_Request
    assert kind.FromString(body) == kind(
        client_id=1000000000000000003, request_id=b"password-request"
    )


def test_poll_password_raises_when_the_sign_in_is_over() -> None:
    """A password sign-in Steam ended raises as a QR one does."""
    with pytest.raises(SignInError, match="wasn't approved in time"):
        signing_in(
            FakeCM(answering(b"", eresult=9)),
            lambda client: poll_password(client, PASSWORD_CHALLENGE),
        )


def test_begin_qr_signs_in_as_a_steam_client() -> None:
    """The sign-in is a Steam client's, under this program's name and this computer's system."""
    servers = FakeCM(answering(BEGUN_QR))

    challenge = signing_in(servers, begin_qr)

    assert challenge == CHALLENGE
    name, body = servers.calls[0]
    assert name == "Authentication.BeginAuthSessionViaQR#1"
    kind = pb.CAuthentication_BeginAuthSessionViaQR_Request
    assert kind.FromString(body) == kind(
        device_details=pb.CAuthentication_DeviceDetails(
            device_friendly_name="steam-manager", platform_type=1, os_type=os_type()
        ),
        website_id="Client",
    )


def test_a_refused_qr_sign_in_names_the_eresult() -> None:
    """A QR sign-in Steam won't begin is an error, not a code that holds nothing."""
    with pytest.raises(SignInError) as caught:
        signing_in(FakeCM(answering(b"", eresult=84)), begin_qr)

    assert str(caught.value) == THROTTLED


@pytest.mark.parametrize(("asked", "left"), [(5.0, 5.0), (0.0, 1.0)])
def test_polls_are_spaced_by_the_challenges_interval(asked: float, left: float) -> None:
    """Each poll waits the interval Steam asked for, and a second when it asked for none."""
    clock = FakeClock()
    begun_so = pb.CAuthentication_BeginAuthSessionViaQR_Response(interval=asked)
    servers = FakeCM(replying((begun_so, 1), (b"", 1), (b"", 1)))

    async def begin_and_poll_twice(client: SteamClient) -> None:
        challenge = await begin_qr(client)
        await poll_qr(client, challenge)
        await poll_qr(client, challenge)

    signing_in(servers, begin_and_poll_twice, clock)

    assert clock.sleeps == [left, left]


def test_poll_returns_nothing_until_approved() -> None:
    """While nobody has approved, a poll brings neither a token nor a new code."""
    servers = FakeCM(answering(b""))

    approval = signing_in(servers, lambda client: poll_qr(client, CHALLENGE))

    assert approval == Approval()
    name, body = servers.calls[0]
    assert name == "Authentication.PollAuthSessionStatus#1"
    kind = pb.CAuthentication_PollAuthSessionStatus_Request
    assert kind.FromString(body) == kind(
        client_id=1000000000000000001, request_id=b"sign-in-request"
    )


def test_poll_returns_the_new_code_when_steam_renews_it() -> None:
    """Steam renews the code every 20 s or so; later polls send its new client id."""
    renewed = pb.CAuthentication_PollAuthSessionStatus_Response(
        new_client_id=1000000000000000002,
        new_challenge_url="https://s.team/q/1/1000000000000000002",
    )

    approval = signing_in(FakeCM(answering(renewed)), lambda client: poll_qr(client, CHALLENGE))

    assert approval.challenge == QrChallenge(
        client_id=1000000000000000002,
        request_id=b"sign-in-request",
        url="https://s.team/q/1/1000000000000000002",
        interval=5.0,
    )
    assert not approval.refresh_token


def test_poll_returns_the_refresh_token_and_the_name_once_approved() -> None:
    """An approved sign-in gives the refresh token, and the name its account signs in with."""
    approval = signing_in(FakeCM(answering(APPROVED)), lambda client: poll_qr(client, CHALLENGE))

    assert approval == Approval(refresh_token=REFRESH, account_name=NAME)


def test_poll_raises_when_the_session_is_over() -> None:
    """A session Steam ended, declined or expired, answers with a result other than 1."""
    with pytest.raises(SignInError, match="wasn't approved in time"):
        signing_in(FakeCM(answering(b"", eresult=9)), lambda client: poll_qr(client, CHALLENGE))


def test_renew_access_logs_on_and_returns_a_new_access_token(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The refresh token logs on, buys an access token, and stays as it is (renewal type 0)."""
    servers = FakeCM(welcoming(answering(RENEWED)))

    renewal = asyncio.run(renew_access(servers.transport(), LOGON))

    assert renewal == Renewal(ACCESS, licenses=LICENSES)
    assert not caplog.messages
    assert servers.numbers == [9805, 5514, 151, 706]  # hello, log on, call, log off
    assert pb.CMsgClientLogon.FromString(servers.received[1].body).access_token == REFRESH
    ((name, body),) = servers.calls
    assert name == "Authentication.GenerateAccessTokenForApp#1"
    kind = pb.CAuthentication_AccessToken_GenerateForApp_Request
    assert kind.FromString(body) == kind(refresh_token=REFRESH, steamid=STEAMID, renewal_type=0)
    assert servers.open == 0


def test_renew_access_returns_the_refresh_token_that_replaces_it() -> None:
    """Asked to (renewal type 1), Steam can replace the refresh token, and sends the new one."""
    both = pb.CAuthentication_AccessToken_GenerateForApp_Response(
        access_token=ACCESS, refresh_token=REPLACEMENT
    )
    servers = FakeCM(welcoming(answering(both)))

    renewal = asyncio.run(renew_access(servers.transport(), LOGON, replace=True))

    assert renewal == Renewal(ACCESS, REPLACEMENT, licenses=LICENSES)
    kind = pb.CAuthentication_AccessToken_GenerateForApp_Request
    assert kind.FromString(servers.calls[0][1]).renewal_type == 1


def test_renew_access_returns_the_cell_id_its_logon_was_answered_with() -> None:
    """A renewal says which cell ID Steam gave, for the next logon to name."""
    servers = FakeCM(welcoming(answering(RENEWED), cell_id=31))

    renewal = asyncio.run(renew_access(servers.transport(), LOGON))

    assert renewal == Renewal(ACCESS, cell_id=31, licenses=LICENSES)


@pytest.mark.parametrize(
    "sent",
    [
        None,
        pb.CMsgClientLicenseList(eresult=2, licenses=LICENSES.licenses),
        pb.CMsgClientLicenseList(eresult=1),
        b"\xff",
    ],
    ids=["never", "refused", "empty", "unreadable"],
)
def test_a_renewal_without_licenses_says_so(
    sent: pb.CMsgClientLicenseList | bytes | None,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A logon that brings no licenses costs the renewal nothing: a warning tells of it."""
    # Only the first case waits, ten seconds with the usual patience.
    hurried = partial(SteamClient, patience=0.05)
    monkeypatch.setattr("steam_manager.steam.signin.SteamClient", hurried)
    servers = FakeCM(welcoming(answering(RENEWED), licenses=sent))

    renewal = asyncio.run(renew_access(servers.transport(), LOGON))

    assert renewal == Renewal(ACCESS)
    assert caplog.messages == ["Steam didn't send the account's licenses"]


def test_a_replacement_steam_doesnt_give_is_none() -> None:
    """Steam decides when to replace a refresh token: a new sign-in only gets an access token."""
    servers = FakeCM(welcoming(answering(RENEWED)))

    renewal = asyncio.run(renew_access(servers.transport(), LOGON, replace=True))

    assert renewal == Renewal(ACCESS, None, licenses=LICENSES)


@pytest.mark.parametrize("eresult", OVER)
def test_a_logon_refused_for_good_is_a_sign_in_error(eresult: int) -> None:
    """A sign-in that expired or was revoked is refused at the logon: nothing more is asked."""
    servers = FakeCM(welcoming(answering(RENEWED), eresult=eresult))

    with pytest.raises(SignInError, match=r"expired or was revoked$") as caught:
        asyncio.run(renew_access(servers.transport(), LOGON))

    assert servers.numbers == [9805, 5514]
    assert REFRESH not in str(caught.value)


@pytest.mark.parametrize("eresult", OVER)
def test_a_renewal_refused_for_good_is_a_sign_in_error(eresult: int) -> None:
    """The same results from the renewal itself say the same."""
    servers = FakeCM(welcoming(answering(b"", eresult=eresult)))

    with pytest.raises(SignInError, match=r"expired or was revoked$"):
        asyncio.run(renew_access(servers.transport(), LOGON))


def test_a_locked_accounts_sign_in_isnt_renewed() -> None:
    """The refresh token of an account Steam has locked is neither renewed nor replaced."""
    servers = FakeCM(welcoming(answering(RENEWED), locked=True))

    with pytest.raises(AccountLockedError):
        asyncio.run(renew_access(servers.transport(), LOGON, replace=True))

    assert not servers.calls


@pytest.mark.parametrize("flags", [0x0080_0000, 0], ids=["locked by its flags", "not known yet"])
def test_a_locked_accounts_sign_in_can_be_ended(flags: int) -> None:
    """A sign-out ends the sign-in of a locked account too, without waiting for its state."""
    servers = FakeCM(welcoming(answering(b""), flags=flags, locked=None))

    # Well under the ten seconds the state would be waited for.
    asyncio.run(asyncio.wait_for(revoke(servers.transport(), LOGON), 3))

    assert [name for name, _ in servers.calls] == ["Authentication.RevokeToken#1"]


@pytest.mark.parametrize("act", [renew_access, revoke])
def test_a_logon_refused_for_now_says_its_result(
    act: Callable[..., Awaitable[object]],
) -> None:
    """A refusal that isn't the sign-in's end, such as a rate limit, isn't told as one."""
    servers = FakeCM(welcoming(answering(RENEWED), eresult=84))

    async def run() -> None:
        await act(servers.transport(), LOGON)

    with pytest.raises(LogonRefusedError, match=r"too many attempts \(EResult 84\)$"):
        asyncio.run(run())


@pytest.mark.parametrize(("eresult", "reason"), [(84, "EResult 84"), (1, "no access token")])
def test_a_renewal_that_fails_for_now_is_a_failed_request(eresult: int, reason: str) -> None:
    """A renewal refused for another reason, or empty, says nothing of the sign-in's end."""
    servers = FakeCM(welcoming(answering(b"", eresult=eresult)))

    with pytest.raises(RequestFailedError) as caught:
        asyncio.run(renew_access(servers.transport(), LOGON))

    assert caught.value.reason == reason
    assert "Authentication.GenerateAccessTokenForApp" in str(caught.value)


def test_revoke_ends_the_sign_in() -> None:
    """A sign-out logs on with the refresh token, and has Steam end that one for good."""
    servers = FakeCM(welcoming(answering(b"")))

    asyncio.run(revoke(servers.transport(), LOGON))

    assert servers.numbers == [9805, 5514, 151, 706]
    ((name, body),) = servers.calls
    assert name == "Authentication.RevokeToken#1"
    kind = pb.CAuthentication_Token_Revoke_Request
    assert kind.FromString(body) == kind(token=REFRESH, revoke_action=1)


@pytest.mark.parametrize(
    "ending", [packed(757, pb.CMsgClientLoggedOff(eresult=26)), None], ids=["told", "dropped"]
)
def test_a_revocation_whose_session_ends_first_is_done(ending: bytes | None) -> None:
    """Steam can end the session with the sign-in, before it answers: the next logon tells."""
    servers = FakeCM(welcoming(sending(ending)), welcoming(sending(), eresult=26))

    asyncio.run(revoke(servers.transport(), LOGON))

    assert servers.numbers.count(5514) == 2


@pytest.mark.parametrize("eresult", OVER)
def test_revoking_a_sign_in_steam_no_longer_accepts_asks_nothing_more(eresult: int) -> None:
    """A refresh token Steam refuses to log on with is already dead: nothing is left to revoke."""
    servers = FakeCM(welcoming(answering(b""), eresult=eresult))

    asyncio.run(revoke(servers.transport(), LOGON))

    assert not servers.calls


@pytest.mark.parametrize("eresult", [8, 15])
def test_a_refused_revocation_raises(eresult: int) -> None:
    """A sign-out Steam didn't carry out is an error naming Steam's result, never the token."""
    servers = FakeCM(welcoming(answering(b"", eresult=eresult)))

    with pytest.raises(SignInError) as caught:
        asyncio.run(revoke(servers.transport(), LOGON))

    assert str(caught.value) == f"Steam didn't revoke the sign-in (EResult {eresult})"


def test_token_claims_reads_the_account_the_expiry_and_the_audience() -> None:
    """A token says whose it is, when it expires, and what it can be used for."""
    claims = token_claims(REFRESH)

    assert (claims.steamid, claims.expires) == (STEAMID, EXPIRES)
    assert claims.audience == {"client", "web", "renew", "derive"}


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


@pytest.mark.parametrize(
    "poll",
    [
        lambda client: poll_qr(client, CHALLENGE),
        lambda client: poll_password(client, PASSWORD_CHALLENGE),
    ],
    ids=["qr", "password"],
)
def test_an_approval_that_names_no_account_is_refused(
    poll: Callable[[SteamClient], Awaitable[Approval]],
) -> None:
    """Every logon names its account: without the name, a sign-in is neither used nor ended."""
    nameless = pb.CAuthentication_PollAuthSessionStatus_Response(refresh_token=REFRESH)

    with pytest.raises(SignInError) as caught:
        signing_in(FakeCM(answering(nameless)), poll)

    assert str(caught.value) == (
        "Steam approved the sign-in without naming its account, so it can't be used: remove "
        "steam-manager from the account's authorized devices on Steam"
    )


def test_repr_never_shows_a_token_or_a_name() -> None:
    """A token, a request id, which polls for one, or an account's name never shows in a repr."""
    shown = (
        repr(Approval(refresh_token=REFRESH, account_name=NAME))
        + repr(CHALLENGE)
        + repr(Renewal(ACCESS, REPLACEMENT))
        + repr(PASSWORD_CHALLENGE)
    )

    assert not [secret for secret in (REFRESH, ACCESS, REPLACEMENT, NAME) if secret in shown]
    assert "request'" not in shown
