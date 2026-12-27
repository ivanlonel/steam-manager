"""Tests for the connection to Steam's client servers: calls, and what a lost server does."""

# pylint: disable=too-many-lines  # tests mirror src one module to one, and client.py is one

import asyncio
import contextlib
import gc
import gzip
import hashlib
import logging
import platform
import re
import struct
import sys
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Final, Literal, cast
lazy from collections.abc import Iterable, Iterator

import pytest
from hypothesis import given, settings

from steam_manager.steam._client_pb2 import (
    CAuthentication_PollAuthSessionStatus_Request as PollRequest,
)
from steam_manager.steam._client_pb2 import (
    CAuthentication_PollAuthSessionStatus_Response as PollAnswer,
)
from steam_manager.steam._client_pb2 import (
    CMsgClientHello,
    CMsgClientIsLimitedAccount,
    CMsgClientLicenseList,
    CMsgClientLoggedOff,
    CMsgClientLogon,
    CMsgClientLogonResponse,
    CMsgClientPICSProductInfoRequest,
    CMsgClientPICSProductInfoResponse,
    CMsgMulti,
    CMsgProtoBufHeader,
)
from steam_manager.steam.client import (
    AccountLockedError,
    Anonymous,
    Logon,
    LogonRefusedError,
    SteamClient,
    os_type,
)
from steam_manager.transport import FetchError, RequestFailedError
from tests._fakes import FakeClock
from tests.steam_manager._cm import (
    ACCOUNT,
    LICENSES,
    PRODUCT_INFO,
    SESSION,
    FakeCM,
    answering,
    bundled,
    informing,
    packed,
    reply,
    sending,
    welcomed,
    welcoming,
)
from tests.steam_manager.test_transport import SECRETS, everything_shown

if TYPE_CHECKING:
    from collections.abc import Sequence

    from steam_manager.steam.client import Reply
    from steam_manager.transport import Socket, Transport
    from tests.steam_manager._cm import Reaction, Received

METHOD: Final = "Authentication.PollAuthSessionStatus"
"""The method the tests call."""
OURS: Final = PollAnswer(new_challenge_url="ours")
"""The answer a call is after."""


LOGON: Final = Logon(ACCOUNT, "a refresh token", "this computer", "an account's name", cell_id=31)
"""An account to log on."""


async def poll(
    client: SteamClient, request_id: bytes = b"request", interval: float = 0.0
) -> Reply[PollAnswer]:
    """
    Call a method.

    :param client: The connection.
    :param request_id: What the call sends.
    :param interval: The seconds to leave after the last call.
    :return: The answer.
    """
    request = PollRequest(client_id=7, request_id=request_id)
    return await client.call(METHOD, request, PollAnswer, interval=interval)


def polled(
    servers: FakeCM, transport: Transport | None = None, logon: Logon | None = None
) -> Reply[PollAnswer]:
    """
    Connect, call a method once and close.

    :param servers: The servers.
    :param transport: Reaches them, or ``None`` for the usual one.
    :param logon: The account to log on, or ``None`` to stay signed out.
    :return: The answer.
    """

    async def run() -> Reply[PollAnswer]:
        async with (
            asyncio.timeout(3),
            SteamClient(transport or servers.transport(), logon, patience=0.05) as client,
        ):
            return await poll(client)

    return asyncio.run(run())


def test_a_call_says_hello_then_asks() -> None:
    """A call opens a connection, says hello, asks the method and gives back its answer."""
    servers = FakeCM(answering(OURS))

    answer = polled(servers)

    assert (answer.eresult, answer.body) == (1, OURS)
    hello, call = servers.received[0], servers.received[1]
    assert len(servers.received) == 2
    assert (hello.number, hello.header) == (9805, CMsgProtoBufHeader())
    assert CMsgClientHello.FromString(hello.body) == CMsgClientHello(protocol_version=65581)
    assert call.number == 9804
    assert {field.name for field, _ in call.header.ListFields()} == {
        "jobid_source",
        "target_job_name",
    }
    assert call.header.target_job_name == f"{METHOD}#1"
    assert PollRequest.FromString(call.body) == PollRequest(client_id=7, request_id=b"request")


def test_one_of_the_listed_servers_is_dialled() -> None:
    """The connection goes to a server Steam lists, over TLS, and closes with the client."""
    servers = FakeCM(answering(OURS))

    polled(servers)

    assert len(servers.dialled) == 1
    assert re.fullmatch(r"wss://cm[0-6]\.example:27020/cmsocket/", servers.dialled[0])
    assert servers.open == 0


def test_the_server_is_taken_at_random() -> None:
    """Connections spread over the servers Steam lists, as its own clients' do."""
    each = [FakeCM(answering(OURS)) for _ in range(20)]

    for servers in each:
        polled(servers)

    # The same one of seven all 20 times would be a chance in 10^16.
    assert len({servers.dialled[0] for servers in each}) > 1


def test_answers_to_other_jobs_are_passed_over() -> None:
    """Whatever else a server sends, and another call's answer, isn't taken for this one's."""

    def noisy(received: Received) -> Iterator[bytes]:
        if received.number == 9804:
            other = CMsgProtoBufHeader(jobid_target=received.header.jobid_source ^ 1, eresult=1)
            yield struct.pack("<I", 5403) + bytes(33)  # in the old format
            yield packed(783, b"an account's friends, say")
            yield bundled(packed(5))
            yield packed(147, PollAnswer(new_challenge_url="another's"), other)
            yield reply(received, OURS)

    assert polled(FakeCM(noisy)).body == OURS


