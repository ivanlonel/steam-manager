"""Speak to Steam's client servers: the protocol Steam's own client uses, over a WebSocket."""

import asyncio
import contextlib
import gzip
import hashlib
import logging
import platform
import random
import secrets
import struct
import sys
import zlib
from dataclasses import dataclass, field, replace
from enum import IntEnum
from typing import TYPE_CHECKING, ClassVar, Final, Self

from google.protobuf.message import DecodeError, Message
from websockets.exceptions import WebSocketException

from steam_manager.steam._client_pb2 import (
    CMsgClientHeartBeat,
    CMsgClientHello,
    CMsgClientIsLimitedAccount,
    CMsgClientLicenseList,
    CMsgClientLoggedOff,
    CMsgClientLogOff,
    CMsgClientLogon,
    CMsgClientLogonResponse,
    CMsgClientPICSProductInfoResponse,
    CMsgIPAddress,
    CMsgMulti,
    CMsgProtoBufHeader,
)
from steam_manager.steam.webapi import call
from steam_manager.transport import FetchError, RequestFailedError

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable, Iterator

    import httpx2

    from steam_manager.steam._client_pb2 import CMsgClientPICSProductInfoRequest
    from steam_manager.transport import Socket, Transport

__all__ = [
    "DEVICE_NAME",
    "LOGON_INTERVAL",
    "MOST_SERVERS",
    "PATIENCE_SECONDS",
    "PRODUCT_INFO",
    "PROTOCOL_VERSION",
    "AccountLockedError",
    "Anonymous",
    "Logon",
    "LogonRefusedError",
    "Reply",
    "SteamClient",
    "os_type",
]

DEVICE_NAME: Final = "steam-manager"
"""The name this program gives itself at Steam."""
PROTOCOL_VERSION: Final = 65581
"""The version of the protocol spoken, the one SteamKit speaks."""
PRODUCT_INFO: Final = "ClientPICSProductInfo"
"""What a request for product info goes by in a message, as a call goes by its method."""
PATIENCE_SECONDS: Final = 10.0
"""How long a server may take to answer before another is asked."""
MOST_SERVERS: Final = 3
"""The most servers one call is made to."""
LOGON_INTERVAL: Final = 10.0
"""The seconds to leave between two logons, as ArchiSteamFarm does."""
LIST_INTERVAL: Final = 1.0
"""The seconds to leave after the previous Web API request before the servers are listed."""
ELSEWHERE: Final = frozenset({20, 48})
"""The results of a server that can't serve now: ServiceUnavailable and TryAnotherCM."""
_TURNS: Final = "Steam's client servers"
"""What the calls take turns of, whichever server each goes to."""
_LOGONS: Final = "Steam logons"
"""What the logons take turns of."""
_OK: Final = 1
"""The result of a logon Steam accepted."""
_LOCKED_DOWN: Final = 73
"""The result of a logon refused because Steam has locked the account: AccountLockedDown."""
_TOO_MANY: Final = (84, 87)
"""The results of a logon refused for now: RateLimitExceeded and AccountLoginDeniedThrottle."""
_LOCKDOWN: Final = 0x0080_0000
"""The account flag (``EAccountFlags``) of a locked account, the one ArchiSteamFarm goes by."""
_WINDOWS_11: Final = 22_000
"""The first build of Windows 11; an older one is Windows 10's."""
_MACOS: Final = {
    "12": -77,
    "13": -75,
    "14": -73,
    "15": -71,
    "26": -69,
    "27": -67,
    "28": -65,
}
"""Each macOS's number among Steam's ``EOSType``, by its major version."""
_LINUX: Final = {"5": -186, "5.4": -185, "5.10": -182, "6": -184, "7": -183}
"""Each Linux kernel's number among Steam's ``EOSType``, by its version or its major one."""
_NO_ACCOUNT: Final = 0x0110_0001_0000_0000
"""The SteamID64 of no account, which the header of ArchiSteamFarm's logons names."""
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
    ACCOUNT_CALL = 151  # ServiceMethodCallFromClient
    HEARTBEAT = 703
    LOG_OFF = 706
    LOGON_ANSWER = 751  # ClientLogOnResponse
    LOGGED_OFF = 757
    LICENSES = 780  # ClientLicenseList
    ACCOUNT_STATE = 5430  # ClientIsLimitedAccount
    LOGON = 5514
    PRODUCT_INFO = 8903  # ClientPICSProductInfoRequest
    PRODUCT_INFO_ANSWER = 8904  # ClientPICSProductInfoResponse
    CALL = 9804  # ServiceMethodCallFromClientNonAuthed
    HELLO = 9805


