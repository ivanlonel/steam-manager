"""Speak to Steam's client servers: the protocol Steam's own client uses, over a WebSocket."""

import asyncio
import contextlib
import gzip
import logging
import random
import secrets
import struct
import zlib
from dataclasses import dataclass, field
from enum import IntEnum
from typing import TYPE_CHECKING, Final, Self

from google.protobuf.message import DecodeError, Message
from websockets.exceptions import WebSocketException

from steam_manager.steam._client_pb2 import CMsgClientHello, CMsgMulti, CMsgProtoBufHeader
from steam_manager.steam.webapi import call
from steam_manager.transport import RequestFailedError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Iterator

    import httpx2

    from steam_manager.transport import Socket, Transport

__all__ = ["MOST_SERVERS", "PATIENCE_SECONDS", "PROTOCOL_VERSION", "Reply", "SteamClient"]

PROTOCOL_VERSION: Final = 65580
"""The version of the protocol spoken, the one SteamKit speaks."""
PATIENCE_SECONDS: Final = 10.0
"""How long a server may take to answer before another is asked."""
MOST_SERVERS: Final = 3
"""The most servers one call is made to."""
LIST_INTERVAL: Final = 1.0
"""The seconds to leave after the previous Web API request before the servers are listed."""
ELSEWHERE: Final = frozenset({20, 48})
"""The results of a server that can't serve now: ServiceUnavailable and TryAnotherCM."""
_TURNS: Final = "Steam's client servers"
"""What the calls take turns of, whichever server each goes to."""
_CALL: Final = "CALL"
"""What a failed call's error says where a failed request's names its HTTP method."""
_PROTOBUF: Final = 0x8000_0000
"""The bit of a message's number that says its header and body are protobuf."""
_UNREADABLE: Final = (DecodeError, struct.error, zlib.error, gzip.BadGzipFile, EOFError)
"""What reading a message raises when it isn't one."""

_LOGGER: Final = logging.getLogger(__name__)


class _Kind(IntEnum):
    """The numbers of the messages used (``EMsg``)."""

    MULTI = 1
    ANSWER = 147  # ServiceMethodResponse
    LOGON_ANSWER = 751  # ClientLogOnResponse
    CALL = 9804  # ServiceMethodCallFromClientNonAuthed
    HELLO = 9805


class _LostError(Exception):
    """The connection is of no more use. Says why, and never what it carried."""


@dataclass(frozen=True, slots=True)
class Reply[M: Message]:
    """What a method answered."""

    eresult: int
    """Steam's result (``EResult``): 1 when it did what was asked."""
    body: M = field(repr=False)
    """The answer, empty when Steam refused. It can hold a token, so it is never shown."""


def _packed(kind: _Kind, body: Message, header: CMsgProtoBufHeader | None = None) -> bytes:
    """
    Pack a message the way it is sent.

    :param kind: Its number.
    :param body: Its body.
    :param header: Its header, or ``None`` for an empty one.
    :return: The frame.
    """
    head = b"" if header is None else header.SerializeToString()
    return struct.pack("<II", kind | _PROTOBUF, len(head)) + head + body.SerializeToString()


def _unpacked(frame: bytes) -> Iterator[tuple[int, CMsgProtoBufHeader, bytes]]:
    """
    Read a frame: one message, or the several a ``Multi`` holds.

    :param frame: The frame.
    :yield: Each message's number, header and body.
    :raise _LostError: When the server answers in the old format, as one that is failing does.
    """
    number, length = struct.unpack_from("<II", frame)
    if not number & _PROTOBUF:
        # Only a failing server's answer to a logon comes without protobuf, even to a client that
        # didn't log on, as node-steam-session found. Any other such message is of no interest.
        if number == _Kind.LOGON_ANSWER:
            message = "a failing server"
            raise _LostError(message)
        return
    header, body = CMsgProtoBufHeader.FromString(frame[8 : 8 + length]), frame[8 + length :]
    if number != _Kind.MULTI | _PROTOBUF:
        yield number ^ _PROTOBUF, header, body
        return
    bundle = CMsgMulti.FromString(body)
    messages = bundle.message_body
    if bundle.size_unzipped:
        messages = gzip.decompress(messages)
    start = 0
    while start < len(messages):
        (size,) = struct.unpack_from("<I", messages, start)
        yield from _unpacked(messages[start + 4 : start + 4 + size])
        start += 4 + size


def _lists_servers(response: httpx2.Response) -> str | None:
    """
    Tell whether Steam's list of client servers holds any.

    :param response: The list.
    :return: ``None`` when it does, else what is wrong with it.
    """
    return None if response.json()["response"].get("serverlist") else "no servers"