@pytest.mark.parametrize("zipped", [True, False])
def test_an_answer_among_several_messages_is_found(*, zipped: bool) -> None:
    """An answer is read out of a message that holds several, compressed or not."""

    def several(received: Received) -> Iterator[bytes]:
        if received.number == 9804:
            inner = bundled(packed(783), reply(received, OURS))
            yield bundled(packed(5), inner, packed(6), zipped=zipped)

    assert polled(FakeCM(several)).body == OURS


def test_a_refusal_comes_back_with_its_result() -> None:
    """A call Steam refuses isn't an error here: its caller reads the result."""
    answer = polled(FakeCM(answering(b"", eresult=9)))

    assert (answer.eresult, answer.body) == (9, PollAnswer())


def test_calls_share_one_connection_and_leave_the_interval() -> None:
    """A second call uses the same connection, once its interval has passed."""
    clock = FakeClock()
    servers = FakeCM(answering(OURS))

    async def twice() -> None:
        async with SteamClient(servers.transport(clock)) as client:
            await poll(client, interval=5.0)
            await poll(client, interval=5.0)

    asyncio.run(twice())

    assert servers.numbers == [9805, 9804, 9804]
    assert clock.sleeps == [5.0]


def test_calls_made_at_once_take_turns() -> None:
    """Two calls at once are asked one after the other, and each gets its own answer."""

    def echoing(received: Received) -> list[bytes]:
        if received.number != 9804:
            return []
        asked = PollRequest.FromString(received.body)
        return [reply(received, PollAnswer(refresh_token=asked.request_id.decode()))]

    servers = FakeCM(echoing)

    async def both() -> list[str]:
        async with SteamClient(servers.transport()) as client:
            answers = await asyncio.gather(poll(client, b"one"), poll(client, b"two"))
        return [answer.body.refresh_token for answer in answers]

    assert asyncio.run(both()) == ["one", "two"]
    assert servers.numbers == [9805, 9804, 9804]


ZIPPED: Final = gzip.compress(b"some text")
"""Compressed bytes, to cut or break."""
UNREADABLE: Final = "an unreadable message"
"""Why a server whose message isn't one is left."""
GONE: Final[dict[str, tuple[Reaction | type[OSError], str]]] = {
    "unreachable": (OSError, "OSError"),
    "dropped": (sending(None), "ConnectionClosedError"),
    "silent": (sending(), "TimeoutError"),
    "busy": (answering(b"", eresult=48), "EResult 48"),
    "unavailable": (answering(b"", eresult=20), "EResult 20"),
    "failing": (
        sending(struct.pack("<I", 751) + b"\x24\x02\x00" + bytes(33)),
        "a failing server",
    ),
    "failing, in protobuf": (
        sending(packed(751, CMsgClientLogonResponse(eresult=20))),
        "EResult 20",
    ),
    "empty": (sending(b""), UNREADABLE),
    "short": (sending(b"\x93\x00\x00\x80\xff"), UNREADABLE),
    "not a header": (sending(struct.pack("<II", 0x8000_0093, 2) + b"\xff\xff"), UNREADABLE),
    "not gzip": (
        sending(packed(1, CMsgMulti(message_body=b"nothing", size_unzipped=9))),
        UNREADABLE,
    ),
    "cut gzip": (
        sending(packed(1, CMsgMulti(message_body=ZIPPED[:-9], size_unzipped=9))),
        UNREADABLE,
    ),
    "broken gzip": (
        sending(
            packed(1, CMsgMulti(message_body=ZIPPED[:10] + b"\xff" + ZIPPED[11:], size_unzipped=9))
        ),
        UNREADABLE,
    ),
    "cut bundle": (sending(packed(1, CMsgMulti(message_body=b"\x01"))), UNREADABLE),
    "not an answer": (answering(b"\xff\xff"), UNREADABLE),
}
"""The servers a call leaves for another, and why."""


@pytest.mark.parametrize(("gone", "why"), GONE.values(), ids=GONE)
def test_a_server_of_no_use_is_left_for_another(gone: Reaction | type[OSError], why: str) -> None:
    """A server that can't be reached, or answers wrongly or not at all, is left for another."""
    servers = FakeCM(gone, answering(OURS))
    hopeless = FakeCM(gone)

    assert polled(servers).body == OURS
    assert len(set(servers.dialled)) == 2
    with pytest.raises(RequestFailedError) as caught:
        polled(hopeless)

    assert caught.value.reason == why
    assert (servers.open, hopeless.open) == (0, 0)


def test_the_third_server_is_the_last() -> None:
    """After three servers a call fails, naming its method and what went wrong last."""
    servers = FakeCM(OSError, sending(), sending(None))

    with pytest.raises(RequestFailedError) as caught:
        polled(servers)

    assert str(caught.value) == (
        "CALL Authentication.PollAuthSessionStatus failed: ConnectionClosedError after 3 attempts"
    )
    assert caught.value.status is None
    assert len(set(servers.dialled)) == 3
    assert servers.open == 0


def test_a_hurried_transport_tries_two_servers() -> None:
    """A transport told to retry once, where a person waits, moves to another server once."""
    servers = FakeCM(sending(None))
    transport = servers.transport()
    transport.retries = 1

    with pytest.raises(RequestFailedError):
        polled(servers, transport)

    assert len(servers.dialled) == 2