class LogonRefusedError(FetchError):
    """Steam refused a logon. The message holds the result, never the token."""

    def __init__(self, eresult: int, *, anonymous: bool = False) -> None:
        """
        Describe the refusal.

        :param eresult: Steam's result (``EResult``).
        :param anonymous: Whether the logon was the anonymous user's, not an account's.
        """
        whose = "anonymous logon" if anonymous else "logon"
        why = " after too many attempts" if eresult in _TOO_MANY else ""
        super().__init__(f"Steam refused the {whose}{why} (EResult {eresult})")
        self.eresult: int = eresult
        """Steam's result (``EResult``)."""


class AccountLockedError(FetchError):
    """Steam has locked the account. Its sign-in isn't over: it is kept, to be tried again."""

    def __init__(self) -> None:
        """Say so, and where to look."""
        super().__init__("Steam has locked this account, as the Steam client explains")


class _LostError(Exception):
    """The connection is of no more use. Says why, and never what it carried."""


@dataclass(frozen=True, slots=True)
class Logon:
    """An account to log on, from this computer."""

    steamid: int
    """The account's SteamID64."""
    refresh_token: str = field(repr=False)
    """Its sign-in's refresh token."""
    machine_id: str = field(repr=False)
    """What tells this computer from the account's others: any text, the same at every logon."""
    account_name: str = field(repr=False)
    """The name the account signs in with, as Steam gave it."""
    cell_id: int = 0
    """Steam's number for the area this computer connects from, as it last gave it; 0 before."""


@dataclass(frozen=True, slots=True)
class Anonymous:
    """Steam's anonymous user, to log on for what Steam tells anybody."""

    cell_id: int = 0
    """Steam's number for the area this computer connects from, as it last gave it; 0 before."""
    steamid: ClassVar[int] = 0x01A0_0000_0000_0000
    """What its logon names: the SteamID64 of an anonymous user, which Steam then numbers."""


@dataclass(frozen=True, slots=True)
class Reply[M: Message]:
    """What a method answered."""

    eresult: int
    """Steam's result (``EResult``): 1 when it did what was asked."""
    body: M = field(repr=False)
    """The answer, empty when Steam refused. It can hold a token, so it is never shown."""


def os_type() -> int:
    """
    Tell which operating system this is, by Steam's number for it.

    :return: The number (``EOSType``): the version's where Steam has one, else the system's.
    """
    number = -1
    if sys.platform == "win32":
        number = 20 if sys.getwindowsversion().build >= _WINDOWS_11 else 16
    elif sys.platform == "darwin":
        number = _MACOS.get(platform.mac_ver()[0].partition(".")[0], -102)
    elif sys.platform == "linux":
        version = platform.release().split(".")
        number = _LINUX.get(".".join(version[:2]), _LINUX.get(version[0], -203))
    return number


