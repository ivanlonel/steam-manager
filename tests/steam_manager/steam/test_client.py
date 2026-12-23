"""Tests for the connection to Steam's client servers: calls, and what a lost server does."""

import asyncio
import gzip
import logging
import re
import struct
from typing import TYPE_CHECKING, Final
lazy from collections.abc import Iterator

import pytest
from hypothesis import given, settings

from steam_manager.steam._client_pb2 import (
    CAuthentication_PollAuthSessionStatus_Request as PollRequest,
)
from steam_manager.steam._client_pb2 import (
    CAuthentication_PollAuthSessionStatus_Response as PollAnswer,
)
from steam_manager.steam._client_pb2 import CMsgClientHello, CMsgMulti, CMsgProtoBufHeader
from steam_manager.steam.client import SteamClient
from steam_manager.transport import RequestFailedError
from tests._fakes import FakeClock
from tests.steam_manager._cm import FakeCM, answering, bundled, packed, reply, sending
from tests.steam_manager.test_transport import SECRETS, everything_shown

if TYPE_CHECKING:
    from steam_manager.steam.client import Reply
    from steam_manager.transport import Transport
    from tests.steam_manager._cm import Reaction, Received

METHOD: Final = "Authentication.PollAuthSessionStatus"
"""The method the tests call."""
OURS: Final = PollAnswer(new_challenge_url="ours")
"""The answer a call is after."""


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


def polled(servers: FakeCM, transport: Transport | None = None) -> Reply[PollAnswer]:
    """
    Connect, call a method once and close.

    :param servers: The servers.
    :param transport: Reaches them, or ``None`` for the usual one.
    :return: The answer.
    """

    async def run() -> Reply[PollAnswer]:
        async with (
            asyncio.timeout(3),
            SteamClient(transport or servers.transport(), patience=0.05) as client,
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
    assert CMsgClientHello.FromString(hello.body) == CMsgClientHello(protocol_version=65580)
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


def test_a_closed_client_connects_again() -> None:
    """A call after the connection was closed opens another, as a page's later poll does."""
    servers = FakeCM(answering(OURS))

    async def twice() -> None:
        client = SteamClient(servers.transport())
        await poll(client)
        await client.close()
        assert servers.open == 0
        await poll(client)
        await client.close()
        await client.close()

    asyncio.run(twice())

    assert servers.numbers == [9805, 9804, 9805, 9804]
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


@settings(deadline=None)
@given(secret=SECRETS)
def test_nothing_a_call_carries_ever_shows(secret: str) -> None:
    """No log line, error or repr holds what a call sent or what its answer brought."""
    answer = PollAnswer(refresh_token=secret)
    shown = []
    for reaction in (
        answering(answer),
        answering(answer, eresult=48),
        answering(b"\xff\xff" + secret.encode()),
        sending(None),
    ):

        async def run(servers: FakeCM) -> None:
            async with SteamClient(servers.transport()) as client:
                logging.getLogger(__name__).info("%r", await poll(client, secret.encode()))

        shown.append(everything_shown(run(FakeCM(reaction))))

    assert "Reply(eresult=1)" in shown[0]
    assert all("after 3 attempts" in text for text in shown[1:])
    assert secret not in "".join(shown)