def test_servers_run_out_and_are_listed_again() -> None:
    """With fewer servers listed than tries, Steam is asked for them again."""
    servers = FakeCM(sending(None), sending(None), answering(OURS), listed=1)

    assert polled(servers).body == OURS
    assert servers.dialled == ["wss://cm0.example:27020/cmsocket/"] * 3


def test_no_server_listed_is_an_error() -> None:
    """A list without a server is asked again like any wrong answer, then fails."""
    servers = FakeCM(answering(OURS), listed=0)

    with pytest.raises(RequestFailedError, match=r"GetCMListForConnect.*no servers"):
        polled(servers)

    assert not servers.dialled


def test_a_closed_client_makes_no_more_calls() -> None:
    """A call on a closed client fails without a word to Steam: nobody would end its session."""
    servers = FakeCM(answering(OURS))

    async def after() -> None:
        client = SteamClient(servers.transport())
        await poll(client)
        await client.close()
        await client.close()
        with pytest.raises(RequestFailedError, match="failed: closed after 1 attempt"):
            await poll(client)

    asyncio.run(after())

    assert servers.numbers == [9805, 9804]
    assert len(servers.dialled) == 1
    assert servers.open == 0


@pytest.mark.parametrize(
    ("reaction", "before", "after"),
    [
        pytest.param(welcoming(answering(OURS)), [], [], id="dialling"),
        pytest.param(sending(), [9805, 5514], [], id="logging on"),
        pytest.param(welcoming(sending()), [9805, 5514, 151], [706], id="asking"),
    ],
)
def test_closing_ends_a_call_under_way(
    reaction: Reaction, before: list[int], after: list[int]
) -> None:
    """Closing ends a call wherever it stands: it logs nothing on again and leaves nothing open."""
    waiting, closing = asyncio.Event(), asyncio.Event()

    def watched(received: Received) -> Iterable[bytes | None]:
        if servers.numbers == before:
            waiting.set()
        return reaction(received)

    servers = FakeCM(watched, welcoming(answering(OURS)))

    async def dial(url: str) -> Socket:
        if not before:
            waiting.set()
            await closing.wait()
        return await servers.dial(url)

    async def closed() -> None:
        client = SteamClient(servers.transport(dial=dial), LOGON)
        call = asyncio.create_task(poll(client))
        await waiting.wait()
        await client.close()
        closing.set()
        with pytest.raises(RequestFailedError):
            await call

    asyncio.run(asyncio.wait_for(closed(), 3))

    assert servers.numbers == before + after
    assert len(servers.dialled) == 1
    assert servers.open == 0


def test_a_call_beside_a_refused_logon_ends_with_the_block() -> None:
    """A call that waits its turn when a refused logon ends the block logs nothing on after it."""
    servers = FakeCM(welcoming(answering(OURS), eresult=84), welcoming(answering(OURS)))

    async def beside() -> list[object]:
        async with SteamClient(servers.transport(), LOGON) as client:
            calls = [asyncio.create_task(poll(client)) for _ in range(2)]
            await asyncio.wait(calls, return_when=asyncio.FIRST_COMPLETED)
        return [type(end) for end in await asyncio.gather(*calls, return_exceptions=True)]

    assert asyncio.run(beside()) == [LogonRefusedError, RequestFailedError]
    assert servers.numbers.count(5514) == 1
    assert servers.open == 0


def test_calls_over_a_real_socket() -> None:
    """The same holds over a real WebSocket: a drop and a silence lead to a server that answers."""
    servers = FakeCM(sending(None), sending(), answering(OURS))

    async def run() -> Reply[PollAnswer]:
        async with (
            servers.served() as dial,
            SteamClient(servers.transport(dial=dial), patience=0.5) as client,
        ):
            return await poll(client)

    assert asyncio.run(run()).body == OURS
    assert servers.numbers == [9805, 9804] * 3


def test_a_logon_sends_what_steam_clients_send() -> None:
    """A logon holds the fields ArchiSteamFarm's does, and its header names no account either."""
    servers = FakeCM(welcoming(answering(OURS)))

    assert polled(servers, logon=LOGON).body == OURS

    logon = servers.received[1]
    assert logon.number == 5514
    assert logon.header == CMsgProtoBufHeader(steamid=76561197960265728, client_sessionid=0)
    sent = CMsgClientLogon.FromString(logon.body)
    logon_id = sent.obfuscated_private_ip
    assert {field.name: value for field, value in sent.ListFields()} == {
        "access_token": LOGON.refresh_token,
        "machine_name": "steam-manager",
        "machine_id": sent.machine_id,
        "client_os_type": os_type() % 2**32,
        "client_language": "english",
        "protocol_version": 65581,
        "client_package_version": 1771,
        "obfuscated_private_ip": logon_id,
        "deprecated_obfustucated_private_ip": logon_id.v4,
        "should_remember_password": True,
        "supports_rate_limit_response": True,
        "chat_mode": 2,
        "account_name": "an account's name",
        "cell_id": 31,
        "ui_mode": 0,
        "gaming_device_type": 1,
        "steam2_ticket_request": False,
    }


def logons_sent(servers: FakeCM) -> list[CMsgClientLogon]:
    """
    Read the logons the servers got.

    :param servers: The servers.
    :return: Each logon, in order.
    """
    return [
        CMsgClientLogon.FromString(received.body)
        for received in servers.received
        if received.number == 5514
    ]