def _logon_message(logon: Logon | Anonymous) -> CMsgClientLogon:
    """
    Write a logon that holds the fields ArchiSteamFarm's does, which SteamKit writes.

    The anonymous user's leaves out the machine ID, which SteamKit sends for it too: nothing in it
    tells of an account, or of this computer among others.

    :param logon: The account, or the anonymous user.
    :return: The message, which holds an account's refresh token and its name.
    """
    if isinstance(logon, Anonymous):
        return CMsgClientLogon(
            protocol_version=PROTOCOL_VERSION,
            cell_id=logon.cell_id,
            client_language="english",
            client_os_type=os_type() % 2**32,
        )
    # The Steam client sends three hashes of the computer's parts, in a binary KeyValues object.
    machine = logon.machine_id.encode()
    hashes = b"".join(
        b"\x01%s\x00%s\x00"
        % (name, hashlib.sha1(name + machine, usedforsecurity=False).hexdigest().encode())
        for name in (b"BB3", b"FF2", b"3B3")
    )
    # Steam ends an account's session when another logs on with the same logon ID, so this one is
    # worked out from the machine ID: neither the Steam client nor ArchiSteamFarm has it.
    logon_id = zlib.crc32(machine)
    return CMsgClientLogon(
        protocol_version=PROTOCOL_VERSION,
        deprecated_obfustucated_private_ip=logon_id,
        cell_id=logon.cell_id,
        client_package_version=1771,
        client_language="english",
        client_os_type=os_type() % 2**32,
        should_remember_password=True,
        obfuscated_private_ip=CMsgIPAddress(v4=logon_id),
        machine_id=b"\x00MessageObject\x00" + hashes + b"\x08\x08",
        ui_mode=0,  # EUIMode: VGUI, ArchiSteamFarm's default
        chat_mode=2,  # the new chat, whose messages come only when asked for
        account_name=logon.account_name,
        steam2_ticket_request=False,
        machine_name=DEVICE_NAME,
        supports_rate_limit_response=True,
        access_token=logon.refresh_token,
        gaming_device_type=1,  # EGamingDeviceType: StandardPC, its default too
    )


def _packed(kind: _Kind, body: Message, header: CMsgProtoBufHeader) -> bytes:
    """
    Pack a message the way it is sent.

    :param kind: Its number.
    :param body: Its body.
    :param header: Its header.
    :return: The frame.
    """
    head = header.SerializeToString()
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


def _check_here(eresult: int) -> None:
    """
    Check that a server can serve now.

    :param eresult: The result it gave.
    :raise _LostError: When it says to ask another.
    """
    if eresult in ELSEWHERE:
        message = f"EResult {eresult}"
        raise _LostError(message)


async def _keep_alive(socket: Socket, beat: bytes, seconds: int) -> None:
    """
    Send a heartbeat over and over, until the connection closes.

    Nobody waits for it, so nobody sees the error that ends it: the next call finds the connection
    closed, and opens another.

    :param socket: The connection.
    :param beat: The heartbeat, packed.
    :param seconds: The seconds between two.
    """
    while True:
        await asyncio.sleep(seconds)
        await socket.send(beat)


def _lists_servers(response: httpx2.Response) -> str | None:
    """
    Tell whether Steam's list of client servers holds any.

    :param response: The list.
    :return: ``None`` when it does, else what is wrong with it.
    """
    return None if response.json()["response"].get("serverlist") else "no servers"


