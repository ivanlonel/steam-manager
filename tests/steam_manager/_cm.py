"""A fake of Steam's client servers, in memory or over a real WebSocket on this computer."""

import asyncio
import contextlib
import gzip
import struct
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, Literal

import httpx2
from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosedError

from steam_manager.steam._client_pb2 import (
    CMsgClientIsLimitedAccount,
    CMsgClientLicenseList,
    CMsgClientLogonResponse,
    CMsgMulti,
    CMsgProtoBufHeader,
)
from steam_manager.transport import Transport, open_socket
from tests._fakes import FakeClock

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable, Iterator

    from google.protobuf.message import Message
    from websockets.asyncio.server import ServerConnection

    from steam_manager.transport import Socket

LOGON: Final = 5514
"""The number of a logon."""
PRODUCT_INFO: Final = 8903
"""The number of a request for what packages hold, or what Steam tells of apps."""
PROTOBUF: Final = 0x8000_0000
"""The bit of a message's number that says its header and body are protobuf."""
CALLS: Final = frozenset({151, 9804})
"""The numbers of a method call: a logged-on client's, and any other's."""
SESSION: Final = 4321
"""The session number each logon gets."""
ACCOUNT: Final = 76561197960287930
"""The account a server says is logged on, unless a test names another."""
LICENSES: Final = CMsgClientLicenseList(
    eresult=1,
    licenses=[
        CMsgClientLicenseList.License(
            package_id=17906,
            time_created=1_325_376_000,
            payment_method=1024,
            flags=8,
            purchase_country_code="BR",
            license_type=1,
            access_token=2**63 + 5,
        ),
        CMsgClientLicenseList.License(
            package_id=17906,
            time_created=1_400_023_800,
            payment_method=1,
            flags=0,
            purchase_country_code="BR",
            license_type=1,
            access_token=2**63 + 5,
        ),
    ],
)
"""The account's licenses, unless a test names others: two of one package, the first expired."""


@dataclass(frozen=True, slots=True)
class Received:
    """A message a client sent."""

    number: int
    """Its number (``EMsg``), without the protobuf bit."""
    header: CMsgProtoBufHeader
    """Its header."""
    body: bytes
    """Its body."""


type Reaction = Callable[[Received], Iterable[bytes | None]]
"""What a server sends for each message it gets; ``None`` drops the connection."""


def packed(
    number: int, body: Message | bytes = b"", header: CMsgProtoBufHeader | None = None
) -> bytes:
    """
    Pack a message as both sides send it.

    :param number: Its number.
    :param body: Its body.
    :param header: Its header, or ``None`` for an empty one.
    :return: The frame.
    """
    head = b"" if header is None else header.SerializeToString()
    content = body if isinstance(body, bytes) else body.SerializeToString()
    return struct.pack("<II", number | PROTOBUF, len(head)) + head + content


def bundled(*messages: bytes, zipped: bool = True) -> bytes:
    r"""
    Put messages into one, as a server does with several at once.

    :param \*messages: The messages, each packed.
    :param zipped: Whether to compress them.
    :return: The frame.
    """
    content = b"".join(struct.pack("<I", len(message)) + message for message in messages)
    if not zipped:
        return packed(1, CMsgMulti(message_body=content))
    return packed(1, CMsgMulti(message_body=gzip.compress(content), size_unzipped=len(content)))


def reply(received: Received, body: Message | bytes, eresult: int = 1) -> bytes:
    """
    Pack a method's answer.

    :param received: The call.
    :param body: The answer.
    :param eresult: Its result.
    :return: The frame.
    """
    header = CMsgProtoBufHeader(jobid_target=received.header.jobid_source, eresult=eresult)
    return packed(147, body, header)


def answering(body: Message | bytes, eresult: int = 1) -> Reaction:
    """
    Answer every call the same way.

    :param body: The answer.
    :param eresult: Its result.
    :return: The reaction.
    """
    return lambda received: [reply(received, body, eresult)] if received.number in CALLS else []


def informing(*parts: Message | None, eresult: int | None = None) -> Reaction:
    r"""
    Answer every request for product info the same way.

    :param \*parts: The parts of the answer, a message each; ``None`` drops the connection.
    :param eresult: The result each part's header gives; ``None`` for none, as Steam's.
    :return: The reaction.
    """

    def react(received: Received) -> list[bytes | None]:
        if received.number != PRODUCT_INFO:
            return []
        header = CMsgProtoBufHeader(jobid_target=received.header.jobid_source, eresult=eresult)
        return [None if part is None else packed(8904, part, header) for part in parts]

    return react