def test_a_logon_names_the_cell_id_steam_last_answered() -> None:
    """Each logon names the cell ID the last was answered with, the first naming 0."""
    servers = FakeCM(
        welcoming(sending(None), cell_id=31),
        welcoming(sending(None)),  # an answer without one leaves the last
        welcoming(answering(OURS), cell_id=4),
    )

    async def run() -> int:
        async with SteamClient(servers.transport(), replace(LOGON, cell_id=0)) as client:
            await poll(client)
            return client.cell_id

    assert asyncio.run(run()) == 4
    assert [sent.cell_id for sent in logons_sent(servers)] == [0, 31, 31]
    assert SteamClient(servers.transport()).cell_id == 0  # nobody is logged on


def test_the_servers_are_listed_for_the_cell_id_the_logon_names() -> None:
    """Steam lists the servers near the cell ID a logon names, and near 0 when nobody logs on."""
    servers = FakeCM(welcoming(answering(OURS)))

    polled(servers, logon=LOGON)
    polled(servers)

    assert servers.cells == ["31", "0"]


def logon_sent(machine_id: str) -> CMsgClientLogon:
    """
    Log on from a computer, and read what was sent.

    :param machine_id: The computer's machine ID.
    :return: The logon.
    """
    servers = FakeCM(welcoming(answering(OURS)))
    polled(servers, logon=replace(LOGON, machine_id=machine_id))
    return CMsgClientLogon.FromString(servers.received[1].body)


def test_the_machine_id_is_sent_as_three_hashes() -> None:
    """The machine ID takes the form Steam's client gives its own, and only hashes of it leave."""
    sent = logon_sent("a").machine_id

    hashed = rb"\x01%s\x00([0-9a-f]{40})\x00"
    form = b"".join(hashed % name for name in (b"BB3", b"FF2", b"3B3"))
    found = re.fullmatch(rb"\x00MessageObject\x00" + form + rb"\x08\x08", sent)
    assert found is not None
    assert found.groups() == tuple(
        hashlib.sha1(name + b"a", usedforsecurity=False).hexdigest().encode()
        for name in (b"BB3", b"FF2", b"3B3")
    )


def test_the_logon_id_is_stable_and_our_own() -> None:
    """One computer keeps its logon ID, another has another, and neither is ArchiSteamFarm's."""
    ids = [logon_sent(name).obfuscated_private_ip.v4 for name in ("a", "a", "b")]

    assert ids[0] == ids[1] != ids[2]
    assert not {0, 1242} & set(ids)  # unset, and ArchiSteamFarm's


def test_calls_after_a_logon_are_the_accounts() -> None:
    """A logged-on client's calls go by another number, and name the account and the session."""
    servers = FakeCM(welcoming(answering(OURS)))

    polled(servers, logon=LOGON)

    call = servers.received[2]
    assert call.number == 151
    assert (call.header.steamid, call.header.client_sessionid) == (LOGON.steamid, SESSION)
    assert call.header.target_job_name == f"{METHOD}#1"


def test_a_logon_answer_that_names_no_account_is_for_ours() -> None:
    """An answer that leaves out the account, as Steam's at times do, is the one logged on's."""
    servers = FakeCM(welcoming(answering(OURS), account=None))

    polled(servers, logon=LOGON)

    assert servers.numbers == [9805, 5514, 151, 706]
    assert {received.header.steamid for received in servers.received[2:]} == {LOGON.steamid}


def test_leaving_logs_off_then_closes() -> None:
    """A logged-on client logs off before it closes, and sends nothing Steam's friends see."""
    servers = FakeCM(welcoming(answering(OURS)))

    polled(servers, logon=LOGON)

    assert servers.numbers == [9805, 5514, 151, 706]
    off = servers.received[3]
    assert (off.header.steamid, off.header.client_sessionid) == (LOGON.steamid, SESSION)
    assert servers.open == 0


def test_a_refused_logon_says_its_result() -> None:
    """A logon Steam refuses ends the call at once, with the result and without a connection."""
    servers = FakeCM(welcoming(answering(OURS), eresult=5))

    with pytest.raises(LogonRefusedError) as caught:
        polled(servers, logon=LOGON)

    assert caught.value.eresult == 5
    assert str(caught.value) == "Steam refused the logon (EResult 5)"
    assert isinstance(caught.value, FetchError)
    assert servers.numbers == [9805, 5514]
    assert servers.open == 0


@pytest.mark.parametrize("eresult", [84, 87])
def test_a_throttled_logon_says_so(eresult: int) -> None:
    """A logon refused for too many attempts says that, since waiting is then what helps."""
    servers = FakeCM(welcoming(answering(OURS), eresult=eresult))

    with pytest.raises(LogonRefusedError) as caught:
        polled(servers, logon=LOGON)

    assert str(caught.value) == (
        f"Steam refused the logon after too many attempts (EResult {eresult})"
    )


def test_a_call_after_a_refused_logon_logs_on_again() -> None:
    """A refused logon leaves nothing behind that a later call would take for a session."""
    servers = FakeCM(welcoming(answering(OURS), eresult=84), welcoming(answering(OURS), eresult=1))

    async def twice() -> Reply[PollAnswer]:
        async with SteamClient(servers.transport(), LOGON) as client:
            with pytest.raises(LogonRefusedError):
                await poll(client)
            return await poll(client)

    assert asyncio.run(twice()).body == OURS
    assert servers.numbers == [9805, 5514, 9805, 5514, 151, 706]


LOCKDOWN: Final = 0x0080_0000
"""The account flag (``EAccountFlags``) of an account Steam has locked."""