class SteamClient:
    """
    A connection to one of Steam's client servers, opened by the first call that needs it.

    A server that can't be reached, drops the connection, stays silent, says to go elsewhere or
    sends what can't be read is left for another, and the call is made again: three servers at
    most, or two when the transport is told to retry once. Calls take turns.

    It sends what it is asked to and nothing else: no online status and no game.
    """

    def __init__(self, transport: Transport, *, patience: float = PATIENCE_SECONDS) -> None:
        """
        Prepare a connection, without opening it.

        :param transport: Lists the servers and reaches them.
        :param patience: The seconds a server may take to answer.
        """
        self._transport = transport
        self._patience = patience
        self._servers: list[str] = []
        self._socket: Socket | None = None
        self._turn = asyncio.Lock()

    async def __aenter__(self) -> Self:
        """
        Use the connection for a block, which closes it at its end.

        :return: This client.
        """
        return self

    async def __aexit__(self, *_error: object) -> None:
        r"""
        Close the connection.

        :param \*_error: What ended the block.
        """
        await self.close()

    async def close(self) -> None:
        """Close the connection, if one is open; a later call opens another."""
        socket, self._socket = self._socket, None
        if socket is not None:
            with contextlib.suppress(WebSocketException, OSError):
                await socket.close()

    async def call[M: Message](
        self, method: str, request: Message, answer: type[M], *, interval: float
    ) -> Reply[M]:
        """
        Call one of Steam's methods.

        :param method: The method, such as ``Authentication.BeginAuthSessionViaQR``.
        :param request: What it takes.
        :param answer: The kind of message it answers with.
        :param interval: The seconds to leave after the previous call ended.
        :return: What it answered, a refusal included.
        :raise RequestFailedError: When no server answered.
        """
        most = min(1 + self._transport.retries, MOST_SERVERS)
        attempt = 0
        async with self._turn:
            while True:
                attempt += 1
                try:
                    async with self._transport.paced(_TURNS, interval):
                        reply = await self._ask(method, request, answer)
                except _LostError as lost:
                    reason = str(lost)
                else:
                    _LOGGER.debug("%s -> EResult %d", method, reply.eresult)
                    return reply
                await self.close()
                if attempt >= most:
                    raise RequestFailedError(
                        _CALL, method, status=None, reason=reason, attempts=attempt
                    )
                _LOGGER.warning(
                    "%s: %s, trying another server (%d of %d)", method, reason, attempt, most - 1
                )

    async def _ask[M: Message](self, method: str, request: Message, answer: type[M]) -> Reply[M]:
        """
        Call a method on the open connection, opening one first when there is none.

        :param method: The method.
        :param request: What it takes.
        :param answer: The kind of message it answers with.
        :return: What it answered.
        :raise _LostError: When this server is of no use.
        """
        socket = self._socket or await self._connect()
        job = secrets.randbits(63)
        asking = CMsgProtoBufHeader(jobid_source=job, target_job_name=f"{method}#1")
        async with self._patiently():
            await socket.send(_packed(_Kind.CALL, request, asking))
            while True:
                for kind, header, body in _unpacked(await socket.recv(decode=False)):
                    if kind == _Kind.ANSWER and header.jobid_target == job:
                        if header.eresult in ELSEWHERE:
                            message = f"EResult {header.eresult}"
                            raise _LostError(message)
                        return Reply(header.eresult, answer.FromString(body))

    async def _connect(self) -> Socket:
        """
        Open a connection to a server not tried yet, and say hello.

        :return: The connection.
        :raise _LostError: When this server can't be reached.
        """
        if not self._servers:
            self._servers = await self._listed()
        try:
            socket = await self._transport.dial(f"wss://{self._servers.pop()}/cmsocket/")
        except RequestFailedError as error:
            raise _LostError(error.reason) from None
        self._socket = socket
        async with self._patiently():
            await socket.send(
                _packed(_Kind.HELLO, CMsgClientHello(protocol_version=PROTOCOL_VERSION))
            )
        return socket

    async def _listed(self) -> list[str]:
        """
        Ask Steam for its client servers, the least loaded near here.

        :return: Each one's host and port, in a random order.
        """
        response = await call(
            self._transport,
            "ISteamDirectory",
            "GetCMListForConnect",
            interval=LIST_INTERVAL,
            params={
                "cellid": "0",
                "cmtype": "websockets",
                "realm": "steamglobal",
                "maxcount": "20",
            },
            check=_lists_servers,
        )
        servers = [server["endpoint"] for server in response.json()["response"]["serverlist"]]
        random.shuffle(servers)
        return servers

    @contextlib.asynccontextmanager
    async def _patiently(self) -> AsyncGenerator[None]:
        """
        Turn silence, and whatever a lost connection or a wrong message raises, into one error.

        :yield: Once, for the block that talks to the server.
        :raise _LostError: When the block raised one of those, or took too long.
        """
        try:
            async with asyncio.timeout(self._patience):
                yield
        except _UNREADABLE:
            message = "an unreadable message"
            raise _LostError(message) from None
        except (WebSocketException, OSError) as error:
            raise _LostError(type(error).__name__) from None