def sending(*frames: bytes | None) -> Reaction:
    r"""
    Send the same frames for every call.

    :param \*frames: The frames; ``None`` drops the connection.
    :return: The reaction.
    """
    return lambda received: frames if received.number in CALLS else ()


def welcomed(
    *,
    account: int | None,
    eresult: int = 1,
    heartbeat: int = 0,
    cell_id: int = 0,
    flags: int = 0,
    locked: bool | None = False,
    licenses: CMsgClientLicenseList | bytes | None = LICENSES,
) -> bytes:
    """
    Pack a logon's answer, with what a server sends unasked right after it.

    :param account: The account it names, whose the logon's token is; ``None`` for none, as
        Steam's at times does.
    :param eresult: Its result.
    :param heartbeat: The seconds between two heartbeats the server asks for; 0 for none.
    :param cell_id: The cell ID it gives; 0 for none.
    :param flags: The account's flags (``EAccountFlags``).
    :param locked: Whether the account's state, sent after its licenses, says that Steam has
        locked it; ``None`` sends no state.
    :param licenses: The account's licenses; ``None`` sends none.
    :return: The frame.
    """
    header = CMsgProtoBufHeader(steamid=account, client_sessionid=SESSION)
    answer = CMsgClientLogonResponse(
        eresult=eresult,
        heartbeat_seconds=heartbeat,
        account_flags=flags,
        cell_id=cell_id or None,
    )
    frames = [packed(751, answer, header)]
    if licenses is not None:
        frames.append(packed(780, licenses))
    if locked is not None:
        frames.append(packed(5430, CMsgClientIsLimitedAccount(bis_locked_account=locked)))
    return bundled(*frames)


def welcoming(
    reaction: Reaction,
    *,
    account: int | None = ACCOUNT,
    eresult: int = 1,
    heartbeat: int = 0,
    cell_id: int = 0,
    flags: int = 0,
    locked: bool | None = False,
    licenses: CMsgClientLicenseList | bytes | None = LICENSES,
) -> Reaction:
    """
    Answer a logon, then react to what follows.

    :param reaction: How the server reacts to anything else.
    :param account: The account the answer names; ``None`` for none, as Steam's at times does.
    :param eresult: The logon's result.
    :param heartbeat: The seconds between two heartbeats the server asks for; 0 for none.
    :param cell_id: The cell ID the answer gives; 0 for none.
    :param flags: The account's flags (``EAccountFlags``).
    :param locked: Whether the account's state, which follows, says that Steam has locked it;
        ``None`` for a server that sends no state.
    :param licenses: The account's licenses; ``None`` for a server that sends none.
    :return: The reaction.
    """

    def react(received: Received) -> Iterable[bytes | None]:
        if received.number != LOGON:
            return reaction(received)
        return [
            welcomed(
                account=account,
                eresult=eresult,
                heartbeat=heartbeat,
                cell_id=cell_id,
                flags=flags,
                locked=locked,
                licenses=licenses,
            )
        ]

    return react


class _MemorySocket:
    """One connection to a :class:`FakeCM`, without a network."""

    def __init__(self, servers: FakeCM, reaction: Reaction) -> None:
        """
        Open it.

        :param servers: The servers it connects to.
        :param reaction: How the server at its other end reacts.
        """
        self._servers = servers
        self._reaction = reaction
        self._waiting: asyncio.Queue[bytes | None] = asyncio.Queue()
        self._closed = False
        servers.open += 1

    async def send(self, message: bytes, /) -> None:
        """
        Send a message, and queue what the server sends back.

        :param message: The message.
        :raise ConnectionClosedError: When the connection is closed.
        """
        await asyncio.sleep(0)
        if self._closed:
            raise ConnectionClosedError(None, None)
        # In a thread, as a server runs elsewhere: some reactions wait for the client's own loop.
        answers = self._servers.react(self._reaction, message)
        for frame in await asyncio.to_thread(lambda: list(answers)):
            self._waiting.put_nowait(frame)

    async def recv(self, decode: Literal[False]) -> bytes:
        """
        Wait for the server's next message.

        :param decode: Always ``False``.
        :return: The message.
        :raise ConnectionClosedError: When the server dropped the connection.
        """
        assert not decode
        frame = await self._waiting.get()
        if frame is None:
            await self.close()
            raise ConnectionClosedError(None, None)
        return frame

    async def close(self) -> None:
        """Close the connection, which ends a wait for its next message."""
        await asyncio.sleep(0)
        if not self._closed:
            self._closed = True
            self._servers.open -= 1
            self._waiting.put_nowait(None)