@pytest.mark.parametrize(
    "reaction",
    [
        welcoming(answering(OURS), flags=LOCKDOWN, locked=None),
        welcoming(answering(OURS), locked=True),
    ],
    ids=["by its flags", "by its state"],
)
def test_a_locked_account_is_asked_nothing(reaction: Reaction) -> None:
    """An account Steam has locked is logged off again, and its call is never made."""
    servers = FakeCM(reaction)

    with pytest.raises(AccountLockedError) as caught:
        polled(servers, logon=LOGON)

    assert str(caught.value) == "Steam has locked this account, as the Steam client explains"
    assert isinstance(caught.value, FetchError)
    assert servers.numbers == [9805, 5514, 706]
    assert servers.open == 0


def test_a_logon_refused_to_a_locked_account_says_so() -> None:
    """A logon refused with 73 (AccountLockedDown) tells of the lock, not of a refusal."""
    servers = FakeCM(welcoming(answering(OURS), eresult=73))

    with pytest.raises(AccountLockedError):
        polled(servers, logon=LOGON)

    assert servers.numbers == [9805, 5514]


@pytest.mark.parametrize("together", [True, False])
def test_the_state_is_read_wherever_it_comes(*, together: bool) -> None:
    """The state counts beside the logon's answer or later, behind megabytes of licenses."""
    welcome = [
        packed(751, CMsgClientLogonResponse(eresult=1)),
        packed(780, bytes(2**22)),
        packed(5430, CMsgClientIsLimitedAccount(bis_locked_account=True)),
    ]
    frames = [bundled(*welcome)] if together else welcome
    servers = FakeCM(lambda received: frames if received.number == 5514 else ())

    with pytest.raises(AccountLockedError):
        polled(servers, logon=LOGON)


@pytest.mark.parametrize("instead", [(), (b"junk",)], ids=["nothing", "an unreadable message"])
def test_a_state_that_never_comes_holds_up_no_call(instead: Iterable[bytes]) -> None:
    """Without the account's state, a server is asked all the same, over the same connection."""
    welcome = bundled(packed(751, CMsgClientLogonResponse(eresult=1)), *instead)
    answer = answering(OURS)
    servers = FakeCM(lambda received: [welcome] if received.number == 5514 else answer(received))

    assert polled(servers, logon=LOGON).body == OURS

    assert servers.numbers == [9805, 5514, 151, 706]


def test_the_state_is_waited_for_once() -> None:
    """A session's later calls go by what the first one heard, and wait for nothing."""
    servers = FakeCM(welcoming(answering(OURS)))

    async def twice() -> Reply[PollAnswer]:
        async with SteamClient(servers.transport(), LOGON) as client:
            await poll(client)
            return await poll(client)

    # Well under the ten seconds another state would be waited for.
    assert asyncio.run(asyncio.wait_for(twice(), 3)).body == OURS


@pytest.mark.parametrize("locked", [True, False, None])
def test_the_debug_log_tells_what_steam_says_of_a_lock(
    *, locked: bool | None, caplog: pytest.LogCaptureFixture
) -> None:
    """It holds the account's flags, and tells a state that came from one that never did."""
    servers = FakeCM(welcoming(answering(OURS), flags=0x200, locked=locked))

    with caplog.at_level(logging.DEBUG), contextlib.suppress(AccountLockedError):
        polled(servers, logon=LOGON)

    assert "account flags 0x200" in caplog.text
    assert f"locked: {locked}" in caplog.text
    assert "its licenses came: True" in caplog.text


def test_a_server_lost_before_the_state_is_left_for_another() -> None:
    """A connection dropped right after the logon goes elsewhere, ten seconds after it."""

    def lost(received: Received) -> list[bytes | None]:
        return [welcomed(account=ACCOUNT, locked=None), None] if received.number == 5514 else []

    clock = FakeClock()
    servers = FakeCM(lost, welcoming(answering(OURS)))

    assert polled(servers, servers.transport(clock), LOGON).body == OURS

    assert servers.numbers.count(5514) == 2
    assert clock.sleeps == [10.0]


def test_a_lost_server_leaves_nothing_for_the_next() -> None:
    """The rest of a frame goes with its server: the next logon waits for its own answer."""
    over = packed(757, CMsgClientLoggedOff(eresult=34))
    stale = packed(751, CMsgClientLogonResponse(eresult=5))
    servers = FakeCM(welcoming(sending(bundled(over, stale))), welcoming(answering(OURS)))

    assert polled(servers, logon=LOGON).body == OURS


def test_what_a_lost_server_told_doesnt_stand_for_the_next() -> None:
    """Each logon hears the account's state anew: a lock can have come since the last."""
    servers = FakeCM(welcoming(sending(None)), welcoming(answering(OURS), locked=True))

    with pytest.raises(AccountLockedError):
        polled(servers, logon=LOGON)

    assert servers.numbers == [9805, 5514, 151, 9805, 5514, 706]


@pytest.mark.parametrize("flags", [LOCKDOWN, 0], ids=["locked by its flags", "not known yet"])
def test_a_locked_account_can_be_asked_all_the_same(flags: int) -> None:
    """A call meant for a locked account too is made, without waiting for the state."""
    servers = FakeCM(welcoming(answering(OURS), flags=flags, locked=None))

    async def ask() -> Reply[PollAnswer]:
        async with SteamClient(servers.transport(), LOGON) as client:
            return await client.call(
                METHOD, PollRequest(), PollAnswer, interval=0.0, even_locked=True
            )

    # Well under the ten seconds the state would be waited for.
    assert asyncio.run(asyncio.wait_for(ask(), 3)).body == OURS