class SteamClient:  # pylint: disable=too-many-instance-attributes  # its connection and session
    """
    A connection to one of Steam's client servers, opened by the first call that needs it.

    Given an account, or the anonymous user, it logs it on before the first call, keeps the session
    alive, and logs it off before closing.

    A server that can't be reached, drops the connection, stays silent, says to go elsewhere or
    sends what can't be read is left for another, and the call is made again: three servers at
    most, or two when the transport is told to retry once. Calls take turns.

    It sends what it is asked to and nothing else: no online status and no game. When Steam has
    locked the account, it isn't asked even that, unless the call is meant for a locked one too.
    What Steam sends unasked right after a logon is kept: the account's state and its licenses.
    Closing it is final, so that no call under way begins a session nobody would end.
    """

    def __init__(
        self,
        transport: Transport,
        logon: Logon | Anonymous | None = None,
        *,
        patience: float = PATIENCE_SECONDS,
    ) -> None:
        """
        Prepare a connection, without opening it.

        :param transport: Lists the servers and reaches them.
        :param logon: The account to log on, or the anonymous user, or ``None`` for the calls that
            need neither.
        :param patience: The seconds a server may take to answer.
        """
        self._transport = transport
        self._logon = logon
        self._patience = patience
        self._servers: list[str] = []
        self._socket: Socket | None = None
        # What the last wait left of the frame it ended in: Steam puts several messages in one.
        self._unread: Iterator[tuple[int, CMsgProtoBufHeader, bytes]] = iter(())
        # What every message names once an account is logged on: it and its session.
        self._session = CMsgProtoBufHeader()
        # Whether Steam has locked the account logged on, or None until it is known.
        self._locked: bool | None = None
        # What Steam sent unasked since the logon, whatever was waited for when it came.
        self._told: dict[int, tuple[CMsgProtoBufHeader, bytes]] = {}
        self._beating: asyncio.Task[None] | None = None
        self._turn = asyncio.Lock()
        self._closed = False

    @property
    def cell_id(self) -> int:
        """The cell ID the next logon names: Steam's last answer, else the account's own."""
        return self._logon.cell_id if self._logon else 0

    @property
    def licenses(self) -> CMsgClientLicenseList | None:
        """
        The licenses of the account logged on, once a call was made and until this client closes.

        ``None`` when Steam sent none that can be read, refused, or listed none at all: every
        account has some. It holds their packages' access tokens, so it is never shown.
        """
        _, body = self._told.get(_Kind.LICENSES, (None, b""))
        try:
            sent = CMsgClientLicenseList.FromString(body)
        except DecodeError:
            return None
        return sent if sent.eresult == _OK and sent.licenses else None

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
        """Log off and close the connection for good: calls under way fail, as later ones do."""
        self._closed = True
        await self._leave()

    def _check_open(self) -> None:
        """
        Check that this client wasn't closed, before a call goes on to a server.

        :raise _LostError: When it was.
        """
        if self._closed:
            message = "closed"
            raise _LostError(message)

    async def _leave(self) -> None:
        """Log off and close the connection, if one is open; the next call opens another."""
        socket, self._socket = self._socket, None
        beating, self._beating = self._beating, None
        session, self._session = self._session, CMsgProtoBufHeader()
        self._unread, self._told = iter(()), {}
        if beating is not None:
            beating.cancel()
        if socket is not None:
            with contextlib.suppress(WebSocketException, OSError):
                if session.steamid:
                    await socket.send(_packed(_Kind.LOG_OFF, CMsgClientLogOff(), session))
                await socket.close()

    async def call[M: Message](
        self,
        method: str,
        request: Message,
        answer: type[M],
        *,
        interval: float,
        even_locked: bool = False,
    ) -> Reply[M]:
        """
        Call one of Steam's methods.

        :param method: The method, such as ``Authentication.BeginAuthSessionViaQR``.
        :param request: What it takes.
        :param answer: The kind of message it answers with.
        :param interval: The seconds to leave after the previous call ended.
        :param even_locked: Whether to ask although Steam has locked the account, without waiting
            to hear whether it has.
        :return: What it answered, a refusal included.
        :raise AccountLockedError: When Steam has locked the account, unless *even_locked*, or
            refuses its logon for that.
        :raise LogonRefusedError: When Steam refuses to log the account on for another reason.
        :raise RequestFailedError: When no server answered, or this client was closed.
        :raise FailureStreakError: When Steam's list of servers fails after too many failures.
        """

        async def ask(socket: Socket) -> Reply[M]:
            if self._logon is not None and not even_locked and await self._is_locked(socket):
                raise AccountLockedError
            asking = CMsgProtoBufHeader(
                jobid_source=secrets.randbits(63), target_job_name=f"{method}#1"
            )
            asking.MergeFrom(self._session)
            kind = _Kind.CALL if self._logon is None else _Kind.ACCOUNT_CALL
            async with self._patiently():
                await socket.send(_packed(kind, request, asking))
                header, body = await self._wait(socket, _Kind.ANSWER, asking.jobid_source)
                _check_here(header.eresult)
                return Reply(header.eresult, answer.FromString(body))

        reply = await self._served(method, interval, ask)
        _LOGGER.debug("%s -> EResult %d", method, reply.eresult)
        return reply

    async def product_info(
        self, request: CMsgClientPICSProductInfoRequest, *, interval: float
    ) -> CMsgClientPICSProductInfoResponse:
        """
        Ask what Steam tells its own client of packages and apps.

        :param request: The packages, each with its access token, and the apps.
        :param interval: The seconds to leave after the previous call ended.
        :return: The answer, the parts Steam sent it in put together.
        :raise LogonRefusedError: When Steam refuses the logon.
        :raise RequestFailedError: When no server answered, Steam refuses the request, or this
            client was closed.
        :raise FailureStreakError: When Steam's list of servers fails after too many failures.
        """

        async def ask(socket: Socket) -> CMsgClientPICSProductInfoResponse:
            asking = CMsgProtoBufHeader(jobid_source=secrets.randbits(63))
            asking.MergeFrom(self._session)
            async with self._patiently():
                await socket.send(_packed(_Kind.PRODUCT_INFO, request, asking))
            whole, pending = CMsgClientPICSProductInfoResponse(), True
            while pending:
                async with self._patiently():
                    header, body = await self._wait(
                        socket, _Kind.PRODUCT_INFO_ANSWER, asking.jobid_source
                    )
                    _check_here(header.eresult)
                    if header.HasField("eresult") and header.eresult != _OK:
                        reason = f"EResult {header.eresult}"
                        raise RequestFailedError(
                            _CALL, PRODUCT_INFO, status=None, reason=reason, attempts=1
                        )
                    part = CMsgClientPICSProductInfoResponse.FromString(body)
                whole.MergeFrom(part)
                pending = part.response_pending
            whole.ClearField("response_pending")
            return whole

        return await self._served(PRODUCT_INFO, interval, ask)

    async def _served[R](
        self, what: str, interval: float, ask: Callable[[Socket], Awaitable[R]]
    ) -> R:
        """
        Ask a server something over the open connection, and another when that one is of no use.

        :param what: What is asked, for a warning or an error to name.
        :param interval: The seconds to leave after the previous call ended.
        :param ask: Asks it, over a connection opened first when there is none.
        :return: What *ask* returned.
        :raise RequestFailedError: When no server answered, or this client was closed.
        """
        most = min(1 + self._transport.retries, MOST_SERVERS)
        attempt = 0
        async with self._turn:
            while True:
                attempt += 1
                try:
                    async with self._transport.paced(_TURNS, interval):
                        answer = await ask(self._socket or await self._connect())
                except _LostError as lost:
                    reason = str(lost)
                else:
                    return answer
                await self._leave()
                if self._closed or attempt >= most:
                    raise RequestFailedError(
                        _CALL, what, status=None, reason=reason, attempts=attempt
                    )
                _LOGGER.warning(
                    "%s: %s, trying another server (%d of %d)", what, reason, attempt, most - 1
                )

    async def _is_locked(self, socket: Socket) -> bool:
        """
        Tell whether Steam has locked the account logged on, and hear its licenses if not.

        Its flags said so at the logon, or its state does, which Steam sends unasked right after,
        as it does the licenses. What doesn't come in time is no loss: an account without a state
        counts as not locked, and the next logon brings the licenses.

        :param socket: The connection.
        :return: Whether it has.
        """
        if self._locked is None:
            locked = None
            async with self._patiently(needed=False):
                _, body = await self._wait(socket, _Kind.ACCOUNT_STATE)
                locked = CMsgClientIsLimitedAccount.FromString(body).bis_locked_account
                if not locked:
                    await self._wait(socket, _Kind.LICENSES)
            _LOGGER.debug(
                "the account's state says locked: %s (None: it never came); its licenses came: %s",
                locked,
                _Kind.LICENSES in self._told,
            )
            self._locked = bool(locked)
        return self._locked

    async def _wait(
        self, socket: Socket, wanted: _Kind, job: int | None = None
    ) -> tuple[CMsgProtoBufHeader, bytes]:
        """
        Wait for one message, passing over every other before it.

        What Steam sends unasked after a logon is kept, so waiting for it later finds it.

        :param socket: The connection.
        :param wanted: Its number.
        :param job: The call it answers, or ``None`` for a message that answers none.
        :return: Its header and body.
        :raise _LostError: When Steam ends the session instead, or says that the server is failing.
        """
        if wanted in self._told:
            return self._told[wanted]
        while True:
            for kind, header, body in self._unread:
                if kind in {_Kind.ACCOUNT_STATE, _Kind.LICENSES}:
                    self._told[kind] = header, body
                if kind == _Kind.LOGGED_OFF:
                    over = CMsgClientLoggedOff.FromString(body)
                    message = f"logged off, EResult {over.eresult}"
                    raise _LostError(message)
                if kind == wanted and job in {None, header.jobid_target}:
                    return header, body
                if kind == _Kind.LOGON_ANSWER:  # to nobody's logon: the server is failing
                    failing = CMsgClientLogonResponse.FromString(body)
                    message = f"EResult {failing.eresult}"
                    raise _LostError(message)
            self._unread = _unpacked(await socket.recv(decode=False))

    async def _connect(self) -> Socket:
        """
        Open a connection, leaving the interval between two logons when it logs on.

        :return: The connection.
        """
        if self._logon is None:
            return await self._open()
        async with self._transport.paced(_LOGONS, LOGON_INTERVAL):
            return await self._open()

    async def _open(self) -> Socket:
        """
        Reach a server not tried yet, say hello, and log on when there is somebody to.

        :return: The connection.
        :raise _LostError: When this server can't be reached, or can't serve now.
        """
        self._check_open()
        if not self._servers:
            self._servers = await self._listed()
        try:
            socket = await self._transport.dial(f"wss://{self._servers.pop()}/cmsocket/")
        except RequestFailedError as error:
            raise _LostError(error.reason) from None
        self._socket = socket
        try:
            self._check_open()  # it may have been closed while the server was reached
            async with self._patiently():
                hello = CMsgClientHello(protocol_version=PROTOCOL_VERSION)
                await socket.send(_packed(_Kind.HELLO, hello, self._session))
                if self._logon is not None:
                    await self._log_on(socket, self._logon)
        except BaseException:  # a cancelled logon too leaves no half-open session behind
            await self._leave()
            raise
        return socket

    async def _log_on(self, socket: Socket, logon: Logon | Anonymous) -> None:
        """
        Log on, and keep the session alive from then on.

        :param socket: The connection, after its hello.
        :param logon: The account, or the anonymous user.
        :raise AccountLockedError: When Steam refuses because it has locked the account.
        :raise LogonRefusedError: When Steam refuses for another reason.
        """
        anonymous = isinstance(logon, Anonymous)
        # An account's name and token, in the body, say whose logon it is.
        asking = CMsgProtoBufHeader(
            steamid=logon.steamid if anonymous else _NO_ACCOUNT, client_sessionid=0
        )
        await socket.send(_packed(_Kind.LOGON, _logon_message(logon), asking))
        header, body = await self._wait(socket, _Kind.LOGON_ANSWER)
        answer = CMsgClientLogonResponse.FromString(body)
        _check_here(answer.eresult)
        if answer.eresult == _LOCKED_DOWN and not anonymous:
            raise AccountLockedError
        if answer.eresult != _OK:
            raise LogonRefusedError(answer.eresult, anonymous=anonymous)
        # Flags without a lock aren't the last word: the account's state, which follows, is.
        self._locked = bool(answer.account_flags & _LOCKDOWN) or None
        if answer.cell_id:  # an answer without one leaves the last
            self._logon = replace(logon, cell_id=answer.cell_id)
        self._session = CMsgProtoBufHeader(
            # The header leaves the account out at times, as node-steam-user found.
            steamid=header.steamid or logon.steamid,
            client_sessionid=header.client_sessionid,
        )
        _LOGGER.debug("logged on, account flags %#x", answer.account_flags)
        if answer.heartbeat_seconds > 0:  # without it, a heartbeat would follow the other at once
            beat = _packed(_Kind.HEARTBEAT, CMsgClientHeartBeat(), self._session)
            self._beating = asyncio.create_task(
                _keep_alive(socket, beat, answer.heartbeat_seconds)
            )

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
                "cellid": str(self.cell_id),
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
    async def _patiently(self, *, needed: bool = True) -> AsyncGenerator[None]:
        """
        Turn silence, and whatever a lost connection or a wrong message raises, into one error.

        :param needed: Whether the block has to get its message. If not, it ends where it fails,
            and the next one finds out whether the connection is lost.
        :yield: Once, for the block that talks to the server.
        :raise _LostError: When a block that has to raised one of those, or took too long.
        """
        try:
            async with asyncio.timeout(self._patience):
                yield
        except _UNREADABLE:
            message = "an unreadable message"
            if needed:
                raise _LostError(message) from None
        except (WebSocketException, OSError) as error:
            if needed:
                raise _LostError(type(error).__name__) from None