class FakeCM:
    """Steam's client servers: each connection gets the next reaction, or the last one again."""

    def __init__(self, *reactions: Reaction | type[OSError], listed: int = 7) -> None:
        r"""
        Script the servers.

        :param \*reactions: How the server each connection reaches reacts, in order; an error
            for one that can't be reached.
        :param listed: How many servers Steam lists.
        """
        self._reactions = list(reactions)
        self._listed = listed
        self.received: list[Received] = []
        """Every message the clients sent, in order."""
        self.cells: list[str] = []
        """The cell ID each request for the list of servers named, in order."""
        self.dialled: list[str] = []
        """The URL of each connection asked for, in order."""
        self.open: int = 0
        """The connections open now."""
        self.sockets: list[Socket] = []
        """Every connection made in memory, in order."""

    @property
    def numbers(self) -> list[int]:
        """The number of every message the clients sent, in order."""
        return [received.number for received in self.received]

    @property
    def calls(self) -> list[tuple[str, bytes]]:
        """Each method the clients called, such as ``A.B#1``, and what it was sent, in order."""
        return [
            (received.header.target_job_name, received.body)
            for received in self.received
            if received.number in CALLS
        ]

    def react(self, reaction: Reaction, frame: bytes) -> Iterator[bytes | None]:
        """
        Keep a message a client sent, and answer it.

        :param reaction: How the server reacts.
        :param frame: The message.
        :yield: Each frame to send back; ``None`` drops the connection.
        """
        number, length = struct.unpack_from("<II", frame)
        assert number & PROTOBUF
        header = CMsgProtoBufHeader.FromString(frame[8 : 8 + length])
        received = Received(number ^ PROTOBUF, header, frame[8 + length :])
        self.received.append(received)
        yield from reaction(received)

    def _next(self) -> Reaction | type[OSError]:
        """
        Take the next connection's reaction.

        :return: The reaction, or the error.
        """
        return self._reactions.pop(0) if len(self._reactions) > 1 else self._reactions[0]

    async def dial(self, url: str) -> Socket:
        """
        Connect to a server in memory.

        :param url: The server's URL.
        :return: The connection.
        :raise OSError: When the script says it can't be reached.
        """
        await asyncio.sleep(0)
        self.dialled.append(url)
        reaction = self._next()
        if isinstance(reaction, type):
            message = f"can't reach {url}"
            raise reaction(message)
        socket = _MemorySocket(self, reaction)
        self.sockets.append(socket)
        return socket

    def listing(self) -> dict[str, object]:
        """
        List the servers, as Steam's Web API does.

        :return: The list's JSON.
        """
        servers = [
            {"endpoint": f"cm{number}.example:27020", "type": "websockets", "wtd_load": 1.5}
            for number in range(self._listed)
        ]
        return {"response": {"serverlist": servers, "success": True}}

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        """
        Answer the one request a client makes over HTTPS: for the list of servers.

        :param request: The request.
        :return: The list.
        """
        assert request.url.path == "/ISteamDirectory/GetCMListForConnect/v1/"
        params = dict(request.url.params)
        self.cells.append(params.pop("cellid"))
        assert params == {"cmtype": "websockets", "realm": "steamglobal", "maxcount": "20"}
        return httpx2.Response(200, json=self.listing())

    def transport(
        self,
        clock: FakeClock | None = None,
        dial: Callable[[str], Awaitable[Socket]] | None = None,
    ) -> Transport:
        """
        Build a transport that reaches these servers and nothing else.

        :param clock: Its clock, or ``None`` for one of its own.
        :param dial: Reaches the servers, or ``None`` to do it in memory.
        :return: The transport.
        """
        clock = clock or FakeClock()
        return Transport(
            httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler)),
            clock=clock,
            sleep=clock.sleep,
            dial=dial or self.dial,
        )

    @contextlib.asynccontextmanager
    async def served(self) -> AsyncGenerator[Callable[[str], Awaitable[Socket]]]:
        """
        Serve over a real WebSocket on this computer.

        :yield: What connects to it, whatever the URL.
        """

        async def talk(connection: ServerConnection) -> None:
            reaction = self._next()
            assert not isinstance(reaction, type)
            async for frame in connection:
                assert isinstance(frame, bytes)
                for answer in self.react(reaction, frame):
                    if answer is None:
                        connection.transport.abort()
                        return
                    await connection.send(answer)

        async with serve(talk, "127.0.0.1", 0) as server:
            (listening,) = server.sockets
            port = listening.getsockname()[1]

            async def dial(url: str) -> Socket:
                self.dialled.append(url)
                return await open_socket(f"ws://127.0.0.1:{port}/cmsocket/")

            yield dial