def test_a_state_passed_over_is_remembered() -> None:
    """A lock Steam told of during a call for a locked account too stops the next call."""
    servers = FakeCM(welcoming(answering(OURS), locked=True))

    async def twice() -> None:
        async with SteamClient(servers.transport(), LOGON) as client:
            await client.call(METHOD, PollRequest(), PollAnswer, interval=0.0, even_locked=True)
            with pytest.raises(AccountLockedError):
                await poll(client)

    # Well under the ten seconds another state would be waited for.
    asyncio.run(asyncio.wait_for(twice(), 3))

    assert servers.numbers == [9805, 5514, 151, 706]


def licenses_after_a_call(servers: FakeCM) -> CMsgClientLicenseList | None:
    """
    Log on, call a method once and read the licenses.

    :param servers: The servers.
    :return: The licenses the connection keeps.
    """

    async def run() -> CMsgClientLicenseList | None:
        async with SteamClient(servers.transport(), LOGON) as client:
            assert client.licenses is None
            assert (await poll(client)).body == OURS
            return client.licenses

    # Well under the ten seconds either message would be waited for.
    return asyncio.run(asyncio.wait_for(run(), 3))


@pytest.mark.parametrize("together", [True, False])
@pytest.mark.parametrize("first", [780, 5430])
def test_a_logon_brings_the_licenses(first: int, *, together: bool) -> None:
    """Steam sends the licenses unasked, before the account's state or after it."""
    unasked = [packed(780, LICENSES), packed(5430, CMsgClientIsLimitedAccount())]
    if first == 5430:
        unasked.reverse()
    welcome = [packed(751, CMsgClientLogonResponse(eresult=1)), *unasked]
    frames = [bundled(*welcome)] if together else welcome
    answer = answering(OURS)
    servers = FakeCM(lambda received: frames if received.number == 5514 else answer(received))

    assert licenses_after_a_call(servers) == LICENSES

    assert servers.numbers == [9805, 5514, 151, 706]


def test_a_call_waits_for_the_licenses() -> None:
    """Licenses that come well after the account's state still come before the call is made."""
    answer = answering(OURS)

    def late(received: Received) -> Iterable[bytes | None]:
        return [packed(780, LICENSES)] if received.number == 703 else answer(received)

    servers = FakeCM(welcoming(late, heartbeat=1, licenses=None))

    assert licenses_after_a_call(servers) == LICENSES

    assert servers.numbers == [9805, 5514, 703, 151, 706]


TOKEN: Final = 2**63 + 5
"""A package's access token."""
PACKAGES: Final = CMsgClientPICSProductInfoRequest(
    packages=[CMsgClientPICSProductInfoRequest.PackageInfo(packageid=17906, access_token=TOKEN)]
)
"""A request for what a package holds."""
WHOLE: Final = CMsgClientPICSProductInfoResponse(
    packages=[
        CMsgClientPICSProductInfoResponse.PackageInfo(packageid=number) for number in (1, 2, 3)
    ]
)
"""An answer about three packages."""
PARTS: Final = [
    CMsgClientPICSProductInfoResponse(packages=[package], response_pending=pending)
    for package, pending in zip(WHOLE.packages, [True, True, None], strict=True)
]
""":data:`WHOLE` in three parts, each but the last saying that another follows."""


async def ask_info(
    transport: Transport, patience: float = 0.05
) -> CMsgClientPICSProductInfoResponse:
    """
    Log on as Steam's anonymous user, ask what a package holds and close.

    :param transport: Reaches the servers.
    :param patience: The seconds a server may take.
    :return: The answer.
    """
    async with (
        asyncio.timeout(10),
        SteamClient(transport, Anonymous(), patience=patience) as client,
    ):
        return await client.product_info(PACKAGES, interval=0.0)


def test_an_anonymous_logon_names_nobody() -> None:
    """The anonymous user's logon tells nothing of an account, nor of this computer's own."""
    # The server also speaks of a locked account, which is none of this session's business.
    welcome = welcoming(informing(WHOLE), account=Anonymous.steamid, flags=LOCKDOWN, locked=True)
    servers = FakeCM(welcome)

    assert asyncio.run(ask_info(servers.transport())) == WHOLE

    assert servers.numbers == [9805, 5514, 8903, 706]
    logon, asked = servers.received[1], servers.received[2]
    assert logon.header == CMsgProtoBufHeader(steamid=0x01A0000000000000, client_sessionid=0)
    assert CMsgClientLogon.FromString(logon.body) == CMsgClientLogon(
        protocol_version=65581,
        cell_id=0,
        client_os_type=os_type() % 2**32,
        client_language="english",
    )
    assert (asked.header.steamid, asked.header.client_sessionid) == (Anonymous.steamid, SESSION)
    assert CMsgClientPICSProductInfoRequest.FromString(asked.body) == PACKAGES


def test_an_anonymous_logon_waits_its_turn() -> None:
    """It leaves the ten seconds between two logons after an account's, as another would."""
    clock = FakeClock()
    servers = FakeCM(welcoming(answering(OURS)), welcoming(informing(WHOLE)))
    transport = servers.transport(clock)

    async def both() -> None:
        async with SteamClient(transport, LOGON) as client:
            await poll(client)
        await ask_info(transport)

    asyncio.run(both())

    assert clock.sleeps == [10.0]


@pytest.mark.parametrize(
    ("eresult", "why"),
    [
        (5, "Steam refused the anonymous logon (EResult 5)"),
        (73, "Steam refused the anonymous logon (EResult 73)"),
        (84, "Steam refused the anonymous logon after too many attempts (EResult 84)"),
    ],
)
def test_a_refused_anonymous_logon_says_whose_it_was(eresult: int, why: str) -> None:
    """Its refusal can't be taken for the account's, nor 73 for a lock of the account."""
    servers = FakeCM(welcoming(informing(WHOLE), eresult=eresult))

    with pytest.raises(LogonRefusedError) as caught:
        asyncio.run(ask_info(servers.transport()))

    assert (caught.value.eresult, str(caught.value)) == (eresult, why)
    assert servers.numbers == [9805, 5514]


@pytest.mark.parametrize("eresult", [None, 1])
def test_an_answer_in_parts_is_put_together(eresult: int | None) -> None:
    """Steam sends a long answer in several messages, each saying whether another follows."""
    servers = FakeCM(welcoming(informing(*PARTS, eresult=eresult)))

    assert asyncio.run(ask_info(servers.transport())) == WHOLE


def test_an_answer_to_another_request_is_passed_over() -> None:
    """Each answer names the request it is for: another's isn't put together with this one's."""

    def react(received: Received) -> list[bytes]:
        if received.number != PRODUCT_INFO:
            return []
        job, others = received.header.jobid_source, CMsgClientPICSProductInfoResponse()
        others.packages.add(packageid=4)
        return [
            packed(8904, others, CMsgProtoBufHeader(jobid_target=job + 1)),
            packed(8904, WHOLE, CMsgProtoBufHeader(jobid_target=job)),
        ]

    assert asyncio.run(ask_info(FakeCM(welcoming(react)).transport())) == WHOLE


def test_a_server_lost_between_two_parts_is_left_for_another() -> None:
    """Half an answer isn't taken for the whole: another server is asked for all of it."""
    servers = FakeCM(welcoming(informing(PARTS[0], None)), welcoming(informing(*PARTS)))

    assert asyncio.run(ask_info(servers.transport())) == WHOLE

    assert servers.numbers == [9805, 5514, 8903, 9805, 5514, 8903, 706]


def test_product_info_from_a_failing_server_is_asked_elsewhere() -> None:
    """An answer whose header says that its server can't serve now isn't taken for Steam's."""
    failing = informing(CMsgClientPICSProductInfoResponse(), eresult=20)
    servers = FakeCM(welcoming(failing), welcoming(informing(WHOLE)))

    assert asyncio.run(ask_info(servers.transport())) == WHOLE

    assert servers.numbers == [9805, 5514, 8903, 706] * 2  # each left with a word: 706 logs off


@pytest.mark.parametrize("before", [(), PARTS[:1]], ids=["at once", "after a part"])
def test_product_info_that_steam_refuses_is_an_error(
    before: Sequence[CMsgClientPICSProductInfoResponse],
) -> None:
    """It isn't taken for an answer about nothing, and no other server is asked the same."""
    refused = informing(CMsgClientPICSProductInfoResponse(), eresult=84)
    servers = FakeCM(
        welcoming(lambda received: [*informing(*before)(received), *refused(received)])
    )

    with pytest.raises(
        RequestFailedError,
        match=r"^CALL ClientPICSProductInfo failed: EResult 84 after 1 attempt$",
    ):
        asyncio.run(ask_info(servers.transport()))

    assert servers.numbers == [9805, 5514, 8903, 706]


def test_each_part_of_an_answer_may_take_as_long_as_a_whole_one() -> None:
    """A long answer over a slow line isn't cut short while its parts keep coming."""
    servers = FakeCM(welcoming(informing(*PARTS)))

    async def dial(url: str) -> Socket:
        socket = await servers.dial(url)
        receive = socket.recv

        async def slowly(decode: Literal[False]) -> bytes:
            await asyncio.sleep(0.4)
            return await receive(decode=decode)

        return cast("Socket", SimpleNamespace(send=socket.send, recv=slowly, close=socket.close))

    # Three parts take 1.2 seconds, and a server may take one.
    assert asyncio.run(ask_info(servers.transport(dial=dial), patience=1.0)) == WHOLE

    assert servers.numbers == [9805, 5514, 8903, 706]


def test_a_logon_nobody_answers_goes_elsewhere() -> None:
    """A server that never answers a logon is left for another once the patience runs out."""
    servers = FakeCM(sending(), welcoming(answering(OURS)))

    assert polled(servers, logon=LOGON).body == OURS
    assert servers.numbers == [9805, 5514, 9805, 5514, 151, 706]


@pytest.mark.parametrize("eresult", [48, 20])
def test_a_logon_told_to_go_elsewhere_does(eresult: int) -> None:
    """A server too busy for a logon is left for another, ten seconds after it was asked."""
    clock = FakeClock()
    servers = FakeCM(welcoming(sending(), eresult=eresult), welcoming(answering(OURS)))

    assert polled(servers, servers.transport(clock), LOGON).body == OURS
    assert len(set(servers.dialled)) == 2
    assert clock.sleeps == [10.0]


def test_a_session_steam_ends_is_begun_again() -> None:
    """A client Steam logs off, as when another logs on with its ID, logs on anew for its call."""
    over = packed(757, CMsgClientLoggedOff(eresult=34))
    servers = FakeCM(welcoming(sending(over)), welcoming(answering(OURS)))

    assert polled(servers, logon=LOGON).body == OURS

    assert servers.numbers == [9805, 5514, 151, 706, 9805, 5514, 151, 706]
    assert servers.received[4].header == CMsgProtoBufHeader()  # it knows no session yet
    with pytest.raises(RequestFailedError) as caught:
        polled(FakeCM(welcoming(sending(over))), logon=LOGON)
    assert caught.value.reason == "logged off, EResult 34"


def test_a_logged_on_client_keeps_its_session_alive() -> None:
    """Between calls, a logged-on client sends the heartbeat the server asked for."""
    servers = FakeCM(welcoming(answering(OURS), heartbeat=1))

    async def wait() -> int:
        async with SteamClient(servers.transport(), LOGON) as client:
            await poll(client)
            await asyncio.sleep(1.2)
        await asyncio.sleep(0)
        return len(asyncio.all_tasks())

    assert asyncio.run(wait()) == 1  # its own: the heartbeat's ended with the client

    assert servers.numbers == [9805, 5514, 151, 703, 706]
    beat = servers.received[3]
    assert (beat.header.steamid, beat.header.client_sessionid) == (LOGON.steamid, SESSION)


def test_no_heartbeat_is_sent_unasked() -> None:
    """A server that names no interval gets no heartbeat, rather than one after the other."""
    servers = FakeCM(welcoming(answering(OURS), heartbeat=0))

    async def wait() -> None:
        async with SteamClient(servers.transport(), LOGON) as client:
            await poll(client)
            await asyncio.sleep(0.05)

    asyncio.run(wait())

    assert 703 not in servers.numbers


def test_a_heartbeat_ends_quietly_with_its_connection(caplog: pytest.LogCaptureFixture) -> None:
    """A connection lost between two heartbeats is found by the next call, not by an error."""
    servers = FakeCM(welcoming(answering(OURS), heartbeat=1))

    async def lose() -> None:
        async with SteamClient(servers.transport(), LOGON) as client:
            await poll(client)
            for socket in servers.sockets:
                await socket.close()
            await asyncio.sleep(1.2)
            await poll(client)

    asyncio.run(lose())
    gc.collect()  # what a task nobody awaited raised is logged when the task goes

    assert servers.numbers == [9805, 5514, 151, 9805, 5514, 151, 706]
    assert "never retrieved" not in caplog.text


def test_a_logon_cut_short_leaves_no_connection() -> None:
    """A call cancelled while it logs on leaves no half-open session for the next one."""
    servers = FakeCM(sending(), welcoming(answering(OURS)))

    async def cut() -> Reply[PollAnswer]:
        async with SteamClient(servers.transport(), LOGON) as client:
            with pytest.raises(TimeoutError):
                async with asyncio.timeout(0.05):
                    await poll(client)
            assert servers.open == 0
            return await poll(client)

    assert asyncio.run(cut()).body == OURS


@pytest.mark.parametrize(
    ("system", "version", "expected"),
    [
        ("win32", "26300", 20),
        ("win32", "22000", 20),
        ("win32", "19045", 16),
        ("darwin", "12.7", -77),
        ("darwin", "15.2", -71),
        ("darwin", "26.0", -69),
        ("darwin", "99.0", -102),
        ("linux", "5.4.0-216-generic", -185),
        ("linux", "5.10.0-36-amd64", -182),
        ("linux", "5.15.0-91-generic", -186),
        ("linux", "6.8.0", -184),
        ("linux", "7.1-rc2", -183),
        ("linux", "99.1", -203),
        ("freebsd14", "14.2-RELEASE", -1),
    ],
)
def test_os_type_of_each_system(
    monkeypatch: pytest.MonkeyPatch, system: str, version: str, expected: int
) -> None:
    """Each system has Steam's number for its version, or its family's when that isn't listed."""
    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(platform, "release", lambda: version)
    monkeypatch.setattr(platform, "mac_ver", lambda: (version, ("", "", ""), ""))
    if system == "win32":
        build = SimpleNamespace(build=int(version))
        monkeypatch.setattr(sys, "getwindowsversion", lambda: build, raising=False)

    assert os_type() == expected


@settings(deadline=None)
@given(secret=SECRETS)
def test_nothing_a_call_carries_ever_shows(secret: str) -> None:
    """No log line, error or repr holds what a logon or a call sent, or what an answer brought."""
    answer = PollAnswer(refresh_token=secret)
    logon = Logon(LOGON.steamid, secret, f"machine-{secret}", f"name-{secret}")

    async def run(servers: FakeCM) -> None:
        logging.getLogger(__name__).info("%r", logon)
        async with SteamClient(servers.transport(), logon) as client:
            logging.getLogger(__name__).info("%r", await poll(client, secret.encode()))

    shown = [
        everything_shown(run(FakeCM(reaction)))
        for reaction in (
            welcoming(answering(answer)),
            welcoming(answering(answer), eresult=5),
            welcoming(answering(answer, eresult=48)),
            welcoming(answering(b"\xff\xff" + secret.encode())),
            welcoming(sending(None)),
        )
    ]

    assert "Reply(eresult=1)" in shown[0]
    assert "refused the logon" in shown[1]
    assert all("after 3 attempts" in text for text in shown[2:])
    assert secret not in "".join(shown)


def test_a_packages_token_never_shows() -> None:
    """No log line or error holds the token a package is asked about with."""
    shown = everything_shown(ask_info(FakeCM(welcoming(sending())).transport()))

    assert "CALL ClientPICSProductInfo" in shown
    assert "after 3 attempts" in shown
    assert str(TOKEN) not in shown
